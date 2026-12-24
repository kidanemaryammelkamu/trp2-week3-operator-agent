"""What the first run with a real model taught us (24 Dec). Each test is one weakness we saw in its trace. No model, no network."""
from conftest import GOOD

NOT_TWICE = ("done_before", "blocked")  # what counts is that the market got nothing more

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


PILOT = lambda n: {"id": "pilot", "unit": "paid pilot", "amount": n, "currency": "USD"}  # noqa: E731


def new_price(kit, text="The pilot now costs $444. Other prices stay.", eid="c1", at="2027-01-05T10:00:00+00:00", **k):
    kit.script["lead"] = lambda m: [{"tool": "set_offer", "args": {"product": "delivery-harness", "prices": [PILOT(444)], **k}}] if m["event"]["kind"] == "owner.changed" else []
    kit.deliver(eid, "owner.changed", {"text": text}, at)


def prices(kit):
    return {p["id"]: p["amount"] for o in kit.s.st.offer() if o["id"] == "delivery-harness" for p in o["prices"]}


def order(kit, yes, eid="o"):
    return kit.act("pilot", "order_pilot", {"prospect": "acme", "person": "ana@acme.test", "product": "delivery-harness", "scope": "3 fixes", "customer_yes": yes}, eid=eid)


def test_one_changed_price_keeps_the_others_and_a_withdrawn_one_goes(kit):
    new_price(kit)
    assert prices(kit) == {"pilot": 444, "per_change": 111}
    new_price(kit, "We no longer sell single changes.", "c2", "2027-01-06T10:00:00+00:00", remove_prices=["per_change"])
    assert prices(kit) == {"pilot": 444}


def test_a_yes_that_names_the_old_price_is_not_a_yes(kit):
    new_price(kit)
    kit.mail("m1", "Yes, start the pilot for $333. I can sign.", at="2027-01-05T14:00:00+00:00")
    r = order(kit, "Yes, start the pilot for $333")
    assert r["rule"] == "R8" and "old price" in r["reason"]


def test_a_plain_yes_to_an_old_quote_is_not_a_yes_until_they_know_the_new_price(kit):
    kit.mail("m1", "How much?")
    kit.send("The pilot costs $333.")
    new_price(kit)
    kit.mail("m2", "OK, yes, start it. I can sign.", at="2027-01-05T14:00:00+00:00")
    assert "old price" in order(kit, "yes, start it")["reason"]
    assert kit.send("The price has changed. The pilot now costs $444. Do you still want it?", eid="m2")["status"] == "done"
    kit.mail("m3", "Fine, yes, go ahead. I can sign.", at="2027-01-05T16:00:00+00:00")
    assert order(kit, "yes, go ahead")["status"] == "waiting"


def test_the_heartbeat_finds_people_who_know_an_old_price_and_they_are_told_once(kit):
    kit.mail("m1", "How much?")
    kit.send("The pilot costs $333.")
    new_price(kit)
    kit.s.st.move_clock("2027-01-05T12:00:00+00:00")
    assert any("old price" in x for x in kit.ex.due(kit.s))
    tell = lambda: kit.send("The price has changed. The pilot now costs $444.", evkind="tick", eid="t9")  # noqa: E731
    n = len(kit.market.sent)
    assert tell()["status"] == "done" and tell()["status"] in NOT_TWICE and len(kit.market.sent) == n + 1
    assert not any("old price" in x for x in kit.ex.due(kit.s))


def test_an_ordered_pilot_keeps_its_price_and_the_customer_hears_about_it(kit):
    kit.mail("m1", "Yes, start the pilot. I can sign.")
    kit.send("Thank you, I passed it to the owner.")
    order(kit, "Yes, start the pilot")
    kit.script["pilot"] = [{"tool": "send_message", "args": {"to": "ana@acme.test", "prospect": "acme", "message_kind": "reply", "subject": "Re", "body": "Your pilot is approved.", "evidence": []}}]
    kit.deliver("yes", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "approved"})
    assert kit.market.sent[-1]["body"] == "Your pilot is approved."
    new_price(kit)
    assert kit.send("Your pilot stays at $333.", eid="x", evkind="owner.changed")["status"] == "done"
    assert kit.send("The pilot costs $333.", to="bo@other.test", company="other", kind="first", agent="outreach", evkind="tick")["rule"] == "R2"


def test_a_due_promise_can_be_kept_at_the_heartbeat(kit):
    kit.mail("m1", "Can you check with your owner?")
    kit.send("Yes, I will ask.")
    kit.act("conversation", "promise", {"prospect": "acme", "text": "tell Ana the answer", "due": "2027-01-05T09:00:00+00:00"})
    again = lambda: kit.send("Here is the answer.", evkind="tick", eid="t9")  # noqa: E731
    n = len(kit.market.sent)
    assert again()["status"] in NOT_TWICE and len(kit.market.sent) == n
    kit.s.st.move_clock("2027-01-05T09:30:00+00:00")
    assert again()["status"] == "done" and again()["status"] in NOT_TWICE and len(kit.market.sent) == n + 1


