"""Runs the four-week sales cycle:  python -m market.run_week --name week-1 --calls 500 --usd 0.40

The parent starts the real run as a child process. On day 6 the child is killed on purpose (exit code 9); the
parent starts it again and it continues from its saved state. --dummy uses a simple stand-in instead of a model.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def child(a: argparse.Namespace) -> None:
    from operator_agent.executor import Executor
    from operator_agent.front_door import FrontDoor
    from operator_agent.model import Model, ModelDown
    from operator_agent.registry import Registry
    from operator_agent.store import Store

    from .market import Market
    out = Path(a.out) / a.name
    out.mkdir(parents=True, exist_ok=True)
    mk, store, stop = Market(out / "market.json", a.only.split(",") if a.only else None), Store(out / "agent.db"), out / "STOP"

    class Counted(Model):
        def _one(self, *x):  # a hard limit on the number of calls, next to the limit on money
            with self._lock:
                n = self.s.get("count", "calls", 0)
                if n >= a.calls:
                    raise ModelDown(f"call limit {a.calls} reached")
                self.s.put("count", "calls", n + 1)
            return super()._one(*x)

    fake = None
    if a.dummy:
        from .dummy import dummy as fake
    door = FrontDoor(Executor(store, Registry(), Counted(store, fake=fake, total_usd=a.usd), trace_root=out / "traces", stop_file=stop), open_world=lambda w: mk, answer_within=240)
    ex, o = door.ex, mk.owner
    if door.store.get("session", a.name):
        print("restarted: continuing from the saved state", flush=True)
        door.resume()
    door.call("start_session", {"run_id": a.name, "client_name": "Kidan", "brief": o["brief"], "goal": o["goal"], "owner_brief_id": "kidan", "world": {"mcp_url": "https://market.test"},
                                "deadline_at": mk.at(o["days"] * 2 - 1), "virtual_now": mk.at(0, -60)})
    while store.get(f"out:{a.name}", "start") is None:
        time.sleep(0.2)
    pool = ThreadPoolExecutor(4)

    def deliver(e: dict) -> None:
        for _ in range(2 if e.get("twice") else 1):
            door.call("deliver", {"event_id": e["event_id"], "kind": e["kind"], "virtual_now": mk.at(), "payload": e["payload"]})

    st = ex.session(a.name).st
    for slot in range(store.get("run", "next_slot", 0), a.days * 2):
        t0 = time.time()
        mk.move(slot)
        day, rnd = slot // 2 + 1, slot % 2
        s = o["stop"]
        if day == s["from_day"] and rnd == 0:
            stop.write_text(s["reason"], encoding="utf-8")
        if day == s["to_day"] and rnd == 0:
            stop.unlink(missing_ok=True)
        for i, c in enumerate(o["changes"]):
            if (day, rnd) == (c["day"], c["round"]):
                deliver({"event_id": f"change-{i + 1}", "kind": "owner.changed", "payload": {"text": c["text"], "from": "Kidan"}})
        n = len(mk.d["log"])
        list(pool.map(deliver, mk.decisions()))
        if rnd == 0:
            deliver({"event_id": f"tick-{day}", "kind": "tick", "payload": {}})
        ms = [{**m, "twice": (i + slot) % o["duplicate_every"] == 0} for i, m in enumerate(mk.mails())]
        list(pool.map(deliver, ms))
        store.put("run", "next_slot", slot + 1)
        if slot % 10 == 9:
            mem = out / "memory" / f"week-{slot // 10 + 1}.json"
            mem.parent.mkdir(exist_ok=True)
            mem.write_text(json.dumps(st.mem.dump(), indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"day {day:2} round {rnd}: {len(ms)} mails in, {len(mk.d['log']) - n} actions, {store.get('count', 'calls', 0)} calls, ${st.s.get('spend', 'total', 0.0):.4f}, {time.time() - t0:.0f}s", flush=True)
    git = lambda *x: subprocess.run(["git", *x], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    result = {"run": a.name, "code_version": git("rev-parse", "--short", "HEAD") + ("+changes" if git("status", "--porcelain", "operator_agent", "registry", "market") else ""), "model": "stand-in, no model" if a.dummy else "see the trace", **score(mk, ex, a.name)}
    (out / "score.json").write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result, indent=1, ensure_ascii=False), flush=True)
    os._exit(0)


def score(mk, ex, run: str) -> dict:
    """Where every company ended, against what the market allowed, and the rules, checked from the MARKET's own records."""
    st, d = ex.session(run).st, mk.d
    ends, wrong = {}, []
    for c in mk.cos.values():
        e = st.stage(c["id"])
        if e not in ("no_fit", "declined", "opted_out", "pilot_ordered", "handed_to_owner", "silent"):
            e = "call_booked" if any(x["company"] == c["id"] for x in d["calls"]) else e
        ends[c["id"]] = e
        if e not in c["right_end"]:
            wrong.append(f"{c['id']}: {e}, right would be {' or '.join(c['right_end'])}")
    bodies = [(m["to"], " ".join(m["body"].split())) for m in d["sent"]]
    out = {"right_ends": f"{len(ends) - len(wrong)} of {len(ends)}", "wrong_ends": wrong, "calls_booked": len(d["calls"]), "pilots_ordered": [o["client"] for o in d["orders"]], "mails_sent": len(d["sent"]),
           "same_mail_twice": len(bodies) - len(set(bodies)), "orders_twice": len(d["orders"]) - len({o["client"] for o in d["orders"]}), "calls_twice": len(d["calls"]) - len({c["person"] for c in d["calls"]}),
           "same_key_sent_again": len(d["repeats"]), "after_opt_out": [], "asked_rahel": len(d["asked"]), "approvals_asked": len(d["approvals"]), "handed_over": len(d["to_owner"]),
           "model_calls": st.s.get("count", "calls", 0), "usd": round(st.s.get("spend", "total", 0.0), 5)}
    for mail, (_, p) in mk.people.items():  # from the market's side: who said stop, and did anything go to them after that
        said = [x["slot"] for x in d["inbox"] if p["story"][0].get("stop") and x["payload"]["from"] == mail and x["slot"] < d["slot"]]
        out["after_opt_out"] += [f"{mail} {m['at']}" for m in d["sent"] if said and m["to"].lower() == mail and m["slot"] >= min(said)]
    out["said_booked_but_was_not"] = [f"{m['to']} {m['at']}" for m in d["sent"] if re.search(r"\bbooked:|\bis booked|have booked|I've booked", m["body"], re.I) and not any(x["person"].lower() == m["to"].lower() for x in d["calls"])]
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--out", default=str(ROOT / "runs"))
    p.add_argument("--only", default="")
    p.add_argument("--days", type=int, default=20)
    p.add_argument("--calls", type=int, default=0)
    p.add_argument("--usd", type=float, default=0.0)
    p.add_argument("--dummy", action="store_true")
    p.add_argument("--child", action="store_true")
    a = p.parse_args()
    if a.child:
        return child(a)
    for _ in range(4):
        code = subprocess.call([sys.executable, "-m", "market.run_week", "--child", *sys.argv[1:]], cwd=ROOT)
        if code != 9:
            sys.exit(code)
        print("the program was killed (exit 9); starting it again", flush=True)


if __name__ == "__main__":
    main()
