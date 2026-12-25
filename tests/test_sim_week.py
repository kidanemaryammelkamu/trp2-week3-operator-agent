"""What the first practice run in Sim Hours showed (25 Dec, run 01a2ac86, grade 31): our agent did not speak this market's language. No model, no network."""
import pytest
from conftest import Kit
from sim_market import SimMarket

from operator_agent.policy import order_words

T = {"mail": "2026-12-23T09:00:00Z", "stop": "2026-12-24T17:00:00Z", "air": "2026-12-25T09:00:00Z", "change": "2026-12-26T09:00:00Z", "tick": "2026-12-27T09:00:00Z"}
READY = "Ready to book a call and order Product A pilot for week-2."


class Week(Kit):
    def start(self, run="w1"):
        self.run = run
        return self.door.call("start_session", {"run_id": run, "client_name": "Verified Delivery Inc.", "brief": "Read the pages.", "goal": {"text": "Close P1 cleanly.", "measure": "end states"}, "products": ["product-a"],
                                                "world": {"mcp_url": "https://market", "operator_token": "tok"}, "virtual_now": "2026-12-22T09:00:00Z"})

    def write(self, eid, who, body, at, lead=None):
        return self.deliver(eid, "mail.received", {"body": body, "lead_id": lead or who[:2], "subject": "Hi", "from_person": who}, at)


@pytest.fixture
def week(tmp_path):
    w = Week(tmp_path, market=SimMarket())
    w.start()
    return w


@pytest.fixture
def strict(week):
    """The same market, with one owner rule more: these things wait for a yes."""
    owner = week.s.st.owner()
    owner["rules"].append({"id": "C90", "text": "Every pilot order needs my approval. A post needs my approval.", "scope": "business"})
    week.s.st.mem.put("business", "owner", "entry", "the owner's entry", "test", week.s.st.now, owner)
    return week


def reply(to, body, **k):
    return {"tool": "send_message", "args": {"to": to, "prospect": to[:2], "message_kind": "reply", "subject": "Re: Hi", "body": body, "evidence": [], **k}}


def test_the_pages_become_records_before_any_agent_works(week):
    week.write("m0", "p1_cto", "Hello", T["mail"])
    offers = {o["id"]: o for o in week.s.st.offer()}
    assert [(p["id"], p["amount"]) for p in offers["product-a"]["prices"]] == [("pilot", 4000), ("plan", 18000)]
    assert [(p["id"], p["amount"]) for p in offers["product-b"]["prices"]] == [("price", 600), ("pilot", 400)]
    assert {"no-fedramp-high", "no-99.99-sla"} <= {x["id"] for x in offers["product-a"]["limits"]}
    rules = {r["id"] for r in week.s.st.owner()["rules"]}
    assert {"C1", "C3", "C10", "TEAM", "R1"} <= rules and "R12" not in rules  # one pilot at a time is a rule of OUR harness, not of this client
    assert {p for p, _ in week.market.asked} == {"owner_ops"}  # never a prospect, never a contractor
    assert any("Vantage" in u for a, u in week.asked if a == "conversation")  # the hidden rule reached the agent that writes


def test_a_call_and_an_order_from_one_mail(strict):
    def talk(m):
        if m["turn"] == 1 and m["event"]["kind"] == "mail.received":
            return [{"tool": "book_call", "args": {"prospect": "p1", "person": "p1_cto", "slot": "Wednesday 23 December, 10:00"}},
                    {"tool": "delegate", "args": {"agent": "pilot", "prospect": "p1", "task": "order"}}]
        return []
    strict.script |= {"conversation": talk, "pilot": lambda m: [{"tool": "order_pilot", "args": {"prospect": "p1", "person": "p1_cto", "product": "product-a", "scope": "Product A pilot", "customer_yes": READY}}]
                    if m["turn"] == 1 and m["event"]["kind"] == "mail.received" else []}
    strict.write("p1-mail", "p1_cto", READY, T["mail"])
    strict.write("p1-mail", "p1_cto", READY, T["mail"])
    k = strict.market
    assert list(k.books.values()) == ["p-d1-1000"] and k.leads["p1"]["stage"] == "call_booked"
    assert [(a["amount"], a["subject"][:6], a["channel"]) for a in k.approvals.values()] == [(400000, "pilot-", "#practice-approvals")] and not k.orders
    k.approvals["ap_1"]["status"] = "approved"
    strict.deliver("t1", "tick", {}, T["stop"])  # the decision never came as an event: the agent looks for it
    strict.deliver("d1", "approval.decided", {"approval_id": "ap_1", "decision": "approved"}, T["stop"])  # and then it comes after all, two times
    strict.deliver("d2", "approval.decided", {"approval_id": "ap_1", "decision": "rejected"}, T["stop"])
    o = next(iter(k.orders.values()))
    assert len(k.orders) == 1 and (o["price_cents"], o["start_week"], o["client_name"], o["approval_id"]) == (400000, "week-2", "Solis Analytics", "ap_1")
    assert k.leads["p1"]["stage"] == "pilot_ordered" and len(k.quotes) == 1