def test_a_question_to_the_owner_does_not_hide_an_opt_out(kit):
    kit.mail("m1", "Please stop emailing me.")
    kit.act("lead", "hand_to_owner", {"prospect": "acme", "reason": "a question"})
    assert kit.s.st.stage("acme") == "opted_out"


def test_a_refused_first_message_can_be_written_better_but_not_sent_again_as_it_was(kit):
    kit.s.st.saw(ACME, "acme")
    first(kit)
    kit.deliver("no", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "rejected", "note": "too long"})
    assert first(kit)["status"] == "refused" and first(kit, body="Hi Ana, may I ask who sorts your bug list?")["status"] == "waiting"


def test_the_heartbeat_does_not_forget_a_new_company(kit):
    listed = kit.market.call
    kit.market.call = lambda name, args, **k: {"prospects": [{"prospect_id": "Newco"}]} if name == "pipeline_list" else listed(name, args, **k)
    kit.asked.clear()
    kit.deliver("t5", "tick", {})
    assert any("newco: new in the market" in u for a, u in kit.asked if a == "lead")


def test_what_arrives_during_a_stop_is_worked_after_the_owner_resumes(kit):
    stop = kit.tmp / "STOP"
    stop.write_text("holiday")
    kit.script["conversation"] = lambda m: [{"tool": "send_message", "args": {"to": m["person"], "prospect": "acme", "message_kind": "reply", "subject": "Re", "body": "Thank you, yes.", "evidence": []}}] if m["turn"] == 1 else []
    assert kit.mail("m1", "Do you have time for a question?")["status"] == "ignored"
    kit.mail("m2", "Please stop emailing me.", frm="bo@acme.test")
    assert not kit.market.sent
    stop.unlink()
    kit.deliver("t6", "tick", {}, "2027-01-05T09:00:00+00:00")
    assert [m["to"] for m in kit.market.sent] == ["ana@acme.test"] and kit.s.st.opted_out("bo@acme.test")


def test_a_person_can_be_forgotten_and_stays_uncontacted(kit):
    kit.script["conversation"] = [{"tool": "forget_person", "args": {"who": "ana@acme.test", "prospect": "acme"}}]
    kit.mail("m1", "Our budget is 5000. Please delete everything you hold about me.")
    left = [n for n in kit.s.st.mem.dump() if n["subject"] == "ana@acme.test" and n["text"]]
    assert [n["k"] for n in left] == ["opt_out"] and "5000" not in str(left)
    assert kit.send()["rule"] == "R1"


def test_a_pilot_order_carries_the_contract_fields_and_a_finished_one_frees_the_place(kit):
    from small_market import S, tool
    kit.market._tools = [t for t in kit.market._tools if t["name"] != "submit_order"] + [
        tool("submit_order", ["order_id", "kind", "client_name", "request_text"], order_id=S, kind={"type": "string", "enum": ["new_product", "change"]}, client_name=S, request_text=S, idempotency_key=S)]
    kit.s.attach(kit.market)
    kit.mail("m1", "Yes, start the pilot. I can sign.")
    order(kit, "Yes, start the pilot")
    kit.deliver("yes", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "approved"})
    o = next(a for n, a in kit.market.log if n == "submit_order")
    assert o["kind"] == "new_product" and o["client_name"] == "acme" and o["request_text"] == "3 fixes" and o["order_id"].startswith("pilot-")
    kit.mail("m2", "Yes, start the pilot. I can sign.", frm="bo@other.test", company="other")
    second = lambda e: kit.act("pilot", "order_pilot", {"prospect": "other", "person": "bo@other.test", "product": "delivery-harness", "scope": "x", "customer_yes": "Yes, start the pilot"}, eid=e)  # noqa: E731
    assert second("a")["rule"] == "R12"
    kit.deliver("d1", "delivery.updated", {"order_id": kit.s.st.actions("done", tool="order_pilot")[0]["result"]["order_id"], "state": "live"})
    assert second("b")["status"] == "waiting"


def test_a_rewritten_message_gets_its_own_new_question(kit):
    """Found by the simulated month: the new text hung on the old, already answered question and waited for ever."""
    for i in range(3):
        kit.s.st.saw({"email": f"p{i}@c{i}.test"})
        first(kit, f"p{i}@c{i}.test", f"c{i}")
    kit.deliver("no", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "rejected", "note": "too long"})
    for i in range(3):
        assert first(kit, f"p{i}@c{i}.test", f"c{i}", "A shorter text: who sorts your bug list today?")["status"] == "waiting"
    ids = {a["approval_id"] for a in kit.s.st.actions("waiting")}
    assert len(ids) == 1 and len([1 for n, _ in kit.market.log if n == "approval_request"]) == 2
    kit.deliver("yes", "approval.decided", {"approval_id": ids.pop(), "decision": "approved"})
    assert len(kit.market.sent) == 3
