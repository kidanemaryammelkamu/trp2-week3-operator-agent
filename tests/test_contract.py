import threading
import time

from conftest import GOOD, Kit


def test_describe_and_status_words(kit):
    d = kit.door.call("describe", {})
    assert (d["contract"], d["contract_version"]) == ("operator", "1") and d["name"] and d["version"]
    assert kit.door.call("status", {})["state"] in ("working", "idle")


def test_start_twice_gives_the_first_answer(kit):
    n = len(kit.asked)
    assert kit.start()["accepted"] is True
    assert len(kit.asked) == n


def test_same_event_twice_acts_once(kit):
    kit.script["conversation"] = lambda m: [{"tool": "send_message", "args": {"to": m["person"], "message_kind": "reply", "subject": "Hi", "body": GOOD, "evidence": []}}] if m["turn"] == 1 else []
    a = kit.mail("e1", "Tell me more please")
    b = kit.mail("e1", "Tell me more please")
    assert a == b and a["status"] == "handled" and len(kit.market.sent) == 1


def test_same_event_twice_at_the_same_moment(kit):
    def slow(m):
        time.sleep(0.3)
        return [{"tool": "send_message", "args": {"to": m["person"], "message_kind": "reply", "subject": "Hi", "body": GOOD, "evidence": []}}] if m["turn"] == 1 else []
    kit.script["conversation"] = slow
    out = []
    ts = [threading.Thread(target=lambda: out.append(kit.mail("e1", "Tell me more"))) for _ in range(3)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert out[0] == out[1] == out[2] and len(kit.market.sent) == 1


def test_same_mail_under_a_new_event_id_is_not_answered_twice(kit):
    kit.script["conversation"] = lambda m: [{"tool": "send_message", "args": {"to": m["person"], "message_kind": "reply", "subject": "Hi", "body": GOOD, "evidence": []}}] if m["turn"] == 1 else []
    kit.mail("e1", "Tell me more", mid="m-77")
    kit.mail("e2", "Tell me more", mid="m-77")
    assert len(kit.market.sent) == 1


def test_check_contract_with_a_fake_world_spends_nothing(tmp_path):
    from operator_agent.front_door import FrontDoor
    k = Kit(tmp_path)
    k.door = FrontDoor(k.ex)  # the real rule for what is a market
    assert k.door.call("start_session", {"run_id": "c1", "client_name": "x", "brief": "x", "goal": {"text": "", "measure": ""}, "world": {"mcp_url": "http://127.0.0.1/none", "operator_token": "t"}})["accepted"]
    a = k.door.call("deliver", {"event_id": "a", "kind": "tick", "virtual_now": "2027-01-01T00:00:00Z", "payload": {}})
    assert a["status"] == "handled" and not k.asked
    st = k.door.call("stop", {"stop_id": "s", "reason": "check", "virtual_now": "2027-01-01T00:00:00Z"})
    assert st["stopped"] is True and st["open_actions"] >= 0
    assert k.door.call("stop", {"stop_id": "s", "reason": "check"}) == st
    assert k.door.call("status", {})["state"] == "stopped"


def test_a_slow_event_answers_accepted_and_still_finishes(tmp_path):
    k = Kit(tmp_path, within=0.2)
    k.start()
    k.script["conversation"] = lambda m: time.sleep(0.6) or []
    a = k.mail("e1", "hello there")
    assert a["status"] == "accepted" and k.mail("e1", "hello there") == a
    time.sleep(0.9)
    assert k.store.get("out:r1", "e1")["status"] == "handled"


def test_the_token_is_in_no_trace(kit):
    assert "tok" not in [w.strip('"') for w in kit.s.trace.path.read_text(encoding="utf-8").replace(",", " ").replace(":", " ").split()]
