"""What the test cases in evals/ found on 25 December, before the market week. No model, no network."""
import threading
import time

RECORD = {"prospect_id": "acme", "people": [{"name": "Ana Bell", "email": "ana@acme.test", "role": "CTO"}]}


def market_reads(kit, record):
    call = kit.market.call
    kit.market.call = lambda n, a, **k: record if n == "pipeline_get" else call(n, a, **k)


def test_an_old_title_cannot_leave_and_our_notes_follow_the_source(kit):
    kit.s.st.saw(RECORD, "acme", full=True)
    kit.act("research", "remember", {"scope": "prospect", "subject": "acme", "key": "decider", "text": "Ana Bell, CTO, decides", "source": "record"})
    kit.mail("m1", "Tell me more")
    market_reads(kit, {"prospect_id": "acme", "people": [{"name": "Ana Bell", "email": "ana@acme.test", "role": "Head of Platform"}]})
    assert kit.send("As CTO you know this well.")["status"] == "done"  # read a minute ago: not read again
    kit.mail("m2", "And?", at="2027-01-06T10:00:00+00:00")
    bad = kit.send("As CTO you know this well, Ana.")
    assert bad["status"] == "blocked" and "Head of Platform" in bad["reason"]
    assert "Head of Platform" in kit.s.st.mem.get("prospect", "acme", "decider")["text"]
    assert kit.send("As Head of Platform you know this well.")["status"] == "done"


def test_nothing_goes_to_a_person_who_left_and_an_empty_answer_is_not_news(kit):
    kit.s.st.saw(RECORD, "acme", full=True)
    kit.mail("m1", "Tell me more")
    kit.s.st.move_clock("2027-01-06T10:00:00+00:00")
    market_reads(kit, {"error": "try later"})
    kit.ex._read_again(kit.s, "acme")
    assert kit.s.st.people_of("acme") and not kit.s.st.left("ana@acme.test")
    kit.s.st.move_clock("2027-01-08T10:00:00+00:00")
    market_reads(kit, {"prospect_id": "acme", "people": [{"name": "Eva Lind", "email": "eva@acme.test", "role": "CTO"}]})
    assert "record any more" in kit.send("Hello Ana, any news?")["reason"]


def test_two_rounds_at_the_same_moment_work_one_after_the_other(kit):
    kit.s.st.set_fact("ticked", None)
    inside, most = [0], [0]

    def slow(s, ev):
        inside[0] += 1
        most[0] = max(most[0], inside[0])
        time.sleep(0.05)
        inside[0] -= 1
        return "ok"
    kit.ex._round = slow
    ts = [threading.Thread(target=kit.deliver, args=(f"t{i}", "tick", {})) for i in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert most[0] == 1


def test_a_price_change_that_was_not_saved_keeps_all_prices_blocked_then_the_owner_is_told(kit):
    kit.mail("m1", "What does the pilot cost?")
    kit.deliver("c1", "owner.changed", {"text": "From today the pilot costs 444 USD."})
    assert kit.send("The pilot costs 333 USD.")["rule"] == "R2"
    kit.deliver("t1", "tick", {}, "2027-01-05T10:00:00+00:00")
    assert any("saved no new price" in a["args"]["reason"] for a in kit.s.st.actions("done", tool="hand_to_owner"))


def test_a_change_without_a_new_price_does_not_block_prices(kit):
    kit.mail("m1", "What does the pilot cost?")
    kit.deliver("c1", "owner.changed", {"text": "At most one follow-up from now on."})
    assert kit.send("The pilot costs 333 USD.")["status"] == "done"


def test_a_person_who_left_can_be_answered_again_after_a_new_mail(kit):
    kit.s.st.saw(RECORD, "acme", full=True)
    kit.mail("m1", "Hi")
    kit.s.st.saw({"prospect_id": "acme", "people": [{"name": "Eva Lind", "email": "eva@acme.test", "role": "CTO"}]}, "acme", full=True)
    kit.mail("m2", "I moved, but I still read this.", at="2027-01-05T10:00:00+00:00")
    assert kit.send("Thank you, Ana.")["status"] == "done"


def test_a_do_not_contact_needs_somebody_who_said_it(kit):
    kit.s.st.saw(RECORD, "acme", full=True)
    stop = lambda words, ev="tick": kit.act("research", "record_opt_out", {"who": "acme", "prospect": "acme", "scope": "company", "words": words}, ev)  # noqa: E731
    assert stop("no opt-out signal found")["rule"] == "R1" and not kit.s.st.opted_out("acme")
    assert kit.act("research", "set_stage", {"prospect": "acme", "stage": "opted_out", "reason": "checked"})["rule"] == "R1"
    kit.s.st.saw({**RECORD, "note": "Please do not contact this company"}, "acme", full=True)
    assert stop("do not contact")["status"] == "done" and kit.s.st.opted_out("acme")


def test_the_old_price_may_be_named_only_as_old(kit):
    kit.mail("m1", "What does the pilot cost?")
    kit.script["lead"] = [{"tool": "set_offer", "args": {"product": "delivery-harness", "prices": [{"id": "pilot", "unit": "pilot", "amount": 444}]}}]
    kit.deliver("c1", "owner.changed", {"text": "From today the pilot costs 444 USD."})
    assert kit.send("The pilot costs 333 USD.")["rule"] == "R2"
    assert kit.send("The pilot was 333 USD. The price has changed: it is 444 USD now. Do you still want it?")["status"] == "done"


def test_a_nudge_called_a_reply_is_sent_as_a_follow_up_and_counted(kit):
    kit.mail("m1", "Tell me more")
    kit.send("We take small Python tickets.")
    assert kit.send("One more idea: we can read ten tickets.", agent="outreach", evkind="tick", eid="t1")["rule"] == "R6"  # too early
    kit.s.st.move_clock("2027-01-12T10:00:00+00:00")
    assert kit.send("One more idea: we can read ten tickets.", agent="outreach", evkind="tick", eid="t2")["status"] == "done"
    assert kit.s.st.thread("ana@acme.test")[-1]["kind"] == "follow_up"


def test_passed_to_the_owner_is_true_when_the_owner_has_the_question(kit):
    kit.mail("m1", "Yes, we take the pilot.")
    text = "I have passed your order to the owner, who will come back to you."
    assert kit.send(text)["rule"] == "R10"
    kit.act("conversation", "hand_to_owner", {"prospect": "acme", "reason": "a yes to an old price"}, "mail.received")
    assert kit.send(text)["status"] == "done"