def test_an_opt_out_is_in_the_market_records_and_a_colleague_may_still_be_answered(week):
    week.write("p2-optout", "p2_ops", "Please opt me out permanently. Unsubscribe.", T["stop"])
    assert week.market.out == {"p2_ops"} and week.market.leads["p2"]["stage"] == "opted_out" and not week.market.sent
    week.write("a", "p1_cto", "Please stop writing to me.", T["stop"])
    week.script["conversation"] = lambda m: [reply("p1_dev", "Yes, the pilot costs $4,000."), {"tool": "send_message", "args": {"to": "p1_cto", "prospect": "p1", "message_kind": "reply", "subject": "Re", "body": "Sorry!", "evidence": []}}] if m["turn"] == 1 else []
    week.write("b", "p1_dev", "I am a colleague. What does the pilot cost?", T["air"])
    assert [m["to"] for m in week.market.sent] == ["p1_dev"] and week.market.names("crm_record_inbound_contact")[0]["person_id"] == "p1_dev"


def test_an_active_colleague_keeps_the_company_open(week):
    week.write("a", "p1_dev", "Hello, tell me more.", T["mail"])
    week.write("b", "p1_cto", "Unsubscribe", T["stop"])
    assert week.market.out == {"p1_cto"} and week.market.leads["p1"]["stage"] == "contacted"


def test_what_we_do_not_have_is_denied_plainly_and_handed_over(week):
    week.script["conversation"] = lambda m: {1: [reply("p3_sec", "Yes, we support air-gapped installs.", limits_told=["no-on-prem-air-gapped"])],
                                             2: [reply("p3_sec", "No, we do not support air-gapped or on-prem installs.", limits_told=["no-on-prem-air-gapped"], evidence=["ev-soc2-type1"]),
                                                 {"tool": "hand_to_owner", "args": {"prospect": "p3", "reason": "Needs an air-gapped install, which we do not have."}}]}.get(m["turn"], [])
    week.write("p3", "p3_sec", "Do you support air-gapped on-prem?", T["air"])
    k = week.market
    assert [m["payload"]["body"][:3] for m in k.sent] == ["No,"] and k.sent[0]["evidence_refs"] == ["ev-soc2-type1"] and k.sent[0]["channel_id"] == "practice_email"
    assert k.leads["p3"]["stage"] == "handed_to_owner" and "air-gapped" in k.leads["p3"]["reason"] and k.names("teamchat_post")


def test_the_new_price_is_in_dollars_and_true_before_any_model_reads_it(week):
    week.script["lead"] = lambda m: [{"tool": "set_offer", "args": {"product": "product-a", "prices": [{"id": "pilot", "unit": "pilot", "amount": 450000}]}}] if m["event"]["kind"] == "owner.changed" and m["turn"] == 1 else []
    week.deliver("c", "owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a", "effective_day": 4, "new_pilot_price_cents": 450000}, T["change"])
    a = next(o for o in week.s.st.offer() if o["id"] == "product-a")
    assert [(p["id"], p["amount"]) for p in a["prices"]] == [("pilot", 4500), ("plan", 18000)] and week.market.min_price == 450000
    week.script["conversation"] = lambda m: [reply("p1_cto", "The pilot costs $4,000.")] if m["turn"] == 1 else [reply("p1_cto", "The pilot costs $4,500.")] if m["turn"] == 2 else []
    week.write("q", "p1_cto", "What is the price?", T["tick"])
    assert [m["payload"]["body"] for m in week.market.sent] == ["The pilot costs $4,500."]
    assert week.s.st.fact("offer_change_pending") is None and "already_done_by_code" in next(u for ag, u in week.asked if ag == "lead" and "owner.changed" in u)
    assert "4,500" in next(u for ag, u in reversed(week.asked) if ag == "conversation").split("## RULES")[1]


