import json
import shutil

import pytest

from operator_agent.context import Context
from operator_agent.model import Model, ModelDown, parse
from operator_agent.registry import Registry
from operator_agent.store import REPO, Store


def test_all_entries_pass_their_schema():
    r = Registry()
    assert not r.rejected and len(r.agents) >= 5 and len(r.products) >= 2


def test_a_bad_entry_is_refused_and_a_child_cannot_loosen(tmp_path):
    shutil.copytree(REPO / "registry", tmp_path / "r")
    p = tmp_path / "r" / "products" / "backlog-review.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["offer"]["prices"][0]["amount"] = None  # live without a price
    p.write_text(json.dumps(d), encoding="utf-8")
    b = tmp_path / "r" / "agents" / "base.json"
    e = json.loads(b.read_text(encoding="utf-8"))
    e["tools"]["order_pilot"] = "wait"
    b.write_text(json.dumps(e), encoding="utf-8")
    q = tmp_path / "r" / "agents" / "pilot.json"
    f = json.loads(q.read_text(encoding="utf-8"))
    f["tools"]["order_pilot"] = "act"
    q.write_text(json.dumps(f), encoding="utf-8")
    r = Registry(tmp_path / "r")
    assert "backlog-review" not in r.products and "pilot" not in r.agents and len(r.rejected) == 2


def test_memory_replaces_and_forgets(kit):
    m = kit.s.st.mem
    m.put("prospect", "acme", "budget", "zz-one", "mail 1", "2027-01-01")
    m.put("prospect", "acme", "budget", "zz-two", "mail 2", "2027-01-02")
    assert [n["text"] for n in m.live("prospect", "acme", "budget")] == ["zz-two"]
    m.put("prospect", "acme", "opt_out", "stop", "mail 3", "2027-01-03", {"scope": "company"})
    m.forget("acme", "2027-01-04", "asked")
    assert "zz-" not in json.dumps(m.dump()) and m.get("prospect", "acme", "opt_out")


def test_a_promise_survives_when_old_mail_is_cut(kit):
    for i in range(30):
        kit.mail(f"e{i}", f"mail {i} " + "long text " * 80, at=f"2027-01-04T10:{i:02d}:00+00:00")
    kit.act("conversation", "promise", {"prospect": "acme", "text": "send the security answers", "due": "2027-01-20"})
    text, sizes = Context(kit.s.st, {"kind": "tick"}, "acme", "ana@acme.test").build(kit.reg.agents["conversation"]["context"])
    assert "send the security answers" in text and sizes["thread"] <= 4100 and "left out" in text


def test_an_agent_sees_only_its_own_prospect(kit):
    kit.mail("e1", "our secret budget is big", frm="z@zeta.test", company="zeta")
    kit.mail("e2", "hello")
    seen = [u for a, u in kit.asked if a == "conversation"][-1]
    assert "secret budget" not in seen and "zeta" not in seen


def test_budget_and_stop_note(tmp_path, monkeypatch):
    import operator_agent.model as mod
    s = Store(tmp_path / "m.db")
    m = Model(s, total_usd=0.0)
    monkeypatch.setattr(mod, "STOP_MODEL", tmp_path / "none")
    monkeypatch.setattr(mod, "_env", lambda n, d="": "")
    ask = lambda: m.ask("s", "u", run="r", agent="lead", day="d", route="small", max_tokens=500, agent_day_usd=1, run_usd=1)
    with pytest.raises(ModelDown, match="budget"):
        ask()
    (tmp_path / "none").write_text("")
    with pytest.raises(ModelDown, match="STOP"):
        ask()


def test_parse_forgives_wrapping():
    assert parse('```json\n{"a": 1}\n```') == {"a": 1} and parse('Sure! {"a": 2} done') == {"a": 2}
