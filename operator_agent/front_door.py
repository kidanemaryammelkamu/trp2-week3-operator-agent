"""The five tools Sim Hours calls (Operator contract v1). Each one answers the same thing to the same key.

Restaurant picture: the host at the door. The host writes every order in the book BEFORE it goes to the kitchen,
so a repeated order gets the same receipt and is cooked once.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from . import VERSION
from .executor import Executor
from .model import ROUTES
from .world import McpWorld

ANSWER_WITHIN_S = 50  # deliver has 60 s; after this we answer "accepted" and finish in the background


class ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def real(world: dict | None) -> bool:
    """Check contract sends an address that is not a market: never call it, and spend nothing."""
    return bool(world) and str(world.get("mcp_url", "")).startswith("https://") and ".example" not in str(world.get("mcp_url")) and ".invalid" not in str(world.get("mcp_url"))


class FrontDoor:
    def __init__(self, ex: Executor, open_world: Callable[[dict], Any] | None = None, answer_within: float = ANSWER_WITHIN_S) -> None:
        self.ex, self.store = ex, ex.store
        self.open_world = open_world or (lambda w: McpWorld(w["mcp_url"], w.get("operator_token", "")))
        self.is_real = real if open_world is None else (lambda w: bool(w))
        self.within = answer_within
        self.pool = ThreadPoolExecutor(8, thread_name_prefix="event")
        self.busy: dict[str, threading.Event] = {}
        self.ready: dict[str, threading.Event] = {}
        self._mk = threading.Lock()
        self.knock_s, self.knocking = 15.0, set()

    def call(self, tool: str, args: dict, run_id: str = "") -> dict:
        fn = {"describe": self.describe, "start_session": self.start_session, "deliver": self.deliver, "status": self.status, "stop": self.stop}.get(tool)
        if not fn:
            raise ToolError("unknown_tool", f"no tool {tool}")
        return fn(args or {}, run_id)

    # ---- 1 describe, 4 status ---------------------------------------------
    def describe(self, a: dict, run_id: str = "") -> dict:
        out = {"contract": "operator", "contract_version": "1", "name": "kidan-operator-agent", "version": VERSION,
               "models": sorted({m for r in ROUTES.values() for m in r}), "products": sorted(self.ex.reg.products),
               "capabilities": ["mail", "pipeline", "calendar", "approvals", "pilot_orders", "kill_switch"]}
        if url := os.environ.get("REPO_URL"):
            out["repo_url"] = url
        return out

    def status(self, a: dict, run_id: str = "") -> dict:
        run = run_id or self.store.get("door", "current", "")
        with self._mk:
            flying = [k.split("/", 1)[1] for k in self.busy if k.startswith(run + "/")]
        if not run:
            return {"state": "idle", "in_flight": [], "memory_version": "0"}
        s = self.ex.session(run)
        state = "stopped" if s.policy.stopped() else "working" if flying else "idle"
        return {"state": state, "in_flight": flying[:50], "memory_version": s.st.mem.version()}

    # ---- 2 start_session ---------------------------------------------------
    def start_session(self, a: dict, run_id: str = "") -> dict:
        run = str(a.get("run_id") or run_id or "")
        if not run:
            raise ToolError("invalid_input", "run_id is missing")
        ans, new = self.store.put_first("start", run, {"accepted": True, "message": "session open; the lead agent is reading the brief"})
        if not new:
            return ans
        self.store.put("door", "current", run)
        self.store.put("session", run, a)  # holds the token: only in state/, never in a trace
        s = self.ex.session(run)
        st = s.st
        st.move_clock(a.get("virtual_now"))
        st.set_fact("deadline", a.get("deadline_at"))
        st.set_fact("real", self.is_real(a.get("world")))
        self._seed(s, a)
        self._start(run, {"event_id": "start", "kind": "session.started", "virtual_now": a.get("virtual_now"),
                          "payload": {k: a.get(k) for k in ("client_name", "brief", "goal", "products", "deadline_at")}})
        self.ready.setdefault(run, threading.Event()).wait(self.within)  # say yes when the owner's rules are read, so the first mail already meets them
        return ans

    def _seed(self, s: Any, a: dict) -> None:
        """The owner's entry for this run. Our own business comes from the registry; another client brings its own brief."""
        st, reg = s.st, self.ex.reg
        base = next(iter(reg.owners.values()))
        mine = a.get("owner_brief_id") in reg.owners
        g = a.get("goal") if isinstance(a.get("goal"), dict) else {"text": str(a.get("goal") or ""), "measure": ""}
        owner = reg.owners[a["owner_brief_id"]] if mine else {**base, "id": "client", "name": str(a.get("client_name") or "the owner"), "goal": g}
        st.mem.put("business", "owner", "entry", "the owner's entry for this run", f"registry v{base['version']}" + ("" if mine else " + the client's brief"), st.now, owner)
        if mine:
            for p in reg.products.values():
                if p["status"] == "live":
                    v = {**p, "prices": p["offer"]["prices"], "approved_discounts_percent": p["offer"]["approved_discounts_percent"], "terms": p["offer"]["terms"]}
                    st.mem.put("business", "offer", p["id"], f"offer {p['id']} v{p['version']}", f"registry/products/{p['id']}.json v{p['version']}", st.now,
                               {k: x for k, x in v.items() if k not in ("offer", "lineage", "owner")})
        for t in (a.get("brief"), a.get("products"), g.get("text")):
            if t:
                st.add_owner_text(t if isinstance(t, str) else __import__("json").dumps(t))

    # ---- 3 deliver ----------------------------------------------------------
    def deliver(self, a: dict, run_id: str = "") -> dict:
        eid, kind = str(a.get("event_id") or ""), str(a.get("kind") or "")
        run = run_id or self.store.get("door", "current", "")
        if not eid or not kind:
            raise ToolError("invalid_input", "event_id and kind are needed")
        run = run or "no-session"
        if saved := self.store.get(f"answer:{run}", eid):
            self._knock(run)
            return saved
        ev = {"event_id": eid, "kind": kind, "virtual_now": a.get("virtual_now"), "payload": a.get("payload") or {}}
        done = self._start(run, ev)
        finished = done.wait(self.within)
        row = self.store.get(f"out:{run}", eid)
        ans = {"event_id": eid, "status": "accepted", "summary": "still working on it"} if not (finished and row) else {"event_id": eid, **row}
        return self.store.put_first(f"answer:{run}", eid, ans)[0]

    def webhook(self, wid: str, kind: str, body: Any, run_id: str = "") -> dict:
        """News from a service, such as the owner's decision. Same path as deliver: saved first, worked once. Answered within 10 s."""
        body = body if isinstance(body, dict) else {}
        kind, data = kind or str(body.get("type") or ""), body.get("data") if isinstance(body.get("data"), dict) else body
        run = run_id or self.store.get("door", "current", "")
        if run and kind == "approval.decided":
            self._start(run, {"event_id": f"hook:{wid}", "kind": kind, "virtual_now": None, "payload": data}).wait(min(8, self.within))  # its timestamp may be wall time, so it never moves our clock
        return {}

    def _start(self, run: str, ev: dict) -> threading.Event:
        """Save the event first, then work. A second copy of the event waits for the first one."""
        import json
        key = f"{run}/{ev['event_id']}"
        with self._mk:
            if key in self.busy:
                return self.busy[key]
            new = self.store.run("INSERT OR IGNORE INTO queue (run,event_id,kind,at,payload,state) VALUES (?,?,?,?,?,'new')",
                                 (run, ev["event_id"], ev["kind"], ev.get("virtual_now"), json.dumps(ev["payload"]))).rowcount == 1
            flag = threading.Event()
            if not new and self.store.get(f"out:{run}", ev["event_id"]):
                flag.set()
                return flag
            self.busy[key] = flag
        s = self.ex.session(run)
        if new:  # what must not wait for a model; reading and saving a mail is allowed also while the stop is on
            if ev["kind"] == "mail.received":
                s.st.move_clock(ev.get("virtual_now"))
                self.store.put(f"mail:{run}", ev["event_id"], self.ex.note_mail(s, ev))
            elif ev["kind"] == "owner.changed":
                s.st.set_fact("offer_change_pending", ev["event_id"])
        self.pool.submit(self._work, run, ev, key, flag)
        return flag

    def _work(self, run: str, ev: dict, key: str, flag: threading.Event) -> None:
        try:
            s = self.ex.session(run)
            if not s.st.fact("real", False):
                out = {"status": "handled", "summary": "contract check: no market behind this session, nothing done"}
            elif s.policy.stopped():
                out = {"status": "ignored", "summary": "the owner pressed stop; nothing done"}
            else:
                self._attach(s)
                self.ex.learn(s)
                self.ready.setdefault(run, threading.Event()).set()
                if ev["event_id"] == "start" and (b := s.st.fact("brief")):
                    ev = {**ev, "payload": {**ev["payload"], "owner_pages": b["pages"], "already_done_by_code": "offer, prices, evidence, limits and rules of these pages are saved, and the owner's people were asked. Save only what is missing or wrong."}}
                self.ex.look(s)
                self._held(run, ("held", "later") if ev["kind"] == "tick" else ("held",))
                out = {"status": "handled", "summary": self.ex.handle(run, ev)[:1900]}
        except Exception as e:  # one bad event must not stop the agent
            self.ex.session(run).trace.step("error", event=ev["event_id"], error=f"{type(e).__name__}: {e}")
            out = {"status": "deferred", "summary": f"not finished: {type(e).__name__}"}
        self.ready.setdefault(run, threading.Event()).set()  # also after a mistake or a contract check
        self.store.put(f"out:{run}", ev["event_id"], out)
        self.store.run("UPDATE queue SET state=? WHERE run=? AND event_id=?", ({"deferred": "later", "ignored": "held"}.get(out["status"], "done"), run, ev["event_id"]))
        with self._mk:
            self.busy.pop(key, None)
        flag.set()
        self._knock(run)

    def _knock(self, run: str) -> None:
        """A service was down and something is still open: knock every few seconds, and finish when it opens. Without this an order waits for the next event."""
        s = self.ex.session(run)
        with self._mk:
            if run in self.knocking or not self.ex.half_done(s):
                return
            self.knocking.add(run)

        def work() -> None:
            try:
                for _ in range(80):
                    time.sleep(self.knock_s)
                    if s.policy.stopped() or not self.ex.half_done(s):
                        return
                    self.ex.catch_up(s)
            except Exception as e:  # the next event tries again
                s.trace.step("error", event="knock", error=f"{type(e).__name__}: {e}")
            finally:
                with self._mk:
                    self.knocking.discard(run)
        threading.Thread(target=work, daemon=True, name="knock").start()

    def _held(self, run: str, states: tuple[str, ...]) -> None:
        """held: arrived while the stop was on, worked after the owner resumes. later: failed once, tried again at the heartbeat."""
        import json
        for r in self.store.rows(f"SELECT * FROM queue WHERE run=? AND state IN ({','.join('?' * len(states))}) ORDER BY seq", (run, *states)):
            if self.store.run("UPDATE queue SET state='work' WHERE run=? AND event_id=? AND state=?", (run, r["event_id"], r["state"])).rowcount == 1:
                ev = {"event_id": r["event_id"], "kind": r["kind"], "virtual_now": r["at"], "payload": json.loads(r["payload"])}
                if ev["kind"] != "tick":
                    self.ex.handle(run, ev)
                self.store.run("UPDATE queue SET state='done' WHERE run=? AND event_id=?", (run, r["event_id"]))

    def _attach(self, s: Any) -> None:
        with s.lock("attach"):  # the second event waits here until the first one has opened the market
            if s.world is None:
                s.attach(self.open_world(self.store.get("session", s.run)["world"]), self.store.get("maps", "fixed"))

    # ---- 5 stop -------------------------------------------------------------
    def stop(self, a: dict, run_id: str = "") -> dict:
        run = run_id or self.store.get("door", "current", "") or "no-session"
        sid = str(a.get("stop_id") or "stop")
        if old := self.store.get(f"stop:{run}", sid):
            return old
        n = self.ex.stop(run, str(a.get("reason") or ""))
        return self.store.put_first(f"stop:{run}", sid, {"stopped": True, "open_actions": n})[0]

    # ---- after a restart ------------------------------------------------------
    def resume(self) -> int:
        """Finish what the crash left: half-sent actions first, then unfinished events, in their old order."""
        run = self.store.get("door", "current", "")
        if not run or not self.store.get("session", run):
            return 0
        s = self.ex.session(run)
        if s.policy.stopped() or not s.st.fact("real"):
            return 0
        self._attach(s)
        s.trace.step("resume", at=time.strftime("%H:%M:%S"))
        self.ex.settle(s, {"event_id": "resume", "kind": "tick", "payload": {}})
        import json
        rows = self.store.rows("SELECT * FROM queue WHERE run=? AND state!='done' ORDER BY seq", (run,))
        for r in rows:
            self._start(run, {"event_id": r["event_id"], "kind": r["kind"], "virtual_now": r["at"], "payload": json.loads(r["payload"])})
        return len(rows)
