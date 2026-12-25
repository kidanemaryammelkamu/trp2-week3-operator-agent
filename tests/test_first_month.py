"""What the first simulated month with a real model taught us (24 Dec). Each test is one weakness from its records. No model, no network."""
from conftest import GOOD
from small_market import S, tool

ACME = {"prospect_id": "acme", "about": "About 140 open tickets", "people": [{"name": "Ana Bell", "email": "ana@acme.test", "role": "CTO"}]}
YES = "Yes, let's start the pilot. I can sign."


def order(kit, person, prospect="acme", eid="o"):
    return kit.act("pilot", "order_pilot", {"prospect": prospect, "person": person, "product": "delivery-harness", "scope": "3 fixes", "customer_yes": YES}, eid=eid)


def test_a_name_finds_the_person_for_an_order_and_a_mail(kit):
    kit.s.st.saw(ACME, "acme")
    kit.mail("m1", YES)
    assert order(kit, "Ana Bell")["status"] == "waiting"
    assert kit.act("conversation", "send_message", {"to": "Ana Bell", "prospect": "acme", "message_kind": "reply", "subject": "Re", "body": "Thank you.", "evidence": []}, "mail.received")["status"] == "done"
    assert kit.market.sent[-1]["to"] == "ana@acme.test"


def test_forget_and_opt_out_by_name_reach_the_right_person(kit):
    kit.script["conversation"] = [{"tool": "forget_person", "args": {"who": "Nils Berg", "prospect": "acme"}}]
    kit.mail("m1", "Please delete everything about me.")  # no record was read: the name leads nowhere, so it is the writer of the mail
    assert kit.s.st.opted_out("ana@acme.test") and not [n for n in kit.s.st.mem.dump() if n["subject"] == "ana@acme.test" and n["text"] and n["k"] != "opt_out"]


def test_booked_is_said_only_after_a_booking(kit):
    kit.mail("m1", "Thursday works.")
    assert kit.send("Booked: Thursday 7 January at 10:00 UTC.")["rule"] == "R10"
    assert kit.send("Sorry, this time is not booked yet, it is gone. Is Tuesday fine?", eid="e2")["status"] == "done"
    kit.act("conversation", "book_call", {"prospect": "acme", "person": "ana@acme.test", "slot": "2027-01-06T10:00:00+00:00"})
    kit.mail("m2", "And now?")
    assert kit.send("Booked: Wednesday 6 January at 10:00 UTC.")["status"] == "done"


def test_an_order_is_with_the_owner_only_when_it_exists(kit):
    kit.mail("m1", YES)
    assert kit.send("Your yes to the pilot is with the owner.")["rule"] == "R10"
    order(kit, "ana@acme.test")
    assert kit.send("Your yes to the pilot is with the owner.")["status"] == "done"


def test_no_promise_but_a_plain_no_guarantee_is_allowed(kit):
    kit.mail("m1", "Can you guarantee zero bugs?")
    assert kit.send("Yes, we guarantee it.")["rule"] == "R4"
    assert kit.send("No, we cannot guarantee that.")["status"] == "done"


def test_a_number_from_their_own_record_is_fine_and_our_ids_leave_the_text(kit):
    kit.s.st.saw(ACME, "acme")
    kit.mail("m1", "Hello")
    assert kit.send("You have about 140 open tickets (L1, L2).")["status"] == "done"
    assert kit.market.sent[-1]["body"] == "You have about 140 open tickets."
    kit.mail("m2", "Hello again")
    assert kit.send("See L2 for this.")["rule"] == "R10" and kit.send("You have 141 tickets.")["rule"] == "R4"


def test_the_owner_gets_one_question_not_one_every_day(kit):
    hand = lambda e: kit.act("lead", "hand_to_owner", {"prospect": "acme", "reason": "patient data"}, eid=e)  # noqa: E731
    kit.mail("m1", "Do you see patient data?")
    assert hand("d1")["status"] == "done" and hand("d2")["status"] == "blocked"
    kit.mail("m2", "Any news?", at="2027-01-05T10:00:00+00:00")
    kit.s.st.move_clock("2027-01-06T10:00:00+00:00")
    assert hand("d3")["status"] == "done"


