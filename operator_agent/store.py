"""One SQLite file that survives a crash.

Restaurant picture: the receipt book, the order board and the notebook, all in one safe.

- kv       first answers and small state (put_first: only the first value is kept)
- memory   scoped notes: source, time, replaced, forgotten (see memory.py)
- actions  the ledger: one row per action key, written BEFORE the action is sent
- queue    events waiting for an agent, so a restart continues where it stopped

The kv part is adapted from my Week 2 harness (harness/store.py).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
STATE_DIR = REPO / "state"

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (ns TEXT, k TEXT, v TEXT NOT NULL, PRIMARY KEY (ns, k));
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL, scope TEXT NOT NULL, subject TEXT NOT NULL,
  k TEXT NOT NULL, text TEXT, value TEXT, source TEXT NOT NULL, at TEXT NOT NULL,
  replaced_by INTEGER, forgotten_at TEXT);
CREATE INDEX IF NOT EXISTS mem_live ON memory (run, scope, subject, k);
CREATE TABLE IF NOT EXISTS actions (
  key TEXT PRIMARY KEY, seq INTEGER, run TEXT NOT NULL, agent TEXT, tool TEXT NOT NULL, args TEXT NOT NULL,
  prospect TEXT, person TEXT, tier TEXT, rule TEXT, state TEXT NOT NULL, reason TEXT, event TEXT,
  approval_id TEXT, result TEXT, at TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS act_run ON actions (run, state);
CREATE TABLE IF NOT EXISTS queue (
  run TEXT, event_id TEXT, kind TEXT, at TEXT, payload TEXT, state TEXT, seq INTEGER PRIMARY KEY AUTOINCREMENT,
  UNIQUE (run, event_id));
"""


class Store:
    def __init__(self, path: Path | str | None = None) -> None:
        if path is None:
            STATE_DIR.mkdir(exist_ok=True)
            path = STATE_DIR / "operator.db"
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")  # saved on the disk before we continue
            self._db.executescript(SCHEMA)
            self._db.commit()

    def close(self) -> None:
        with self.lock:
            self._db.close()

    def run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # ---- kv ---------------------------------------------------------------
    def get(self, ns: str, k: str, default: Any = None) -> Any:
        r = self.rows("SELECT v FROM kv WHERE ns=? AND k=?", (ns, k))
        return json.loads(r[0]["v"]) if r else default

    def put(self, ns: str, k: str, v: Any) -> None:
        self.run("INSERT OR REPLACE INTO kv VALUES (?,?,?)", (ns, k, json.dumps(v)))

    def put_first(self, ns: str, k: str, v: Any) -> tuple[Any, bool]:
        """Keep only the first value. Returns (stored value, was it new)."""
        with self.lock:
            new = self.run("INSERT OR IGNORE INTO kv VALUES (?,?,?)", (ns, k, json.dumps(v))).rowcount == 1
            return (v if new else self.get(ns, k)), new

    def delete(self, ns: str, k: str) -> None:
        self.run("DELETE FROM kv WHERE ns=? AND k=?", (ns, k))
