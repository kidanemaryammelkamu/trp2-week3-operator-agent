import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from small_market import SmallMarket

from operator_agent.executor import Executor
from operator_agent.front_door import FrontDoor
from operator_agent.model import Model
from operator_agent.registry import Registry
from operator_agent.store import Store

GOOD = "Hello Ana, I saw that your team keeps a long list of small Python fixes. Would a short call next week help?"


class Kit:
    """An agent with a small market and a scripted 'model' (a plain function). The prices here are TEST prices only."""

    def __init__(self, tmp: Path, market=None, script=None, within=10):
        self.tmp, self.market, self.asked = tmp, market or SmallMarket(), []
        self.script = script or {}
        self.reg = Registry()
        for p in self.reg.products.values():
            p = copy.deepcopy(p)
            p["status"] = "live"
            for x in p["offer"]["prices"]:
                x["amount"] = {"per_change": 111, "pilot": 333, "review": 77}[x["id"]]
            self.reg.products[p["id"]] = p
        self.open(within)

    def open(self, within=10):
        self.store = Store(self.tmp / "t.db")
        self.ex = Executor(self.store, self.reg, Model(self.store, fake=self.model), trace_root=self.tmp / "traces", stop_file=self.tmp / "STOP")
        self.door = FrontDoor(self.ex, open_world=lambda w: self.market, answer_within=within)

    def model(self, system, user, meta):
        self.asked.append((meta["agent"], user))
        f = self.script.get(meta["agent"])
        acts = f(meta) if callable(f) else (f or []) if meta["turn"] == 1 else []
        return {"why": "script", "actions": acts, "done": True}

    def start(self, run="r1"):
        self.run = run
        out = self.door.call("start_session", {"run_id": run, "client_name": "Test", "brief": "Sell.", "goal": {"text": "calls", "measure": "calls"}, "owner_brief_id": "kidan",
                                               "world": {"mcp_url": "https://market", "operator_token": "tok"}, "virtual_now": "2027-01-04T09:00:00+00:00"})
        self.deliver("t0", "tick", {}, "2027-01-04T09:00:00+00:00")
        return out

    @property
    def s(self):
        return self.ex.session(self.run)

    def deliver(self, eid, kind, payload, at="2027-01-04T10:00:00+00:00"):
        return self.door.call("deliver", {"event_id": eid, "kind": kind, "virtual_now": at, "payload": payload})

    def mail(self, eid, body, frm="ana@acme.test", at="2027-01-04T10:00:00+00:00", company="acme", mid=None):
        return self.deliver(eid, "mail.received", {"message_id": mid or f"in-{eid}", "from": frm, "company_id": company, "subject": "Re: hello", "body": body}, at)

    def act(self, agent, tool, args, kind="tick", eid="e"):
        return self.ex.act(self.s, agent, tool, args, {"event_id": eid, "kind": kind, "payload": {}})

    def send(self, body=GOOD, kind="reply", to="ana@acme.test", company="acme", agent="conversation", eid="e", evkind="mail.received", **k):
        self.s.st.saw({"email": to.split("<")[-1].strip(">").lower()})  # as if a record named this person
        return self.act(agent, "send_message", {"to": to, "prospect": company, "message_kind": kind, "subject": "Hello", "body": body, "evidence": [], **k}, evkind, eid)


@pytest.fixture
def kit(tmp_path):
    k = Kit(tmp_path)
    k.start()
    return k
