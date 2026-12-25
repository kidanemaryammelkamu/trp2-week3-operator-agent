"""The only door to a language model.

Restaurant picture: one prepaid card. Before each purchase we check the balance for the WORST price of that
purchase; after it we write down what it really cost. A stop note on the card (state/STOP_MODEL) stops all.

Order (owner's rule): OpenRouter first. Gemini's free tier is the backup and is used only when the owner
said yes: MODEL_BACKUP=on. Keys are read by field name when needed; they are never logged.
Adapted from my Week 2 harness (harness/openrouter.py, harness/model.py).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .store import REPO, STATE_DIR

LEDGER = REPO / "ledger" / "model_calls.jsonl"
STOP_MODEL = STATE_DIR / "STOP_MODEL"
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
# USD per million tokens (input, output), from https://openrouter.ai/api/v1/models on 24 Dec 2026
PRICES = {"deepseek/deepseek-v4.1-flash-1214": (0.02, 0.10), "deepseek/deepseek-v4.1-flash": (0.05, 0.48),
          "openai/gpt-oss-120b": (0.09, 0.36), "google/gemini-3.5-flash-lite": (0.30, 2.50), "google/gemini-3.6-flash": (0.75, 3.75)}
ROUTES = {"small": ["deepseek/deepseek-v4.1-flash-1214", "google/gemini-3.5-flash-lite"]}
GEMINI_BACKUP = "gemini-3.5-flash-lite"


class ModelDown(Exception):
    """No answer: stop note, budget reached, no key, or every model failed."""


def _env(name: str, default: str = "") -> str:
    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
    return os.environ.get(name, default).strip()


def parse(text: str) -> dict:
    """The JSON object inside a model's answer, also when it is wrapped in ``` or in words."""
    t = re.sub(r"^```\w*\s*|\s*```$", "", (text or "").strip())
    try:
        d = json.loads(t)
    except ValueError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            raise ValueError("no JSON in the answer") from None
        d = json.loads(t[i:j + 1])
    if not isinstance(d, dict):
        raise ValueError("the answer is not a JSON object")
    return d


class CutOff(ValueError):
    """The model stopped because its room was full, so the end is missing."""


def usable(d: dict) -> dict:
    """An answer without a list of actions is a failure, not a finished piece of work: a customer could be forgotten."""
    acts = d.get("actions")
    if not isinstance(acts, list) or any(not isinstance(a, dict) or not isinstance(a.get("tool"), str) for a in acts):
        raise ValueError('"actions" must be a list of {"tool": "...", "args": {...}}; use [] if nothing is needed')
    return d


