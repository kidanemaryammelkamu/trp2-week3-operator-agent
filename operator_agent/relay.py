"""The phone line to Sim Hours: we call out, so no public address is needed.

Adapted from my Week 2 harness (harness/relay.py): one session kept open, 2 pollers, a slow item gets an
"ack" first, quick questions are answered at once, 3 failed polls before a reconnect, replies tried 4 times.
New here: stop has its own worker, so it is answered even when every other worker is busy.
"""
from __future__ import annotations

import asyncio
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .front_door import FrontDoor, ToolError
from .mcp_util import tool_json
from .store import REPO, STATE_DIR
from .trace import redact

POLLERS = 2
FAST = {"describe", "status"}
SLOW = {"deliver"}


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {redact(msg)}"
    print(line, flush=True)
    STATE_DIR.mkdir(exist_ok=True)
    with open(STATE_DIR / "relay.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def leaves(e: BaseException) -> list[BaseException]:
    inner = getattr(e, "exceptions", None)
    return [x for i in inner for x in leaves(i)] if inner else [e]


class Relay:
    def __init__(self, door: FrontDoor) -> None:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env")
        self.url, self.key = os.environ.get("SIMHOURS_RELAY_URL", "").strip(), os.environ.get("SIMHOURS_RELAY_KEY", "").strip()
        if not self.url or not self.key:
            raise SystemExit("SIMHOURS_RELAY_URL and SIMHOURS_RELAY_KEY must be filled in .env")
        self.door, self.session = door, None
        self.work, self.stops = ThreadPoolExecutor(24), ThreadPoolExecutor(2)
        self.tasks: set[asyncio.Task] = set()

    async def run(self) -> None:
        wait = 1.0
        while True:
            t0 = time.monotonic()
            try:
                await self._connected()
            except Exception as e:
                if time.monotonic() - t0 > 20:
                    wait = 1.0
                pause = wait + random.uniform(0, wait / 2)
                log(f"line lost: {'; '.join(f'{type(x).__name__}: {x}' for x in leaves(e))[:300]}; again in {pause:.1f} s")
                await asyncio.sleep(pause)
                wait = min(wait * 2, 16)

    async def _connected(self) -> None:
        import httpx2 as httpx
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {self.key}"}, timeout=httpx.Timeout(60, connect=15)) as http:
            async with streamable_http_client(self.url, http_client=http) as (r, w, *_):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    self.session = s
                    log("connected; waiting for Sim Hours")
                    await asyncio.gather(*(self._poll(i) for i in range(POLLERS)))

    async def _call(self, name: str, args: dict, timeout: float = 30) -> dict:
        return tool_json(await self.session.call_tool(name, args, read_timeout_seconds=timeout))

    async def _poll(self, n: int) -> None:
        fails = 0
        while True:
            try:
                got = await self._call("endpoint_inbox_next", {"wait_s": 20}, 35)
                fails = 0
            except Exception as e:
                fails += 1
                if fails >= 3:
                    raise
                log(f"poll {n}: {type(e).__name__}; asking again")
                await asyncio.sleep(1)
                continue
            if item := got.get("item"):
                t = asyncio.create_task(self._handle(item))
                self.tasks.add(t)
                t.add_done_callback(self.tasks.discard)

    async def _ack(self, mid: str) -> None:
        try:
            await self._call("endpoint_inbox_ack", {"message_id": mid}, 10)
        except Exception as e:
            log(f"ack failed: {type(e).__name__}; the work goes on")

    async def _handle(self, item: dict) -> None:
        t0, mid, kind, tool = time.monotonic(), item.get("message_id", ""), item.get("kind"), item.get("tool") or ""
        args, run = item.get("args") or {}, str(item.get("run_id") or "")
        reply: dict[str, Any] = {"message_id": mid}
        loop = asyncio.get_running_loop()
        try:
            if kind in ("call", "health"):
                if tool in FAST:
                    reply["output"] = self.door.call(tool, args, run)
                else:
                    job = loop.run_in_executor(self.stops if tool == "stop" else self.work, self.door.call, tool, args, run)  # first save and work ...
                    if tool in SLOW:
                        await self._ack(mid)  # ... then say "got it": a broken line here must not lose the event
                    reply["output"] = await job
            elif kind == "webhook":  # the owner's yes or no comes this way, not through deliver
                await self._ack(mid)
                reply["output"] = await loop.run_in_executor(self.work, self.door.webhook, str(item.get("webhook_id") or mid), str(item.get("type") or ""), item.get("body"), run)
            elif kind == "probe":
                reply["output"] = {"status": 200, "body": {"ok": True, "service": "operator-agent"}}
            else:
                reply["error"] = {"code": "unknown_kind", "message": f"kind={kind}"}
        except ToolError as e:
            reply["error"] = {"code": e.code, "message": e.message[:500]}
        except Exception as e:
            log(f"error in {kind}/{tool}: {type(e).__name__}: {e}")
            reply["error"] = {"code": "internal_error", "message": type(e).__name__}
        for _ in range(8):
            try:
                how = (await self._call("endpoint_reply", reply)).get("status")
                break
            except Exception as e:
                how = f"reply failed: {type(e).__name__}"
                await asyncio.sleep(3)
        log(f"{kind}/{tool} {args.get('event_id') or ''} {args.get('kind') or ''} -> {how} in {int((time.monotonic() - t0) * 1000)} ms")
