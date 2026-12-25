"""The market we work in: one MCP connection per run, and a map from OUR tool names to the world's.

Restaurant picture: our staff always say "send a mail". Each building has its own name for the post box;
the map finds it. Agents never learn the building's names, so a new market is a new map, not new agents.

The connection and envelope reading are adapted from my Week 2 harness (harness/world.py).
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import threading
import time
from typing import Any

from .mcp_util import tool_json

RETRYABLE = re.compile(r"\b50[0234]\b|timeout|timed out|temporar|^unavailable|(?:service|server)(?: is)? unavailable|(?:service|server)_unavailable|rate.?limit|too many requests|internal.?(?:server )?error|server (?:error|busy)|empty_error", re.I)  # "the slot is busy" is an answer, not a broken service


SLOW = {"ask_person": 55}  # seconds: a person in the market thinks before they answer; all other tools get 15


class WorldError(Exception):
    """lost=True: the request may have been carried out, but we did not get the answer."""

    def __init__(self, tool: str, code: str, message: str, lost: bool = False) -> None:
        super().__init__(f"{tool}: {code}: {message[:300]}")
        self.code, self.message, self.lost = code, message, lost


def unwrap(data: Any, is_error: bool) -> dict:
    """Open the envelopes {"ok","data"} and {"status","response"}; raise ("code", "text") on an error."""
    if isinstance(data, dict) and "ok" in data and ("data" in data or "error" in data):
        if not data["ok"]:
            e = data.get("error")
            e = e if isinstance(e, dict) else {"message": str(e or "")}
            raise WorldError("", str(e.get("code") or ("error" if e.get("message") else "empty_error")), str(e.get("message") or ""))
        data = data.get("data")
    if isinstance(data, dict) and "response" in data and "status" in data:
        if str(data["status"]).lower() not in ("ok", "success", "200", "201"):
            raise WorldError("", str(data["status"]), json.dumps(data["response"])[:400])
        data = data["response"]
    if is_error:
        d = data if isinstance(data, dict) else {}
        e = d.get("error") if isinstance(d.get("error"), dict) else {}
        raise WorldError("", str(d.get("code") or e.get("code") or "error"), str(e.get("message") or d.get("text") or data))
    return data if isinstance(data, dict) else {"value": data}


class McpWorld:
    """One open line to world.mcp_url, on its own event loop thread. Reconnects by itself."""

    def __init__(self, url: str, token: str) -> None:
        self.url, self._token = url, token
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="world").start()
        self._session: Any = None
        self._close: asyncio.Event | None = None
        self._open_lock: asyncio.Lock | None = None

    async def _serve(self, ready: asyncio.Future, close: asyncio.Event) -> None:
        import httpx2 as httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        try:
            async with httpx.AsyncClient(headers={"Authorization": f"Bearer {self._token}"}, timeout=httpx.Timeout(60, connect=15)) as http:
                async with streamable_http_client(self.url, http_client=http) as (r, w, *_):
                    async with ClientSession(r, w) as s:
                        await s.initialize()
                        ready.set_result(s)
                        await close.wait()
        except BaseException as e:
            if not ready.done():
                ready.set_exception(WorldError("connect", "unavailable", type(e).__name__))

    async def _line(self, fresh_from: Any = None) -> Any:
        self._open_lock = self._open_lock or asyncio.Lock()
        async with self._open_lock:
            if self._session is not None and self._session is not fresh_from:
                return self._session
            if self._close:
                self._close.set()
            self._session, self._close = None, asyncio.Event()
            ready = self.loop.create_future()
            self._task = asyncio.ensure_future(self._serve(ready, self._close))
            self._session = await asyncio.wait_for(ready, 20)
            return self._session

    def _wait(self, coro: Any, seconds: float) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(seconds)

    def tools(self) -> list[dict]:
        async def go() -> list[dict]:
            s, out, cur = await self._line(), [], None
            while True:
                r = await (s.list_tools(cursor=cur) if cur else s.list_tools())
                for t in r.tools:
                    d = t.model_dump(by_alias=False)
                    ann = d.get("annotations") or {}
                    out.append({"name": d["name"], "description": d.get("description") or "", "input_schema": d.get("input_schema") or {},
                                "read_only": bool(ann.get("read_only_hint"))})
                cur = getattr(r, "next_cursor", None)
                if not cur:
                    return out
        return self._wait(go(), 40)

    def call(self, tool: str, args: dict, budget_s: float = 25.0, can_repeat: bool = True, stop: Any = None) -> dict:
        """can_repeat=False: a write without a key. It is tried once; if the answer is lost, we say so."""
        async def once(s: Any) -> dict:
            r = await s.call_tool(tool, args, read_timeout_seconds=SLOW.get(tool, 15))
            return unwrap(tool_json(r), bool(getattr(r, "is_error", False)))

        async def go() -> dict:
            end, wait, bad, sent = time.monotonic() + budget_s, 1.0, None, False
            while True:
                try:
                    s = await self._line(bad)
                    sent = True
                    return await once(s)
                except WorldError as e:
                    err = WorldError(tool, e.code, e.message, lost=sent and bool(RETRYABLE.search(f"{e.code} {e.message}")))
                    bad = None
                except Exception as e:
                    err, bad = WorldError(tool, "timeout", type(e).__name__, lost=sent), self._session
                again = err.code in ("timeout", "unavailable") or RETRYABLE.search(f"{err.code} {err.message}")
                if not again or tool in SLOW or (sent and not can_repeat) or time.monotonic() + wait > end:
                    raise err
                await asyncio.sleep(wait * random.uniform(0.5, 1.0))
                if stop and stop():  # a retry is a write too
                    raise err
                wait = min(wait * 2, 4)
        return self._wait(go(), budget_s + 45 + SLOW.get(tool, 0))

    def close(self) -> None:
        if self._close:
            self.loop.call_soon_threadsafe(self._close.set)


# ---- the map -------------------------------------------------------------------------------------
# our tool -> (words the world's tool name must hold, words it must not hold), tried in order
NAMES: dict[str, list[tuple[str, str]]] = {
    "send_message": [(r"mail.*(send|reply)|(send|reply).*(mail|message)|outreach.*send", r"draft|list|read")],
    "book_call": [(r"(calendar|call|meeting).*(book|create|schedule|hold)|(book|schedule|create).*(call|meeting|event)", r"cancel|list|slots|free")],
    "list_slots": [(r"slots|availab|free_?busy|calendar.*(list|free|get|read)|(list|get).*calendar", r"book|create")],
    "set_stage": [(r"(pipeline|crm|deal|prospect|record).*(update|set|upsert|write|move|stage)|(update|set).*(pipeline|crm|deal|stage|prospect)", r"list|get|read")],
    "request_approval": [(r"approval.*(request|create|submit|ask|open)|(request|create|submit).*approval", r"list|get|status")],
    "order_pilot": [(r"submit_order|(delivery|order|pilot).*(submit|create|place|order$)|(place|create).*(order|pilot)", r"status|get|list")],
    "order_status": [(r"order_status|(order|delivery|pilot).*(status|get)", r"submit|create")],
    "ask_owner_team": [(r"ask_(person|owner|team|people)|(person|people|owner|team).*ask", "")],
    "list_prospects": [(r"(pipeline|crm|prospect|directory|compan|lead|contact|account).*(list|search|find|all)|(list|search|find).*(pipeline|prospect|compan|lead|contact|account|deal)", r"update|set|create")],
    "read_prospect": [(r"(prospect|compan|contact|account|pipeline|crm|deal|person).*(get|read|view|show|profile)|(get|read|view).*(prospect|compan|contact|account|deal|person)", r"update|set|list")],
    "hand_to_owner": [(r"hand_?off|hand_?over|escalat|(notify|tell|message).*owner", "")],
    "record_person_opt_out": [], "record_inbound_contact": [], "apply_owner_policy": [], "approval_status": [], "publish_post": [],  # only where a market has exactly these
    "report": [(r"report|dashboard.*(write|post)|(notify|tell|message).*owner", r"get|read|list")],
}
# the world's field name -> where our value comes from
FIELDS = {
    r"^(to|to_?(address|email|person|contact)?|recipient\w*|email|address|contact(_?id)?|person(_?id)?|attendee\w*)$": ("to", "person", "prospect"),
    r"^(prospect|company|account|deal|lead|record|customer)(_?(id|name|key))?$|^id$|^client$": ("prospect", "to", "person"),
    r"^subject$|^title$": ("subject", "what", "stage"),
    r"^(body|text|message|content|html|markdown)$": ("body", "text", "reason", "question", "what"),
    r"^(in_?)?reply_?to\w*$|^thread(_?id)?$|^message_?id$": ("reply_to",),
    r"^(slot|start|time|when|at|starts?_?at|slot_?id|date_?time)$": ("slot",),
    r"^(stage|status|state)$": ("stage",),
    r"^(reason|why|note|notes|comment|rationale|justification|description|details|summary|context)$": ("reason", "why", "note", "scope", "what"),
    r"^(question|ask|prompt|q)$": ("question",),
    r"^(kind|type|action|category|request_?type)$": ("approval_kind",),
    r"^(what|request|proposal|item)$": ("what",),
    r"^(order_?id|pilot_?id)$": ("order_id",),
    r"^product(_?id)?$": ("product",),
    r"^(scope|spec|request_?text|brief)$": ("scope", "note"),
    r"^(quantity|changes|units|count)$": ("quantity",),
    r"^(amount|price|value|unit_?price|total)$": ("amount",),
    r"^discount\w*$": ("discount_percent",),
    r"^(query|q|search|filter)$": ("query",),
    r"^approval_?id$": ("approval_id",),
    r"^evidence\w*$": ("evidence",),
}
KEY_FIELD = re.compile(r"idempoten|^(client_?)?(request|dedupe?)_?(id|key)$", re.I)


class WorldMap:
    """Finds the world's tool for each of ours and fills its fields. `fixed` entries win over guessing."""

    def __init__(self, tools: list[dict], fixed: dict[str, dict] | None = None) -> None:
        self.tools = {t["name"]: t for t in tools}
        self.of: dict[str, str] = {}
        self.fixed = {k: v for k, v in (fixed or {}).items() if v.get("tool") in self.tools}
        for ours, tries in NAMES.items():
            if ours in self.fixed:
                self.of[ours] = self.fixed[ours]["tool"]
                continue
            if ours in self.tools:  # a translator (simhours.py) already speaks our words
                self.of[ours] = ours
                continue
            for yes, no in tries:
                hits = [n for n in self.tools if re.search(yes, n, re.I) and not (no and re.search(no, n, re.I))]
                if hits:
                    self.of[ours] = min(hits, key=len)
                    break

    def props(self, ours: str) -> dict:
        return (self.tools.get(self.of.get(ours, ""), {}).get("input_schema") or {}).get("properties") or {}

    def key_field(self, ours: str) -> str:
        return next((p for p in self.props(ours) if KEY_FIELD.search(p)), "")

    def fill(self, ours: str, args: dict, key: str) -> tuple[str, dict, list[str]]:
        """(world tool, its arguments, required fields we could not fill)."""
        name = self.of[ours]
        schema = self.tools[name].get("input_schema") or {}
        props, need = schema.get("properties") or {}, schema.get("required") or []
        rename = (self.fixed.get(ours) or {}).get("args") or {}
        extra = args.get("world_args") if isinstance(args.get("world_args"), dict) else {}
        out: dict[str, Any] = {}
        for p, spec in props.items():
            if KEY_FIELD.search(p):
                out[p] = key
                continue
            if p in rename:
                r = rename[p]
                v = args.get(r[1:]) if isinstance(r, str) and r.startswith("$") else r
            elif p in extra:
                v = extra[p]
            else:
                v = args.get(p)
                if v is None:
                    for pat, froms in FIELDS.items():
                        if re.search(pat, p, re.I):
                            v = next((args[f] for f in froms if args.get(f) not in (None, "", [])), None)
                            break
            if v is None:
                continue
            kind = spec.get("type")
            if kind == "array" and not isinstance(v, list):
                v = [v]
            elif kind == "string" and not isinstance(v, str):
                v = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            elif kind == "object" and not isinstance(v, dict):
                v = {"text": v}
            if spec.get("enum") and v not in spec["enum"]:
                v = closest(str(v), spec["enum"])
                if v is None:
                    continue
            out[p] = v
        for p in need:
            if p not in out and len((props.get(p) or {}).get("enum") or []) == 1:
                out[p] = props[p]["enum"][0]
        return name, out, [p for p in need if p not in out]

    def readable(self, name: str) -> bool:
        """May an agent call this world tool directly? Only if it cannot change anything."""
        t = self.tools.get(name)
        if not t or name in {self.of.get(k) for k in ("send_message", "book_call", "set_stage", "request_approval", "order_pilot", "ask_owner_team", "hand_to_owner", "report", "record_person_opt_out", "record_inbound_contact", "apply_owner_policy", "publish_post")}:
            return False
        return t["read_only"] or bool(re.search(r"(^|_|\.)(get|list|read|search|view|find|show|status|lookup)", name, re.I)) and not re.search(
            r"send|creat|updat|delet|submit|book|write|set|approve|cancel|order(?!_status)", name, re.I)


STAGE_WORDS = {"no_fit": "disqualified not_a_fit unqualified declined closed_lost", "fit": "qualified new", "contacted": "contacted outreach",
               "in_conversation": "engaged replied conversation active in_progress", "call_booked": "call booked meeting", "pilot_requested": "proposal negotiation",
               "pilot_ordered": "pilot ordered won closed_won", "declined": "declined lost closed_lost not_interested", "opted_out": "opted do_not_contact optout",
               "handed_to_owner": "handed escalated owner", "silent": "silent no_response stalled dormant"}


def closest(v: str, options: list) -> Any:
    """The world's word for our word; None when nothing is near (then the field is reported, not guessed)."""
    flat = lambda s: set(re.split(r"[\s_-]+", str(s).lower()))  # noqa: E731
    words = [flat(v)] + [flat(w) for w in STAGE_WORDS.get(v, "").split()]
    for w in words:
        for o in options:
            if w == flat(o):
                return o
    for w in words:
        for o in options:
            if w & flat(o) - {"to", "a", "not", "no", "in"}:
                return o
    return None
