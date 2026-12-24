"""Memory in three scopes, as records, not as chat history.

prospect: what a person or company said, asked for, and whether they want to hear from us
work:     what we did, what is open, what we promised, what we learned
business: the offer, prices, rules (each has ONE home here for a run)

Every note has a source and a time. A new note with the same key REPLACES the old one (the old one
stays, marked). A note can be FORGOTTEN: its text is erased, only the fact that it was erased stays.
"""
from __future__ import annotations

import json
from typing import Any

from .store import Store

SCOPES = ("prospect", "work", "business")


class Memory:
    def __init__(self, store: Store, run: str) -> None:
        self.s, self.run = store, run

    def put(self, scope: str, subject: str, key: str, text: str, source: str, at: str, value: Any = None) -> int:
        if scope not in SCOPES:
            raise ValueError(f"unknown scope {scope}")
        if not source or not at:
            raise ValueError("a note needs a source and a time")
        subject = subject.strip().lower()
        with self.s.lock:
            old = self.get(scope, subject, key)
            if old and old["text"] == text and old["value"] == value:
                return old["id"]  # the same fact again is not a new note
            new = self.s.run("INSERT INTO memory (run,scope,subject,k,text,value,source,at) VALUES (?,?,?,?,?,?,?,?)",
                             (self.run, scope, subject, key, text, json.dumps(value), source, at)).lastrowid
            if old:
                self.s.run("UPDATE memory SET replaced_by=? WHERE id=?", (new, old["id"]))
            return int(new)

    def live(self, scope: str, subject: str | None = None, prefix: str = "") -> list[dict]:
        q, a = "SELECT * FROM memory WHERE run=? AND scope=? AND replaced_by IS NULL AND forgotten_at IS NULL", [self.run, scope]
        if subject is not None:
            q, a = q + " AND subject=?", a + [subject.strip().lower()]
        if prefix:
            q, a = q + " AND substr(k,1,?)=?", a + [len(prefix), prefix]
        return [self._open(r) for r in self.s.rows(q + " ORDER BY id", tuple(a))]

    def get(self, scope: str, subject: str, key: str) -> dict | None:
        r = [n for n in self.live(scope, subject, key) if n["k"] == key]
        return r[-1] if r else None

    def forget(self, subject: str, at: str, why: str, keep: tuple[str, ...] = ("opt_out",)) -> int:
        """Erase what we know about a person or company, in every version. An opt-out itself is kept:
        without it we could write to them again."""
        with self.s.lock:
            ids = [r["id"] for r in self.s.rows(
                "SELECT id,k FROM memory WHERE run=? AND scope='prospect' AND subject=? AND forgotten_at IS NULL",
                (self.run, subject.strip().lower())) if r["k"] not in keep]
            for i in ids:
                self.s.run("UPDATE memory SET text=NULL, value=NULL, forgotten_at=?, source=source||? WHERE id=?",
                           (at, f" | forgotten: {why}", i))
            return len(ids)

    def version(self) -> str:
        r = self.s.rows("SELECT COUNT(*) n, MAX(id) m FROM memory WHERE run=?", (self.run,))[0]
        return f"{r['m'] or 0}"

    def dump(self) -> list[dict]:
        return [self._open(r) for r in self.s.rows("SELECT * FROM memory WHERE run=? ORDER BY id", (self.run,))]

    @staticmethod
    def _open(r: dict) -> dict:
        return {**r, "value": json.loads(r["value"]) if r["value"] else None}