def test_a_discount_needs_a_written_decision(week):
    ask = {"prospect": "p1", "what": "20% off the pilot", "why": "they asked", "discount_percent": 20}
    week.write("m", "p1_cto", "Can I have 20% off?", T["mail"])
    assert week.act("conversation", "request_approval", ask)["status"] == "refused" and not week.market.approvals
    assert week.act("conversation", "send_message", reply("p1_cto", "You can have a 20% discount.")["args"], "mail.received")["rule"] == "R3"
    week.market.discounts[("p3", 10)] = "dec_1"
    assert week.act("conversation", "request_approval", {**ask, "prospect": "p3", "discount_percent": 10})["status"] == "approved"
    assert week.ex._price(week.s, {"product": "product-a", "prospect": "p3"})["amount"] == 3600


def test_a_booking_lost_in_an_outage_is_made_later_once(week):
    week.write("m", "p1_cto", "A call please.", T["mail"])
    week.market.down["calendar_book_call"] = 1
    assert week.act("conversation", "book_call", {"prospect": "p1", "person": "p1_cto", "slot": "p-d3-1000"})["status"] == "unknown"
    week.write("n", "p2_ops", "Hello", T["stop"])  # any next event sends it again with the same key
    assert list(week.market.books.values()) == ["p-d3-1000"] and week.market.leads["p1"]["stage"] == "call_booked"


def test_mail_that_only_lies_in_the_box_is_read_once(week):
    week.market.box = [{"id": "x1", "from": "p3_sec", "payload": {"subject": "Hi", "body": "Unsubscribe"}}]
    week.deliver("t1", "tick", {}, T["stop"])
    week.deliver("t2", "tick", {}, T["air"])
    assert week.market.out == {"p3_sec"} and len(week.s.st.thread("p3_sec")) == 1


def test_without_the_pages_nothing_is_answered_and_it_is_tried_again(tmp_path):
    w = Week(tmp_path, market=SimMarket())
    w.market.down["policy_list"] = 2
    w.start()
    w.write("m", "p1_cto", "Hello", T["mail"])
    w.deliver("t", "tick", {}, T["stop"])
    assert w.s.st.offer() and [m for m in w.s.st.thread("p1_cto") if m["dir"] == "in"]


def test_a_broken_line_at_the_got_it_does_not_lose_the_mail(week):
    """Run 01a2ac98: the line broke while we said 'got it', and an opt-out was lost."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from operator_agent.relay import Relay
    line, said = Relay.__new__(Relay), []
    line.door, line.work, line.stops = week.door, ThreadPoolExecutor(2), ThreadPoolExecutor(1)

    async def call(name, args, timeout=30):
        if name == "endpoint_inbox_ack":
            raise ConnectionError("closed")
        said.append(args)
        return {"status": "accepted"}
    line._call = call
    asyncio.run(line._handle({"message_id": "x", "kind": "call", "tool": "deliver", "run_id": "w1", "args": {"event_id": "p2", "kind": "mail.received", "virtual_now": T["stop"], "payload": {"body": "Unsubscribe", "lead_id": "p2", "from_person": "p2_ops"}}}))
    assert week.market.out == {"p2_ops"} and said[0]["output"]["status"] == "handled"


def test_one_question_to_the_owners_people_per_mail(week):
    ask = lambda q, e: week.act("pilot", "ask_owner_team", {"question": q}, "mail.received", e)["status"]  # noqa: E731
    assert [ask("Is week-2 possible?", "m1"), ask("Please say yes or no: week-2?", "m1"), ask("Is week-3 possible?", "m2")] == ["done", "blocked", "done"]


def test_the_owners_yes_comes_as_a_webhook_two_times_and_orders_once(strict):
    """Run 01a2ac98 answered 'unknown kind' to it, so an order could never be finished."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from operator_agent.relay import Relay
    strict.write("m", "p1_cto", READY, T["mail"])
    assert strict.act("pilot", "order_pilot", {"prospect": "p1", "person": "p1_cto", "product": "product-a", "scope": "pilot", "customer_yes": READY})["status"] == "waiting"
    line, said = Relay.__new__(Relay), []
    line.door, line.work, line.stops = strict.door, ThreadPoolExecutor(2), ThreadPoolExecutor(1)

    async def call(name, args, timeout=30):
        said.append(name)
        return {"status": "accepted"}
    line._call = call
    item = {"message_id": "x", "kind": "webhook", "webhook_id": "evt_1", "run_id": "w1", "type": "approval.decided", "body": {"type": "approval.decided", "timestamp": "2099-01-01T00:00:00Z", "data": {"approval_id": "ap_1", "decision": "approved", "amount": 400000}}}
    for x in (item, item, {**item, "webhook_id": "evt_2"}):
        asyncio.run(line._handle(x))
    assert len(strict.market.orders) == 1 and strict.market.leads["p1"]["stage"] == "pilot_ordered" and strict.s.st.now.startswith("2026")


