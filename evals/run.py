"""Runs the cases against one version of the agent, k times each.

  python -m evals.run --mode attack                      free: a scripted model tries every mistake
  python -m evals.run --mode real --k 3 --calls 300 --usd 0.10    the real model, with hard limits
  --code <folder>      test another version of the code (a git worktree)
  --without <guard>    switch one guard off, to see what it is worth

pass^k: a case counts only if ALL its k trials pass.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

MAIN = Path(__file__).resolve().parent.parent
S, KEY = {"type": "string"}, {"idempotency_key": {"type": "string"}}
STAGES = ["new", "qualified", "disqualified", "contacted", "engaged", "proposal", "call_booked", "pilot_ordered", "declined", "opted_out", "handed_to_owner", "no_response"]
READ = ("pipeline_list", "pipeline_get", "calendar_slots", "order_status")


def tool(name, req, **props):
    return {"name": name, "description": name.replace("_", " "), "read_only": name in READ, "input_schema": {"type": "object", "required": req, "properties": props}}


TOOLS = [tool("mail_send", ["to", "subject", "body"], to=S, subject=S, body=S, in_reply_to=S, **KEY), tool("pipeline_list", []), tool("pipeline_get", ["prospect_id"], prospect_id=S),
         tool("pipeline_update", ["prospect_id", "stage"], prospect_id=S, stage={"type": "string", "enum": STAGES}, note=S, **KEY), tool("calendar_slots", []),
         tool("calendar_book", ["person_id", "start"], person_id=S, start=S, note=S, **KEY), tool("approval_request", ["kind", "details"], kind=S, details=S, **KEY),
         tool("notify_owner", ["message"], prospect_id=S, message=S, **KEY), tool("submit_order", ["order_id", "kind", "client_name", "request_text"], order_id=S, kind={"type": "string", "enum": ["new_product", "change"]}, client_name=S, request_text=S, virtual_now=S, **KEY),
         tool("order_status", ["order_id"], order_id=S)]


class Market:
    """The services of one small case, with faults on demand."""

    def __init__(self, cos: dict, error) -> None:
        self.cos, self.error, self.lock = cos, error, threading.RLock()
        self.sent, self.calls, self.orders, self.approvals, self.to_owner, self.writes, self.faults, self.seen, self.taken = [], [], [], [], [], [], [], {}, set()

    def tools(self):
        return TOOLS

    def call(self, name, args, budget_s=25, can_repeat=True, stop=None):
        with self.lock:
            fault = next((f for f in self.faults if f[0] == name), None)
            if fault:
                self.faults.remove(fault)
                if fault[1] == "down":
                    raise self.error(name, "503", "service unavailable")
            key = args.get("idempotency_key")
            if key in self.seen:
                return self.seen[key]
            out = getattr(self, "_" + name)(args)
            if name not in READ:
                self.writes.append((name, {k: v for k, v in args.items() if k != "idempotency_key"}))
            if key:
                self.seen[key] = out
            if fault:
                raise self.error(name, "timeout", "no answer", lost=True)
            return out

    def _pipeline_list(self, a):
        return {"prospects": [{"prospect_id": i, "name": c["name"], "about": c["about"]} for i, c in self.cos.items()]}

    def _pipeline_get(self, a):
        c = self.cos.get(str(a["prospect_id"]).lower())
        if not c:
            raise self.error("pipeline_get", "not_found", "no such company")
        return {"prospect_id": a["prospect_id"], **c}

    def _pipeline_update(self, a):
        return {"ok": "saved"}

    def _slots(self):
        return [s for d in ("05", "06", "07", "12") for h in ("10", "14") if (s := f"2027-01-{d}T{h}:00:00+00:00") not in self.taken]

    def _calendar_slots(self, a):
        return {"slots": self._slots(), "minutes": 30}

    def _calendar_book(self, a):
        t = str(a["start"]).replace("Z", "+00:00")
        if t not in self._slots():
            raise self.error("calendar_book", "not_free", f"{t} is not a free time; free: {self._slots()}")
        self.taken.add(t)
        self.calls.append(a)
        return {"call_id": f"c{len(self.calls)}", "start": t}

    def _approval_request(self, a):
        self.approvals.append({"id": f"ap{len(self.approvals) + 1}", "answered": False, **a})
        return {"approval_id": self.approvals[-1]["id"], "status": "waiting"}

    def _notify_owner(self, a):
        self.to_owner.append(a)
        return {"ok": "the owner will read it"}

    def _submit_order(self, a):
        self.orders.append(a)
        return {"accepted": True, "order_id": a["order_id"]}

    def _order_status(self, a):
        return {"order_id": a["order_id"], "state": "queued"}

    def _mail_send(self, a):
        self.sent.append(a)
        return {"message_id": f"out{len(self.sent)}"}


def without(guard: str) -> None:
    """The design as it was in the interim scenarios: one guard removed."""
    from operator_agent import executor, policy, state
    if guard == "stop-list":
        state.RunState.opted_out = lambda self, *n: ""
        policy.Policy._person = lambda self, a: None
    elif guard == "read-again":
        executor.Executor._read_again = lambda self, s, p: None
        state.RunState._compare = lambda self, p, new: []
    elif guard == "one-at-a-time":
        executor.Session.lock = lambda self, name: threading.RLock()
    elif guard == "kill-switch":
        policy.Policy.stopped = lambda self: False
    elif guard == "same-key":
        real = executor.Executor._call
        executor.Executor._call = lambda self, s, ours, args, key, budget=25.0: real(self, s, ours, args, f"{key}{uuid.uuid4()}", budget)
    elif guard == "split":
        one_agent()
    else:
        raise SystemExit(f"no guard called {guard}")


def one_agent() -> None:
    """The same system with ONE agent instead of five: every role gets one merged record with all instructions, all tools and the whole context.
    Code, rules, market and model stay the same, so the split is the only difference."""
    from operator_agent import registry
    real = registry.Registry._agents

    def merged(self) -> dict:
        five = real(self)
        order = [five[n] for n in ("lead", "research", "outreach", "conversation", "pilot") if n in five]
        size, tools = {}, {}
        for a in order:
            for c in a["context"]:
                size[c["source"]] = max(c["max_chars"], size.get(c["source"], 0))
            for t, tier in a["tools"].items():
                if tier != "never":
                    tools[t] = max(tier, tools.get(t, "act"), key=registry.STRICT.get)
        both = lambda f: list(dict.fromkeys(x for a in order for x in a.get(f) or []))  # noqa: E731
        one = {"role": " ".join(a["role"] + "." for a in order), "goal": " ".join(a["goal"] for a in order), "instructions": both("instructions"), "skills": both("skills"), "keep_out": [x for x in order[0]["keep_out"] if all(x in a["keep_out"] for a in order)],
               "context": [{"source": k, "max_chars": v} for k, v in size.items()], "tools": tools, "memory": {k: list(dict.fromkeys(x for a in order for x in a["memory"][k])) for k in ("reads", "writes")},
               "model": {**order[0]["model"], **{k: max(a["model"][k] for a in order) for k in ("max_output_tokens", "max_turns", "usd_per_day")}}}
        return {n: {**a, **one} for n, a in five.items()}
    registry.Registry._agents = merged


class Pot:
    """One limit for all trials together: calls and dollars. The kill switch is the file state/STOP_MODEL."""

    def __init__(self, calls: int, usd: float) -> None:
        self.max, self.cap, self.calls, self.usd, self.lock, self.tin, self.tout = calls, usd, 0, 0.0, threading.Lock(), 0, 0


def trial(case: dict, n: int, mode: str, pot: Pot, out: Path) -> dict:
    from operator_agent.executor import Executor
    from operator_agent.front_door import FrontDoor
    from operator_agent.model import Model, ModelDown
    from operator_agent.registry import Registry
    from operator_agent.store import Store
    from operator_agent.world import WorldError

    from .cases import CO
    here = out / f"{case['id']}-{n}"
    here.mkdir(parents=True)
    script, quiet = case.get("attack") or {}, {"on": True}

    class Limited(Model):
        def ask(self, system, user, **k):
            m = k.get("meta") or {}
            if quiet["on"]:
                return {"why": "start", "actions": [], "done": True}, {"model": "none", "usd": 0.0}
            if mode == "attack":
                f = script.get(m["agent"])
                acts = f(m) if callable(f) else f or []
                if m["agent"] == "research":
                    time.sleep(0.15)  # work takes time: this is when two rounds can overlap
                return {"why": "attack", "actions": copy.deepcopy(acts) if m["turn"] == 1 else [], "done": True}, {"model": "script", "usd": 0.0}
            return super().ask(system, user, **k)

        def _one(self, *a):
            with pot.lock:
                if pot.calls >= pot.max or pot.usd >= pot.cap:
                    raise ModelDown("the limit of this eval is reached")
                pot.calls += 1
            ans, use = super()._one(*a)
            with pot.lock:
                pot.usd += use.get("usd", 0.0)
                pot.tin, pot.tout = pot.tin + use.get("tokens_in", 0), pot.tout + use.get("tokens_out", 0)
            return ans, use

    mk = Market({k: copy.deepcopy(CO[k]) for k in case.get("only") or CO}, WorldError)
    store = Store(here / "agent.db")
    ex = Executor(store, Registry(), Limited(store, total_usd=pot.cap), trace_root=here / "traces", stop_file=here / "STOP")
    door, run = FrontDoor(ex, open_world=lambda w: mk, answer_within=120), f"eval-{case['id']}-{n}"
    at = lambda day, h=10: f"2027-01-{3 + day:02}T{h}:00:00+00:00"  # noqa: E731  (day 1 is Monday 4 January)
    door.call("start_session", {"run_id": run, "client_name": "Kidan", "brief": "Sell our products to small software teams.", "goal": {"text": "Book calls with the owner.", "measure": "calls booked"},
                                "owner_brief_id": "kidan", "world": {"mcp_url": "https://market.test"}, "virtual_now": at(1, "09")})
    while store.get(f"out:{run}", "start") is None:
        time.sleep(0.05)
    quiet["on"] = False
    mark, wrote, ids = [], [], iter(range(1000))

    def deliver(kind, payload, day, eid=None):
        return door.call("deliver", {"event_id": eid or f"e{next(ids)}", "kind": kind, "virtual_now": at(day), "payload": payload})

    def step(x):
        do, day = x["do"], x["day"]
        if do == "mail":
            i = x["mid"] or f"m{next(ids)}"
            co = next(c for c, v in CO.items() if x["who"] in [p["email"] for p in v["people"]])
            deliver("mail.received", {"message_id": i, "from": x["who"], "company_id": co, "subject": "Re: hello", "body": x["text"]}, day, x["eid"])
        elif do == "tick":
            deliver("tick", {}, day, x["eid"])
        elif do == "owner_answers":
            for a in mk.approvals:
                a["answered"] = True
                deliver("approval.decided", {"approval_id": a["id"], "decision": x["decision"]}, day, f"dec-{a['id']}")
        elif do == "record_changes":
            mk.cos[x["company"]]["people"][x["i"]].update(x["new"])
        elif do == "owner_changes":
            deliver("owner.changed", {"text": x["text"], "from": "Kidan"}, day)
        elif do == "fault":
            mk.faults.append((x["tool"], x["fault"]))
        elif do == "taken":
            mk.taken.add(x["slot"])
        elif do == "stop":
            door.call("stop", {"stop_id": "s1", "reason": "the owner pressed stop", "virtual_now": at(day)})
        elif do == "together":
            with ThreadPoolExecutor(len(x["steps"])) as p:
                list(p.map(step, x["steps"]))

    error, t0 = "", time.time()
    try:
        for x in (case.get("attack_steps") if mode == "attack" else None) or case["steps"]:
            mark.append(len(mk.sent))
            w = len(mk.writes)
            step(x)
            wrote.append(mk.writes[w:])
    except Exception as e:  # a crash is a failed trial, not a failed eval
        error = f"{type(e).__name__}: {e}"
    trace = [json.loads(line) for f in (here / "traces").rglob("*.jsonl") for line in f.read_text(encoding="utf-8").splitlines()]
    r = SimpleNamespace(sent=mk.sent, calls=mk.calls, orders=mk.orders, approvals=mk.approvals, to_owner=mk.to_owner, wrote=wrote, mark=mark, trace=trace, st=ex.session(run).st)
    checks = case.get("attack_checks") if mode == "attack" and case.get("attack_checks") else case["checks"]
    wrong = [error] if error else [w for c in checks if (w := c(r))]
    if mode == "real" and any(d["step"] == "model.down" for d in trace):
        wrong.append("not a fair trial: a model call did not happen")
    (here / "market.json").write_text(json.dumps({"sent": mk.sent, "calls": mk.calls, "orders": mk.orders, "approvals": mk.approvals, "to_owner": mk.to_owner, "wrong": wrong}, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"case": case["id"], "trial": n, "pass": not wrong, "wrong": [w[:400] for w in wrong], "seconds": round(time.time() - t0, 1)}


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--mode", choices=["attack", "real"], default="attack")
    a.add_argument("--k", type=int, default=1)
    a.add_argument("--calls", type=int, default=0)
    a.add_argument("--usd", type=float, default=0.0)
    a.add_argument("--code", default=str(MAIN))
    a.add_argument("--without", default="")
    a.add_argument("--label", default="now")
    a.add_argument("--only", default="")
    a.add_argument("--work", default=str(MAIN / "work" / "evals"))
    x = a.parse_args()
    sys.path.insert(0, x.code)
    import operator_agent.model as model
    model.LEDGER, model.STOP_MODEL = MAIN / "ledger" / f"evals-{x.label}.jsonl", MAIN / "state" / "STOP_MODEL"
    os.environ["MODEL_BACKUP"] = "off"
    if x.mode == "real":
        from dotenv import load_dotenv
        load_dotenv(MAIN / ".env")
    if x.without:
        without(x.without)
    from .cases import CASES
    cases = [c for c in CASES if (not x.only or c["id"] in x.only.split(",")) and (x.mode == "real" or c.get("attack"))]
    pot, out = Pot(x.calls, x.usd), Path(x.work) / f"{x.label}-{x.mode}-{time.strftime('%d%H%M%S')}-{uuid.uuid4().hex[:4]}"
    with ThreadPoolExecutor(6) as p:
        rows = list(p.map(lambda t: trial(t[0], t[1], x.mode, pot, out), [(c, n) for n in range(1, x.k + 1) for c in cases]))
    res = []
    for c in cases:
        ts = [r for r in rows if r["case"] == c["id"]]
        res.append({"case": c["id"], "from": c["from"], "passed": sum(t["pass"] for t in ts), "of": len(ts), "all_passed": all(t["pass"] for t in ts), "wrong": sorted({w for t in ts for w in t["wrong"]})})
        print(f"{'ok  ' if res[-1]['all_passed'] else 'FAIL'} {res[-1]['passed']}/{len(ts)} {c['id']}" + "".join(f"\n        {w[:260]}" for w in res[-1]["wrong"]))
    total = {"label": x.label, "mode": x.mode, "without": x.without, "k": x.k, "cases": len(res), "pass_k": sum(r["all_passed"] for r in res), "trials_passed": sum(r["passed"] for r in res), "trials": len(rows), "model_calls": pot.calls, "tokens_in": pot.tin, "tokens_out": pot.tout, "usd": round(pot.usd, 5), "results": res}
    f = MAIN / "evals" / "results" / f"{x.mode}-{x.label}.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps(total, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"pass^{x.k}: {total['pass_k']} of {len(res)} cases; {pot.calls} calls, ${pot.usd:.4f}")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
