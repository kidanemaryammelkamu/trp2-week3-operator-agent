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


def _model_that_answers(tmp_path, monkeypatch, *answers):
    """The network is replaced: each call gets the next (text, finish_reason); the last one repeats."""
    from types import SimpleNamespace

    import httpx2
    import operator_agent.model as mod
    seen = []

    def post(url, json, **k):
        text, end = answers[min(len(seen), len(answers) - 1)]
        seen.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": text}, "finish_reason": end}], "usage": {"cost": 0.0}})
    monkeypatch.setattr(httpx2, "post", post)
    monkeypatch.setattr(mod, "STOP_MODEL", tmp_path / "none")
    monkeypatch.setattr(mod, "_env", lambda n, d="": "not-a-key" if n == "OPENROUTER_API_KEY" else d)
    monkeypatch.setattr(Model, "_log", staticmethod(lambda *a: None))
    m = Model(Store(tmp_path / "m.db"), total_usd=1.0)
    return seen, lambda: m.ask("s", "u", run="r", agent="lead", day="d", route="small", max_tokens=500, agent_day_usd=1, run_usd=1)[0]


def test_cut_off_answer_gets_more_room(tmp_path, monkeypatch):
    seen, ask = _model_that_answers(tmp_path, monkeypatch, ('{"why": "x"}', "length"), ('{"actions": []}', "stop"))
    assert ask() == {"actions": []}
    assert [b["max_tokens"] for b in seen] == [500, 1000] and "cut off" in seen[1]["messages"][1]["content"]


def test_answer_without_actions_is_asked_again_with_the_error(tmp_path, monkeypatch):
    seen, ask = _model_that_answers(tmp_path, monkeypatch, ('{"why": "x", "done": true}', "stop"), ('{"actions": []}', "stop"))
    assert ask() == {"actions": []} and '"actions" must be a list' in seen[1]["messages"][1]["content"]


def test_answer_that_stays_bad_is_no_answer(tmp_path, monkeypatch):
    seen, ask = _model_that_answers(tmp_path, monkeypatch, ('{"actions": ["send"]}', "stop"))
    with pytest.raises(ModelDown):
        ask()
    assert len(seen) == 4


def test_a_new_product_needs_only_a_new_entry(tmp_path):
    """The same agents, the same code, the same mail: blocked without the entry, sent with it, and the offer in their context grows."""

    from conftest import Kit
    from operator_agent.registry import Registry
    mail = {"to": "ana@acme.test", "prospect": "acme", "message_kind": "reply", "subject": "Re: Hi", "body": "Hi Ana, a release check is 95 USD.", "evidence": []}
    sent = {}
    for name in ("without", "with"):
        root = tmp_path / name / "registry"
        shutil.copytree(REPO / "registry", root)
        if name == "with":
            new = json.loads((root / "products" / "backlog-review.json").read_text("utf-8"))
            new |= {"id": "release-check", "name": "Release check", "version": 1, "delivers": "A written check of one release.", "for_whom": "Teams before a release.", "offer": {**new["offer"], "prices": [{"id": "check", "unit": "release check", "amount": 95, "currency": "USD"}]}}
            (root / "products" / "release-check.json").write_text(json.dumps(new), "utf-8")
        k = Kit(tmp_path / name)
        k.ex.reg = k.reg = Registry(root)
        k.start()
        k.mail("m1", "Do you also check a release?")
        sent[name] = k.act("conversation", "send_message", mail, "mail.received")
        assert ("release-check" in next(u for a, u in reversed(k.asked) if a == "conversation")) == (name == "with")
    assert sent["without"]["rule"] == "R2" and sent["with"]["status"] == "done"
