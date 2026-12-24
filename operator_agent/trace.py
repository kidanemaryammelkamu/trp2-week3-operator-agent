"""Every step is written down: what started it, which agent, what it saw, model and cost, action, reason.
One line of JSON per step in traces/<run>/steps.jsonl. Keys and tokens are hidden before writing."""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
from pathlib import Path
from typing import Any

from .store import REPO

SECRET_KEY = re.compile(r"token|secret|api_?key|authorization|password|relay_key", re.I)
SECRET_TEXT = re.compile(r"(?:sk-[\w-]{8,}|AIza[\w-]{10,}|swrelay\.v1\.[\w.-]+|whsec_\w+|Bearer\s+\S+|eyJ[\w-]{10,}\.[\w.-]+)")
_lock = threading.Lock()


def redact(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: ("[hidden]" if SECRET_KEY.search(str(k)) and isinstance(v, str) else redact(v)) for k, v in x.items()}
    if isinstance(x, list):
        return [redact(v) for v in x]
    return SECRET_TEXT.sub("[hidden]", x) if isinstance(x, str) else x


class Trace:
    def __init__(self, run: str, root: Path | None = None) -> None:
        self.path = (root or REPO / "traces") / re.sub(r"[^\w.-]", "_", run)[:80] / "steps.jsonl"

    def step(self, what: str, **data: Any) -> None:
        line = json.dumps(redact({"wall": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "step": what, **data}),
                          ensure_ascii=False, default=str)
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
