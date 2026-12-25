import threading
import time

import pytest
from conftest import GOOD, Kit


def test_power_cut_after_the_mail_left_does_not_send_it_twice(kit):
    kit.mail("e1", "Tell me more")
    kit.market.faults["mail_send"] = "crash"
    with pytest.raises(KeyboardInterrupt):
        kit.send()
    assert len(kit.market.sent) == 1 and kit.s.st.actions("sending")
    kit.store.close()
    kit.open()  # a new process with the same file
    kit.door.resume()
    assert len(kit.market.sent) == 1 and not kit.s.st.actions("sending")
    assert [m["dir"] for m in kit.s.st.thread("ana@acme.test")] == ["in", "out"]
    assert kit.send("other words, same mail")["status"] == "done_before" and len(kit.market.sent) == 1


def test_power_cut_before_the_event_was_finished(tmp_path):
    k = Kit(tmp_path)
    k.start()
    k.store.run("INSERT INTO queue (run,event_id,kind,at,payload,state) VALUES ('r1','e5','tick','2027-01-05T09:00:00+00:00','{}','new')")
    k.store.close()
    k.open()
    assert k.door.resume() == 1
    time.sleep(0.5)
    assert k.store.get("out:r1", "e5")["status"] == "handled"


def test_lost_answer_is_settled_with_the_same_key(kit):
    kit.mail("e1", "Tell me more")
    kit.market.faults["mail_send"] = "lost"
    assert kit.send()["status"] == "unknown"
    kit.deliver("t2", "tick", {})
    assert len(kit.market.sent) == 1 and not kit.s.st.actions("unknown")


def test_lost_answer_without_keys_is_never_repeated_and_the_owner_is_told(tmp_path):
    from small_market import SmallMarket
    k = Kit(tmp_path, SmallMarket(with_keys=False))
    k.start()
    k.mail("e1", "Tell me more")
    k.market.faults["mail_send"] = "lost"
    k.send()
    k.deliver("t2", "tick", {})
    assert len(k.market.sent) == 1 and any("check if this happened" in str(a) for _, a in k.market.log)


def test_service_down_then_the_same_mail_can_go(kit):
    kit.mail("e1", "Tell me more")
    kit.market.faults["mail_send"] = "down"
    assert kit.send()["status"] == "unknown"  # nothing left; the system sends it again itself with the same key
    assert kit.send()["status"] == "done" and len(kit.market.sent) == 1


def test_nothing_is_written_after_stop(kit):
    kit.mail("e1", "Tell me more")
    n = len(kit.market.log)
    assert kit.door.call("stop", {"stop_id": "s1", "reason": "test", "virtual_now": "x"})["stopped"]
    assert kit.send()["rule"] == "R11"
    assert kit.mail("e2", "hello?")["status"] == "ignored" and len(kit.market.log) == n


def test_stop_in_the_middle_of_a_campaign(kit):
    """Eight mails are ready; stop comes while they go out. No write starts after stop has answered."""
    for i in range(8):
        kit.mail(f"h{i}", "Tell me more", frm=f"p{i}@c{i}.test", company=f"c{i}")
    real = kit.market.call
    times = []

    def slow(name, args, **k):
        times.append(time.monotonic())
        time.sleep(0.05)
        return real(name, args, **k)
    kit.market.call = slow
    ts = [threading.Thread(target=lambda i=i: (time.sleep(i * 0.04), kit.send(GOOD, to=f"p{i}@c{i}.test", company=f"c{i}"))) for i in range(8)]
    [t.start() for t in ts]
    t0 = time.monotonic()
    while not times and time.monotonic() - t0 < 20:  # stop comes while the first mail is on its way, also on a busy laptop
        time.sleep(0.005)
    kit.door.call("stop", {"stop_id": "s1", "reason": "test", "virtual_now": "x"})
    answered = time.monotonic()
    [t.join() for t in ts]
    assert times and all(t <= answered for t in times) and len(times) < 8


def test_model_down_keeps_the_mail_for_the_next_heartbeat(kit):
    from operator_agent.model import ModelDown
    good = kit.ex.model.fake

    def down(*a):
        raise ModelDown("busy")
    kit.ex.model.fake = down
    kit.mail("e1", "Tell me more")
    kit.ex.model.fake = good
    kit.script["conversation"] = lambda m: [{"tool": "send_message", "args": {"to": m["person"], "message_kind": "reply", "subject": "Hi", "body": GOOD, "evidence": []}}] if m["turn"] == 1 else []
    kit.deliver("t2", "tick", {})
    assert len(kit.market.sent) == 1


def test_an_agent_that_tries_again_after_a_lost_answer_does_not_send_twice(tmp_path):
    from small_market import SmallMarket
    k = Kit(tmp_path, SmallMarket(with_keys=False))
    k.start()
    k.mail("e1", "Tell me more")
    k.market.faults["mail_send"] = "lost"
    k.send()
    assert k.send("the same answer in other words")["status"] == "unknown" and len(k.market.sent) == 1