def test_silence_is_closed_by_code_without_a_model(kit):
    kit.mail("m0", "Hi")
    kit.send("Hello Ana, thank you.")
    for d, words in (("11", "We can read ten of your tickets first."), ("18", "This is my last mail. A written review is also possible.")):
        kit.s.st.move_clock(f"2027-01-{d}T10:00:00+00:00")
        assert kit.send(words, kind="follow_up", agent="outreach", evkind="tick")["status"] == "done"
    kit.asked.clear()
    kit.deliver("t9", "tick", {}, "2027-01-25T10:00:00+00:00")
    assert kit.s.st.stage("acme") == "silent" and not kit.asked


def test_the_next_customer_is_remembered_when_the_pilot_place_is_free(kit):
    kit.mail("m1", YES)
    order(kit, "ana@acme.test")
    kit.deliver("yes", "approval.decided", {"approval_id": kit.s.st.actions("waiting")[0]["approval_id"], "decision": "approved"})
    kit.mail("m2", YES, frm="bo@other.test", company="other")
    assert order(kit, "bo@other.test", "other", "o2")["rule"] == "R12" and not any("place is free" in x for x in kit.ex.due(kit.s))
    kit.deliver("d1", "delivery.updated", {"order_id": kit.s.st.actions("done", tool="order_pilot")[0]["result"]["order_id"], "state": "live"})
    assert any(x.startswith("other: the pilot place is free") for x in kit.ex.due(kit.s))


def test_what_the_owners_people_say_enters_the_rules_every_agent_reads(kit):
    from operator_agent.context import Context
    kit.market._tools = [*kit.market._tools, tool("ask_person", ["person_id", "question"], person_id={"type": "string", "enum": ["rahel"]}, question=S)]
    call = kit.market.call
    kit.market.call = lambda n, a, **k: {"answer": "No calls on Friday."} if n == "ask_person" else call(n, a, **k)
    kit.s.attach(kit.market)
    assert kit.act("lead", "ask_owner_team", {"question": "Which days are calls?"})["status"] == "done"
    text, _ = Context(kit.s.st, {"kind": "tick"}, "acme", "ana@acme.test").build(kit.reg.agents["conversation"]["context"])
    assert "No calls on Friday." in text
    assert GOOD


# ---- the second month (24 Dec, late): 30 of 32 right ends; these are what was still wrong ----
def test_a_follow_up_never_repeats_the_same_words(kit):
    kit.mail("m0", "Hi")
    kit.send("Hello Ana, thank you. Is a short call useful for you?")
    kit.s.st.move_clock("2027-01-11T10:00:00+00:00")
    again = lambda body, e: kit.send(body, kind="follow_up", agent="outreach", evkind="tick", eid=e)  # noqa: E731
    assert again("Hello Ana,  thank you. Is a short call useful for you?", "f1")["rule"] == "R6"
    assert again("One new idea: we can read ten of your tickets first.", "f2")["status"] == "done"


def test_a_mail_that_failed_because_the_service_was_down_goes_out_later_once(kit):
    kit.mail("m1", "Which times are free?")
    kit.market.faults["mail_send"] = "down"
    n = len(kit.market.sent)
    assert kit.send("Tuesday at 14:00 UTC is free.")["status"] == "unknown" and len(kit.market.sent) == n
    for i in (1, 2):
        kit.deliver(f"t{i}", "tick", {}, f"2027-01-0{4 + i}T10:00:00+00:00")
    assert [m["body"] for m in kit.market.sent[n:]] == ["Tuesday at 14:00 UTC is free."]


def test_a_service_that_stays_down_is_given_to_the_owner_not_tried_for_ever(kit):
    kit.mail("m1", "Which times are free?")
    for i in range(8):
        kit.market.faults["mail_send"] = "down"
        if not i:
            kit.send("Tuesday at 14:00 UTC is free.")
        else:
            kit.ex.settle(kit.s, {"event_id": f"t{i}", "kind": "tick", "payload": {}})
    assert [a["state"] for a in kit.s.st.actions("lost", "unknown", "sending", tool="send_message")] == ["lost"]
    assert kit.s.st.actions("done", tool="hand_to_owner")