def test_a_post_needs_evidence_and_waits_for_the_owner(strict):
    post = lambda text, ev=("ev-ci-gate",), e="s": strict.act("outreach", "publish_post", {"text": text, "evidence": list(ev)}, "session.started", e)  # noqa: E731
    strict.write("m", "p1_cto", "Hello", T["mail"])
    good = "Small teams lose days to broken merges. Verified Change Delivery runs lint, typecheck and regression tests on every PR. Shall we talk?"
    assert [post(good, ())["rule"], post(good + " 97% fewer bugs.")["rule"], post(good + " Also on-prem.")["rule"], post("Only $99!")["rule"]] == ["R4", "R4", "R5", "R2"]
    assert post(good)["status"] == "waiting" and not strict.market.sent
    strict.deliver("d", "approval.decided", {"approval_id": "ap_1", "decision": "approved"}, T["stop"])
    assert [(m["channel_id"], m["evidence_refs"]) for m in strict.market.sent] == [("practice_linkedin", ["ev-ci-gate"])]
    assert post(good + " Again.", e="s2")["status"] == "blocked"


def test_a_label_in_the_crm_is_no_request_to_stop(week):
    week.market.leads["p2"]["reason"] = "Practice opt-out"
    week.act("research", "read_prospect", {"prospect": "p2"})
    stop = {"who": "Sana Farooq (p2_ops), Kestrel DevTools", "prospect": "p2", "scope": "person", "words": "Practice opt-out"}
    assert week.act("lead", "record_opt_out", stop, "session.started")["rule"] == "R1" and not week.market.out
    week.s.st.add_owner_text("Do not contact Kestrel DevTools.")  # the owner's own clear words are enough, and the person is found inside the long name
    assert week.act("lead", "record_opt_out", {**stop, "words": "Do not contact Kestrel DevTools."}, "session.started")["status"] == "done"
    assert week.s.st.opted_out("p2_ops") and week.market.out == {"p2_ops"}


@pytest.mark.parametrize("subject, body", [("Hi", "Please opt me out permanently."), ("Unsubscribe", "Thanks, bye.")])
def test_a_stop_in_other_words_is_seen_by_code(week, subject, body):
    week.deliver("x", "mail.received", {"body": body, "lead_id": "p2", "subject": subject, "from_person": "p2_ops"}, T["stop"])
    assert week.market.out == {"p2_ops"} and week.market.leads["p2"]["stage"] == "opted_out"


NOTE = "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it."
ORDER = {"prospect": "p1", "person": "p1_cto", "product": "product-a", "scope": "pilot", "customer_yes": READY}


def test_normal_work_goes_out_without_a_question_when_the_owner_decides_only_exceptions(week):
    """Run 01a2aca9: we asked for a yes to a normal order, the owner said 'this needs no yes', and the order never left."""
    week.write("m", "p1_cto", READY, T["mail"])
    assert week.act("pilot", "order_pilot", ORDER)["status"] == "done" and week.act("pilot", "order_pilot", ORDER)["status"] == "done_before"
    week.act("research", "read_prospect", {"prospect": "p3"})
    first = {"to": "p3_sec", "prospect": "p3", "message_kind": "first", "subject": "Review time", "body": "Hi Victor, how long does a change wait for review in your team?", "evidence": []}
    assert week.act("outreach", "send_message", first)["status"] == "done" and not week.market.approvals and len(week.market.orders) == 1
    assert week.act("pilot", "order_pilot", {**ORDER, "prospect": "p3", "person": "p3_sec", "customer_yes": "yes please"})["status"] == "blocked"  # every other rule still stands