class Model:
    """ask() -> (answer dict, usage dict). `fake` replaces the network in tests and costs nothing."""

    def __init__(self, store, fake: Callable[[str, str, dict], dict] | None = None, total_usd: float | None = None) -> None:
        self.s, self.fake, self._total = store, fake, total_usd
        self._lock = threading.Lock()

    def total_cap(self) -> float:
        return self._total if self._total is not None else float(_env("MODEL_TOTAL_USD", "0") or 0)

    def spent(self, key: str) -> float:
        return float(self.s.get("spend", key, 0.0))

    def ask(self, system: str, user: str, *, run: str, agent: str, day: str, route: str, max_tokens: int,
            agent_day_usd: float, run_usd: float, meta: dict | None = None) -> tuple[dict, dict]:
        if self.fake:
            return self.fake(system, user, meta or {}), {"model": "fake", "tokens_in": 0, "tokens_out": 0, "usd": 0.0}
        why, first = "no model in the route", user
        for m in ROUTES[route]:
            for _ in range(2):
                try:
                    return self._one(m, system, user, run, agent, day, max_tokens, agent_day_usd, run_usd)
                except ModelDown:
                    raise
                except CutOff:  # the same question in the same room would be cut again
                    why, max_tokens = f"{m}: cut off", min(max_tokens * 2, 4000)
                    user = first + "\n\nYour last answer was too long and was cut off. Answer again, shorter, as one complete JSON object."
                except ValueError as e:  # say what was wrong, so the next answer can be better
                    why = f"{m}: {str(e)[:120]}"
                    user = first + f"\n\nYour last answer could not be used: {str(e)[:200]}. Answer again as one JSON object in the asked form."
                except Exception as e:  # busy or network: once more, then the next model
                    why = f"{m}: {type(e).__name__}: {str(e)[:120]}"
        if _env("MODEL_BACKUP") == "on":
            try:
                return self._gemini(system, user, run, agent, max_tokens)
            except Exception as e:
                why = f"gemini backup: {type(e).__name__}"  # the message could hold the key
        raise ModelDown(why)

    def _one(self, m: str, system: str, user: str, run: str, agent: str, day: str, max_tokens: int,
             agent_day_usd: float, run_usd: float) -> tuple[dict, dict]:
        import httpx2 as httpx
        pin, pout = PRICES[m]
        worst = ((len(system) + len(user)) / 3 * pin + max_tokens * pout) / 1e6
        pots = [("total", self.total_cap()), (f"run:{run}", run_usd), (f"run:{run}:{day}:{agent}", agent_day_usd)]
        with self._lock:  # hold the worst price first, so parallel calls cannot pass the limit together
            if STOP_MODEL.exists():
                raise ModelDown("state/STOP_MODEL is on")
            for k, cap in pots:
                if self.spent(k) + worst > cap:
                    raise ModelDown(f"budget: {k} would pass ${cap:.2f}")
            key = _env("OPENROUTER_API_KEY")
            if not key:
                raise ModelDown("OPENROUTER_API_KEY is empty")
            self._add(pots, worst)
        cost, t0, out, use = worst, time.monotonic(), "error", {}
        try:
            r = httpx.post(OR_URL, timeout=httpx.Timeout(28, connect=8), headers={"Authorization": f"Bearer {key}"}, json={
                "model": m, "temperature": 0.2, "max_tokens": max_tokens, "response_format": {"type": "json_object"}, "usage": {"include": True},
                "reasoning": {"enabled": False},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
            if r.status_code != 200:
                cost, out = 0.0, f"http {r.status_code}"
                raise RuntimeError(out)
            d = r.json()
            u = d.get("usage") or {}
            tin, tout = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
            cost = float(u["cost"]) if isinstance(u.get("cost"), (int, float)) else (tin * pin + tout * pout) / 1e6
            use = {"model": m, "tokens_in": tin, "tokens_out": tout, "usd": round(cost, 8)}
            choice = (d.get("choices") or [{}])[0]
            if choice.get("finish_reason") == "length":
                raise CutOff("cut off")
            ans = usable(parse((choice.get("message") or {}).get("content") or ""))
            out = "ok"
            return ans, use
        except CutOff:
            out = "cut off"
            raise
        except ValueError:
            out = "not usable"
            raise
        finally:
            with self._lock:
                self._add(pots, cost - worst)
            self._log(run, agent, m, out, t0, use or {"usd": round(cost, 8)})

    def _gemini(self, system: str, user: str, run: str, agent: str, max_tokens: int) -> tuple[dict, dict]:
        import httpx2 as httpx
        if STOP_MODEL.exists():
            raise ModelDown("state/STOP_MODEL is on")
        t0, out, use = time.monotonic(), "error", {"usd": 0.0}
        try:
            r = httpx.post(GEMINI_URL.format(m=GEMINI_BACKUP), headers={"x-goog-api-key": _env("GEMINI_API_KEY")}, timeout=28, json={
                "systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_tokens, "responseMimeType": "application/json"}})
            out = f"http {r.status_code}"
            d = r.json()
            u = d.get("usageMetadata") or {}
            use = {"model": GEMINI_BACKUP, "tokens_in": u.get("promptTokenCount", 0), "tokens_out": u.get("candidatesTokenCount", 0), "usd": 0.0}
            if d["candidates"][0].get("finishReason") == "MAX_TOKENS":
                raise CutOff("cut off")
            ans = usable(parse(d["candidates"][0]["content"]["parts"][0]["text"]))
            out = "ok"
            return ans, use
        finally:
            self._log(run, agent, GEMINI_BACKUP, out, t0, use)

    def _add(self, pots: list, usd: float) -> None:
        with self.s.lock:
            for k, _ in pots:
                self.s.put("spend", k, max(0.0, round(self.spent(k) + usd, 9)))

    @staticmethod
    def _log(run: str, agent: str, model: str, outcome: str, t0: float, use: dict) -> None:
        LEDGER.parent.mkdir(exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "run": run, "agent": agent, "model": model,
                                "outcome": outcome, "ms": int((time.monotonic() - t0) * 1000), **{k: v for k, v in use.items() if k != "model"}}) + "\n")