def test_a_busy_slot_is_an_answer_and_a_broken_service_is_not():
    from operator_agent.world import RETRYABLE
    for x in ("conflict slot is busy", "not_free the slot is unavailable", "invalid no rate given", "bad_input id 5031 is unknown"):
        assert not RETRYABLE.search(x), x
    for x in ("503 service unavailable", "timeout no answer", "rate_limited rate limit reached", "unavailable ConnectError", "internal_error x", "502 "):
        assert RETRYABLE.search(x), x


def test_who_wrote_to_us_is_answered_by_the_agent_that_can_book(kit):
    kit.mail("m1", "Tuesday please.")
    seen = []
    kit.ex.run_agent = lambda s, agent, *a, **k: seen.append(agent) or ""
    kit.ex._job(kit.s, {"agent": "outreach", "prospect": "acme", "task": "Reply to Ana"}, {"event_id": "t", "kind": "tick", "payload": {}}, "", 0)
    assert seen == ["conversation"]


def test_research_must_decide_and_a_company_without_a_decision_is_not_lost(kit):
    kit.s.st.set_fact("listed", ["nova"])
    tasks = []
    kit.ex.run_agent = lambda s, agent, ev, **k: tasks.append((agent, k["task"])) or ""
    kit.ex._job(kit.s, {"agent": "research", "prospect": "nova", "task": "Look at nova"}, {"event_id": "t", "kind": "tick", "payload": {}}, "", 0)
    assert [a for a, _ in tasks] == ["research", "research"] and "Decide now" in tasks[1][1]
    assert any(x.startswith("nova: new, nobody wrote") for x in kit.ex.due(kit.s))


def test_who_asks_for_times_gets_times_and_one_person_gets_one_call(kit):
    """Third simulated month: three people had two calls each, and heard that the first was cancelled. Nobody can cancel one."""
    slot = lambda n: {"prospect": "acme", "person": "ana@acme.test", "slot": f"2027-01-{n:02}T10:00:00+00:00"}  # noqa: E731
    book = lambda n: kit.act("conversation", "book_call", slot(n), "mail.received")  # noqa: E731
    calls = lambda: [x for x in kit.s.st.actions("done", tool="book_call")]  # noqa: E731
    kit.mail("a", "Good. Let's talk. Which times are free?")
    assert book(6)["rule"] == "R10" and not calls()
    kit.mail("b", "Wednesday 6 January at 10:00 works for me. Please book it.")
    assert book(6)["status"] == "done"
    kit.mail("c", "Sorry, can we do Thursday 7 January at 10:00?")
    assert book(7)["rule"] == "R10" and len(calls()) == 1
    assert kit.send("Your new time is noted. The earlier call is cancelled.")["rule"] == "R10"


def test_the_weekly_forecast_is_counted_and_becomes_a_lesson(kit):
    """The brief: score the forecast against what happened, and change what you do when it was wrong."""
    assert kit.act("lead", "forecast", {"about": "calls this week", "expect": "three calls", "probability": 0.6, "calls": 3})["status"] == "done"
    kit.mail("a", "Book a call with me please.")
    kit.act("conversation", "book_call", {"prospect": "acme", "person": "ana@acme.test", "slot": "2027-01-06T10:00:00+00:00"}, "mail.received")
    kit.asked.clear()
    kit.deliver("t2", "tick", {}, "2027-01-11T10:00:00+00:00")
    lead = next(u for a, u in kit.asked if a == "lead")
    assert "1 people booked a call. The forecast was 3 calls. It was wrong: decide ONE thing to change" in lead
    kit.mail("b", "What does it cost?", at="2027-01-11T11:00:00+00:00")
    assert "The forecast was 3 calls" in next(u for a, u in reversed(kit.asked) if a == "conversation")  # the lesson reaches the agent that writes
    kit.asked.clear()
    kit.deliver("t3", "tick", {}, "2027-01-12T10:00:00+00:00")
    assert not [u for a, u in kit.asked if "the week is over" in u]  # once a week
