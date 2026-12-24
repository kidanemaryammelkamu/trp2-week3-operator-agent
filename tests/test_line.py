"""The real wires: our relay line and our world line against a small MCP server on this computer."""
import asyncio
import queue
import threading
import time

import pytest
from conftest import GOOD, Kit
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

PORT = 18765
inbox: queue.Queue = queue.Queue()
replies: dict = {}
sent: list = []
fail = {"left": 0}


def server() -> None:
    m = MCPServer("fake-sim-hours")

    @m.tool()
    def endpoint_inbox_next(wait_s: int = 20) -> dict:
        try:
            return {"item": inbox.get(timeout=0.2)}
        except queue.Empty:
            return {"item": None}

    @m.tool()
    def endpoint_inbox_ack(message_id: str) -> dict:
        return {"status": "acked"}

    @m.tool()
    def endpoint_reply(message_id: str, output: dict | None = None, error: dict | None = None) -> dict:
        replies.setdefault(message_id, output or {"error": error})
        return {"status": "accepted"}

    @m.tool()
    def mail_send(to: str, subject: str, body: str, idempotency_key: str) -> dict:
        if fail["left"]:
            fail["left"] -= 1
            return {"ok": False, "data": None, "error": {"code": "503", "message": "service unavailable"}}
        if idempotency_key not in [s[0] for s in sent]:
            sent.append((idempotency_key, to, body))
        return {"ok": True, "data": {"status": "ok", "replayed": False, "response": {"message_id": f"m{len(sent)}"}}, "error": None}

    @m.tool()
    def pipeline_update(prospect_id: str, stage: str, idempotency_key: str) -> dict:
        return {"ok": True, "data": {"saved": True}, "error": None}

    @m.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def pipeline_list() -> dict:
        return {"ok": True, "data": {"items": ["acme"]}, "error": None}

    threading.Thread(target=lambda: asyncio.run(m.run_streamable_http_async(port=PORT)), daemon=True).start()
    time.sleep(1.5)


def answer(mid: str, seconds: float = 15) -> dict:
    end = time.monotonic() + seconds
    while mid not in replies and time.monotonic() < end:
        time.sleep(0.05)
    return replies[mid]


@pytest.mark.filterwarnings("ignore")
def test_a_whole_run_over_the_wire(tmp_path, monkeypatch):
    server()
    url = f"http://127.0.0.1:{PORT}/mcp"
    monkeypatch.setenv("SIMHOURS_RELAY_URL", url)
    monkeypatch.setenv("SIMHOURS_RELAY_KEY", "test-key")
    import operator_agent.relay as relay
    from operator_agent.front_door import FrontDoor
    from operator_agent.world import McpWorld
    monkeypatch.setattr(relay, "STATE_DIR", tmp_path)
    k = Kit(tmp_path)
    k.door = FrontDoor(k.ex, open_world=lambda w: McpWorld(w["mcp_url"], w["operator_token"]))
    k.script["conversation"] = lambda m: [{"tool": "send_message", "args": {"to": m["person"], "message_kind": "reply", "subject": "Hi", "body": GOOD, "evidence": []}}] if m["turn"] == 1 else []
    k.script["lead"] = lambda m: [{"tool": "list_prospects", "args": {}}] if m["turn"] == 1 else []
    k.run = "w1"
    line = relay.Relay(k.door)
    threading.Thread(target=lambda: asyncio.run(line.run()), daemon=True).start()

    put = lambda mid, tool, args, kind="call": inbox.put({"message_id": mid, "kind": kind, "tool": tool, "run_id": "w1", "args": args})  # noqa: E731
    put("1", "describe", {}, "health")
    assert answer("1")["contract"] == "operator"
    put("2", "start_session", {"run_id": "w1", "client_name": "T", "brief": "b", "goal": {"text": "g", "measure": "m"}, "owner_brief_id": "kidan",
                               "world": {"mcp_url": url, "operator_token": "t"}, "virtual_now": "2027-01-04T09:00:00Z"})
    assert answer("2")["accepted"] is True
    put("3", "deliver", {"event_id": "e0", "kind": "tick", "virtual_now": "2027-01-04T09:00:00Z", "payload": {}})
    assert answer("3")["status"] == "handled"
    fail["left"] = 2  # the mail service is down twice, then it works
    put("4", "deliver", {"event_id": "e1", "kind": "mail.received", "virtual_now": "2027-01-04T10:00:00Z", "payload": {"message_id": "x1", "from": "ana@acme.test", "company_id": "acme", "body": "Tell me more"}})
    assert answer("4")["status"] == "handled" and len(sent) == 1 and sent[0][1] == "ana@acme.test"
    put("5", "status", {})
    assert answer("5")["state"] in ("idle", "working")
    put("6", "stop", {"stop_id": "s", "reason": "end", "virtual_now": "2027-01-04T11:00:00Z"})
    assert answer("6")["stopped"] is True
    assert "acme" in k.s.trace.path.read_text(encoding="utf-8")
