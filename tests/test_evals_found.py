"""What the test cases in evals/ found on 25 December, before the market week. No model, no network."""
import threading
import time

RECORD = {"prospect_id": "acme", "people": [{"name": "Ana Bell", "email": "ana@acme.test", "role": "CTO"}]}


def market_reads(kit, record):
    call = kit.market.call
    kit.market.call = lambda n, a, **k: record if n == "pipeline_get" else call(n, a, **k)


def test_an_old_title_cannot_leave_and_our_notes_follow_the_source(kit):
    kit.s.st.saw(RECORD, "acme")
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
    kit.s.st.saw(RECORD, "acme")
    kit.mail("m1", "Tell me more")
    kit.s.st.move_clock("2027-01-06T10:00:00+00:00")
    market_reads(kit, {"error": "try later"})
    assert not kit.ex._old_fact(kit.s, {"to": "ana@acme.test", "prospect": "acme", "subject": "", "body": "Hi"}) and kit.s.st.people_of("acme")
    kit.s.st.move_clock("2027-01-08T10:00:00+00:00")
    market_reads(kit, {"prospect_id": "acme", "people": [{"name": "Eva Lind", "email": "eva@acme.test", "role": "CTO"}]})
    assert "not in the record" in kit.send("Hello Ana, any news?")["reason"]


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