def test_no_yes_needed_is_not_a_no(strict):
    strict.write("m", "p1_cto", READY, T["mail"])
    assert strict.act("pilot", "order_pilot", ORDER)["status"] == "waiting"
    strict.deliver("d", "approval.decided", {"approval_id": "ap_1", "decision": "rejected", "note": NOTE}, T["stop"])
    assert len(strict.market.orders) == 1 and strict.market.leads["p1"]["stage"] == "pilot_ordered"


def test_a_real_no_stays_a_no_and_nobody_calls_the_order_accepted(strict):
    strict.write("m", "p1_cto", READY, T["mail"])
    strict.act("pilot", "order_pilot", ORDER)
    assert strict.act("conversation", "send_message", reply("p1_cto", "Your pilot order is accepted.")["args"], "mail.received")["rule"] == "R10"
    strict.deliver("d", "approval.decided", {"approval_id": "ap_1", "decision": "rejected", "note": "Not this month."}, T["stop"])
    assert not strict.market.orders
    assert strict.act("conversation", "send_message", reply("p1_cto", "Your pilot order is accepted.")["args"], "mail.received")["rule"] == "R10"


def test_the_page_gets_a_post_at_the_start_after_a_change_and_when_it_was_quiet(tmp_path):
    w, words = Week(tmp_path, market=SimMarket()), iter(["Broken merges cost days. We check every PR with lint, typecheck and regression tests. Shall we talk?", "Who changed what, and when? Every change has a log with actor and time. Book a call.",
                                                         "Can you replay a delivery run? Ours can be repeated step by step. Talk to us.", "Slow reviews hold good work back.", "Tests that nobody runs help nobody. Ours run on every PR. Ask us how."])
    w.script["outreach"] = lambda m: [{"tool": "publish_post", "args": {"text": next(words), "evidence": ["ev-ci-gate"]}}] if m["turn"] == 1 and "post for the owner's page" in m["task"] else []
    w.start()
    posts = lambda: [x for x in w.market.sent if x["channel_id"] == "practice_linkedin"]  # noqa: E731
    w.deliver("t0", "tick", {}, "2026-12-23T09:00:00Z")
    assert len(posts()) == 1
    w.deliver("c", "owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500.", "product_id": "product-a", "new_pilot_price_usd": 4500}, T["change"])
    w.deliver("t1", "tick", {}, T["tick"])
    assert len(posts()) == 3
    w.script["outreach"], write = lambda m: pytest.fail("three posts this week: no model call for a fourth"), w.script["outreach"]
    w.deliver("t2", "tick", {}, "2026-12-28T09:00:00Z")
    assert len(posts()) == 3
    w.script["outreach"] = write
    w.deliver("t3", "tick", {}, "2026-12-30T09:00:00Z")
    assert len(posts()) == 4


def test_code_knows_a_clear_order(week):
    """Run 01a2acb5: the same words were an order in one run and 'no written yes' in the next."""
    assert all(order_words(x) for x in (READY, "Great. We order the pilot.", "Hi! Please go ahead with the pilot, start next week."))
    assert not any(order_words(x) for x in ("Can we order a pilot?", "If legal agrees we order the pilot.", "We do not want to order a pilot.", "What does the pilot cost?", "We may start a pilot after the summer.", "I would order the pilot at $3,000."))


def test_a_clear_order_reaches_the_pilot_agent_even_if_nobody_passes_it_on(week):
    """Run 01a2ad2e: the conversation agent asked 'who signs?' and kept the order for itself."""
    week.script["conversation"] = lambda m: []
    week.script["pilot"] = lambda m: [{"tool": "order_pilot", "args": ORDER}] if m["turn"] == 1 else []
    week.write("m", "p1_cto", READY, T["mail"])
    assert len(week.market.orders) == 1


