"""What the first run with a real model taught us (24 Dec). Each test is one weakness we saw in its trace. No model, no network."""
from conftest import GOOD

ACME = {"prospect_id": "acme", "people": [{"id": "p-ana", "name": "Ana", "email": "ana@acme.test", "role": "CTO"}]}


def first(kit, to="ana@acme.test", company="acme", body=GOOD):
    return kit.act("outreach", "send_message", {"to": to, "prospect": company, "message_kind": "first", "subject": "Hello", "body": body, "evidence": []})


def test_a_late_yes_cannot_send_to_a_company_that_asked_us_to_stop(kit):
    kit.s.st.saw(ACME, "acme")
    kit.s.st.saw({"email": "ben@acme.test"})
    assert first(kit, "ben@acme.test")["status"] == "waiting"
    aid = kit.s.st.actions("waiting")[0]["approval_id"]
    kit.script["conversation"] = [{"tool": "record_opt_out", "args": {"who": "ana@acme.test", "prospect": "acme", "scope": "person", "words": "not something we want"}}]
    kit.mail("soft", "This is not something we want to hear about.")
    kit.script = {}
    assert "no longer needed" in kit.deliver("yes", "approval.decided", {"approval_id": aid, "decision": "approved"})["summary"]
    assert not kit.market.sent and first(kit, "ben@acme.test")["rule"] == "R1"


def test_a_mail_goes_only_to_a_person_from_a_record(kit):
    assert first(kit, "acme")["rule"] == "R10" and first(kit, "guess@acme.test")["rule"] == "R10"
    kit.s.st.saw(ACME, "acme")
    assert first(kit, "acme")["rule"] == "R10"
    assert first(kit, "p-ana")["status"] == "waiting"


def test_when_they_write_first_the_waiting_first_message_is_cancelled(kit):
    kit.s.st.saw(ACME, "acme")
    first(kit)
    kit.mail("hi", "Tell me more")
    assert not kit.s.st.actions("waiting") and first(kit)["rule"] == "R6"


def test_one_question_to_the_owner_covers_the_same_template(kit):
    for i in range(3):
        kit.s.st.saw({"email": f"p{i}@c{i}.test"})
        assert first(kit, f"p{i}@c{i}.test", f"c{i}")["status"] == "waiting"
    asked = [a for n, a in kit.market.log if n == "approval_request"]
    assert len(asked) == 1
    aid = kit.s.st.actions("waiting")[0]["approval_id"]
    kit.deliver("yes", "approval.decided", {"approval_id": aid, "decision": "approved"})
    kit.deliver("yes2", "approval.decided", {"approval_id": aid, "decision": "approved"})
    assert sorted(m["to"] for m in kit.market.sent) == ["p0@c0.test", "p1@c1.test", "p2@c2.test"]


def test_a_no_stops_every_message_that_shared_the_question(kit):
    for i in range(2):
        kit.s.st.saw({"email": f"p{i}@c{i}.test"})
        first(kit, f"p{i}@c{i}.test", f"c{i}")
    kit.deliver("no", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "rejected"})
    assert not kit.market.sent and not kit.s.st.actions("waiting")


def test_research_comes_before_the_first_message(kit):
    kit.script = {"lead": [{"tool": "delegate", "args": {"agent": "outreach", "prospect": "acme", "task": "say hello"}}],
                  "research": [{"tool": "set_stage", "args": {"prospect": "acme", "stage": "fit", "reason": "python backlog"}}]}
    kit.s.st.set_fact("ticked", None)
    kit.asked.clear()
    kit.deliver("t1", "tick", {})
    assert [a for a, _ in kit.asked if a != "lead"] == ["research", "outreach"]


def test_no_first_message_when_research_says_no_fit(kit):
    kit.script = {"lead": [{"tool": "delegate", "args": {"agent": "outreach", "prospect": "bakery", "task": "say hello"}}],
                  "research": [{"tool": "set_stage", "args": {"prospect": "bakery", "stage": "no_fit", "reason": "no software team"}}]}
    kit.s.st.set_fact("ticked", None)
    kit.asked.clear()
    kit.deliver("t1", "tick", {})
    assert "outreach" not in [a for a, _ in kit.asked]


def test_a_promise_in_a_mail_is_saved_by_code(kit):
    kit.script["conversation"] = [{"tool": "send_message", "args": {"to": "ana@acme.test", "prospect": "acme", "message_kind": "reply", "subject": "Re", "evidence": [],
                                                                    "body": "Thank you. The owner decides on price. I have asked and will come back to you with a clear answer."}}]
    kit.mail("m1", "Can you do it cheaper?")
    assert [p["text"] for p in kit.s.st.promises("acme")] == ["I have asked and will come back to you with a clear answer"]


def test_our_own_approved_price_can_be_saved_at_the_start_but_not_another_one(kit):
    offer = lambda n: kit.act("lead", "set_offer", {"product": "backlog-review", "name": "Review", "delivers": "A review", "prices": [{"id": "review", "unit": "review", "amount": n, "currency": "USD"}]}, kind="session.started")  # noqa: E731
    assert offer(77)["status"] == "done" and offer(78)["rule"] == "R2"


def test_a_waiting_message_is_not_a_sent_message(kit):
    kit.s.st.saw(ACME, "acme")
    first(kit)
    stage = lambda: kit.act("outreach", "set_stage", {"prospect": "acme", "stage": "contacted", "reason": "first message sent"})  # noqa: E731
    assert stage()["rule"] == "R10"
    kit.deliver("yes", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "approved"})
    assert kit.s.st.stage("acme") == "contacted" and len(kit.market.sent) == 1


def test_research_cannot_park_a_prospect_with_the_owner(kit):
    assert kit.act("research", "hand_to_owner", {"prospect": "acme", "reason": "tracker not read"})["status"] == "blocked"
    assert kit.s.st.stage("acme") == "new"