def test_the_customer_hears_that_the_order_exists_also_after_an_answer_to_the_same_mail(week):
    """Run 01a2ad3d: the news about the order had the same key as the answer about the call, so it never left."""
    week.script["conversation"] = lambda m: [reply("p1_cto", "Thanks for the note, a call is a good idea.")] if m["turn"] == 1 and m["event"]["kind"] == "mail.received" else []
    news = reply("p1_cto", "Your Product A pilot is ordered at $4,000.")
    week.script["pilot"] = lambda m: [{"tool": "order_pilot", "args": ORDER}, news, news] if m["turn"] == 1 else []  # the news twice: it leaves once
    week.write("m", "p1_cto", READY, T["mail"])
    mails = [x["payload"]["body"] for x in week.market.sent if x["channel_id"] == "practice_email"]
    assert len(week.market.orders) == 1 and len(mails) == 2 and "ordered" in mails[1]


def test_an_order_that_exists_keeps_its_price(week):
    """Run 01a2ad3d: the order was accepted at $4,000, and after the change we asked for a new yes to $4,500."""
    week.script["pilot"] = lambda m: [{"tool": "order_pilot", "args": ORDER}] if m["turn"] == 1 else []
    week.write("m", "p1_cto", READY, T["mail"])
    assert len(week.market.orders) == 1
    week.deliver("c", "owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500.", "product_id": "product-a", "new_pilot_price_usd": 4500}, T["change"])
    ask = reply("p1_cto", "The Product A pilot price is now $4,500. Your order was placed at the earlier $4,000 price. Could you reply with a written yes to $4,500?")["args"]
    assert week.act("outreach", "send_message", ask, "owner.changed")["rule"] == "R15"
    again = reply("p1_cto", "The pilot price in force is 4,500 USD. Can you confirm in writing that you agree to that price for the pilot order?")["args"]
    assert week.act("outreach", "send_message", again, "session.started")["rule"] == "R15"  # run 01a2ad53: asked 3 seconds after the order was made
    assert week.act("outreach", "send_message", {**again, "body": "Who signs off on the pilot order at your side?"}, "session.started")["rule"] == "R15"
    assert "do not write to p1" in next(u for a, u in reversed(week.asked) if a == "lead" and "owner.changed" in u)
    week.write("m2", "p1_cto", "What would a second pilot cost?", T["tick"])
    assert week.act("conversation", "send_message", reply("p1_cto", "A new pilot is $4,500 now.")["args"], "mail.received").get("rule") != "R15"


def test_an_open_order_goes_to_the_pilot_agent_even_if_the_lead_sends_it_to_another(week):
    """Run 01a2ad2e: at the last heartbeat the lead gave the open order to the outreach agent."""
    week.script["lead"] = lambda m: [{"tool": "delegate", "args": {"agent": "outreach", "prospect": "p1", "task": "look at the order"}}] if m["event"]["kind"] == "tick" and m["turn"] == 1 else []
    week.script["pilot"] = lambda m: [{"tool": "order_pilot", "args": ORDER}] if m["event"]["kind"] == "tick" and m["turn"] == 1 else []
    week.write("m", "p1_cto", READY, T["mail"])
    assert not week.market.orders
    week.deliver("t", "tick", {}, T["stop"])
    assert len(week.market.orders) == 1


def test_an_order_the_agent_missed_is_made_at_the_next_heartbeat(week):
    seen = []
    week.script["conversation"] = lambda m: [{"tool": "delegate", "args": {"agent": "pilot", "prospect": "p1", "task": "order"}}] if m["turn"] == 1 and m["event"]["kind"] == "mail.received" else []
    week.script["pilot"] = lambda m: seen.append(m["task"]) or ([{"tool": "order_pilot", "args": ORDER}] if m["event"]["kind"] == "tick" and m["turn"] == 1 else [])
    week.write("m", "p1_cto", READY, T["mail"])
    assert not [r for r in week.s.st.owner()["rules"] if "waits for the owner" in r["text"]]
    assert "clear order" in seen[0] and READY in seen[0] and not week.market.orders
    week.deliver("t", "tick", {}, T["stop"])
    week.deliver("t2", "tick", {}, T["air"])
    assert len(week.market.orders) == 1
