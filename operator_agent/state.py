"""Everything true about ONE run, read from the store: time, owner, offer, people, stop, mail threads.

Each shared fact has one home. Agents, the policy and the reports all read it from here.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from .memory import Memory
from .store import Store


def when(s: Any) -> dt.datetime:
    try:
        d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def flat(s: str | None) -> str:
    """Only the words, for a comparison: 'Yes, please!' and 'yes please' are the same."""
    return re.sub(r"\W+", " ", s or "").strip().lower()


def working_days(a: dt.datetime, b: dt.datetime) -> int:
    """Full working days from a to b (Mon-Fri)."""
    n, d = 0, a
    while d + dt.timedelta(days=1) <= b:
        d += dt.timedelta(days=1)
        n += d.weekday() < 5
    return n


class RunState:
    def __init__(self, store: Store, run: str) -> None:
        self.s, self.run, self.mem = store, run, Memory(store, run)

    # ---- small run facts --------------------------------------------------
    def fact(self, k: str, default: Any = None) -> Any:
        return self.s.get(f"run:{self.run}", k, default)

    def set_fact(self, k: str, v: Any) -> None:
        self.s.put(f"run:{self.run}", k, v)

    @property
    def now(self) -> str:
        return self.fact("now", "1970-01-01T00:00:00+00:00")

    def move_clock(self, at: str | None) -> None:
        """Virtual time only goes forward: a late, reordered event must not turn it back."""
        if at and when(at) > when(self.now):
            self.set_fact("now", at)

    @property
    def stopped(self) -> bool:
        return bool(self.fact("stopped"))

    # ---- owner and offer --------------------------------------------------
    def owner(self) -> dict:
        n = self.mem.get("business", "owner", "entry")
        return n["value"] if n else {"id": "", "name": "the owner", "goal": {"text": "", "measure": ""}, "rules": [], "voice": [], "limits": {}}

    def limit(self, name: str, default: Any) -> Any:
        return (self.owner().get("limits") or {}).get(name, default)

    def offer(self) -> list[dict]:
        return [{**n["value"], "since": n["at"], "note": n["id"]} for n in self.mem.live("business", "offer")]

    def owner_texts(self) -> list[str]:
        return self.fact("owner_texts", [])

    def add_owner_text(self, text: str) -> None:
        t = self.owner_texts()
        if text and text not in t:
            self.set_fact("owner_texts", t + [text])

    # ---- people -----------------------------------------------------------
    def know(self, *names: str) -> str:
        """Tie the names of one person (mail address, person id) together. Returns the main one."""
        ids = [n.strip().lower() for n in names if n and str(n).strip()]
        if not ids:
            return ""
        main = next((m for i in ids if (m := self.s.get(f"who:{self.run}", i))), ids[0])
        for i in ids:
            self.s.put_first(f"who:{self.run}", i, main)
        self.s.put(f"alias:{self.run}", main, list(dict.fromkeys([*self.s.get(f"alias:{self.run}", main, []), *ids])))
        return main

    def record_id(self, name: str) -> str:
        """The id under which the world's own record knows this person. A stop saved under a mail address would not close the id."""
        n = self.who(name)
        return next((i for i in [n, *self.s.get(f"alias:{self.run}", n, [])] if "@" not in i), n)

    def who(self, name: str) -> str:
        n = clean_address(name)
        if len(same := self.s.get(f"names:{self.run}", n, [])) == 1:  # a name that only one person has
            n = same[0]
        return self.s.get(f"who:{self.run}", n, n)

    def company_of(self, person: str) -> str:
        return self.s.get(f"company:{self.run}", self.who(person), "")

    def set_company(self, person: str, company: str) -> None:
        if person and company:
            self.s.put(f"company:{self.run}", self.who(person), company.strip().lower())

    def saw(self, data: Any, about: str = "", full: bool = False) -> list[str]:
        """Remember the people a record names. A mail may go only to a person from a record, never to a guessed address.
        full: this is the prospect's whole record, so it is compared with our last reading. Returns what changed."""
        news: list[str] = []
        found: list[dict] = []

        def walk(x: Any, path: str) -> None:
            if isinstance(x, dict):
                near = {k: v for k, v in x.items() if isinstance(v, (str, int)) and not isinstance(v, bool)}
                ids = [str(v).strip().lower() for k, v in near.items() if is_person(str(v), f"{path}.{k}")]
                if ids:
                    found.append({"write_to": ids, **{k: v for k, v in near.items() if re.search(r"^(full_?)?name$|role|title", k, re.I)}})
                for k, v in x.items():
                    if isinstance(v, (dict, list)):
                        walk(v, f"{path}.{k}")
            elif isinstance(x, list):
                for v in x:
                    if isinstance(v, str) and is_person(v, path):
                        found.append({"write_to": [v.strip().lower()]})
                    walk(v, path)

        walk(data, "")
        for f in found:
            for i in f["write_to"]:
                self.s.put(f"people:{self.run}", i, about or True)
            f["write_to"].sort(key=lambda i: "@" not in i)
            name = next((str(v).strip().lower() for k, v in f.items() if "name" in k.lower()), "")
            if name and " " in name:
                old = self.s.get(f"names:{self.run}", name, [])
                if not set(old) & set(f["write_to"]):
                    self.s.put(f"names:{self.run}", name, [*old, f["write_to"][0]])
        if about and full:
            if not found and self.people_of(about):
                return []  # an empty answer is not news
            news = self._compare(about.strip().lower(), found)
        if about:
            self.s.put(f"record:{self.run}", about.strip().lower(), found[:12])
            if full:
                self.s.put(f"read_at:{self.run}", about.strip().lower(), self.now)  # when the whole SOURCE was read and compared, not when a note was written
            self.s.put(f"record_text:{self.run}", about.strip().lower(), json.dumps(data, ensure_ascii=False, default=str)[:4000])

        return news

    def _compare(self, p: str, new: list[dict]) -> list[str]:
        """The same record, read again: who left, and which facts are old now. Our notes follow the source; the old text stays as a replaced version."""
        news, was = [], self.s.get(f"was:{self.run}", p, [])
        for old in self.s.get(f"full:{self.run}", p) or self.people_of(p) or []:
            now = next((n for n in new if set(n["write_to"]) & set(old["write_to"])), None)
            if not now:
                news.append(f"{old['write_to'][0]} is not in the record any more")
                for i in old["write_to"]:
                    self.s.put(f"gone:{self.run}", self.who(i), self.now)
                continue
            for k, x in old.items():
                y = now.get(k)
                if k == "write_to" or not y or x == y:
                    continue
                news.append(f"{old['write_to'][0]}: {k} was '{x}', now '{y}'")
                was.append([old["write_to"][0], k, str(x), str(y)])
                word = re.compile(rf"(?<!\w){re.escape(str(x))}(?!\w)", re.I)
                for n in [n for w in (p, *old["write_to"]) for n in self.mem.live("prospect", w)]:
                    if not n["k"].startswith(("mail:", "stage", "opt_out")) and word.search(n["text"] or ""):
                        self.mem.put("prospect", n["subject"], n["k"], word.sub(lambda _: str(y), n["text"]), f"record of {p}, read again", self.now, n["value"])
        true_now = {str(v) for n in new for k, v in n.items() if k != "write_to"}
        for n in new:
            for i in n["write_to"]:
                self.s.delete(f"gone:{self.run}", self.who(i))
        self.s.put(f"was:{self.run}", p, [w for w in was if w[2] not in true_now])
        self.s.put(f"full:{self.run}", p, new)
        return news

    def left(self, person: str) -> str:
        """When this person disappeared from the record, or ''. A mail from them after that opens the door again."""
        at = self.s.get(f"gone:{self.run}", self.who(person), "")
        return "" if not at or any(m["dir"] == "in" and when(m["at"]) > when(at) for m in self.thread(person)) else at

    def old_fact_in(self, prospect: str, text: str) -> str:
        for who, k, x, y in self.s.get(f"was:{self.run}", prospect.strip().lower(), []):
            if re.search(rf"(?<!\w){re.escape(x)}(?!\w)", text, re.I):
                return f"{who}: {k} was '{x}', now '{y}'"
        return ""

    def team_size(self, prospect: str) -> int | None:
        m = re.search(r"team_size\W{1,4}(\d+)", self.record_text(prospect))
        return int(m[1]) if m else None

    def record_text(self, prospect: str) -> str:
        return self.s.get(f"record_text:{self.run}", prospect.strip().lower(), "")

    def people_of(self, prospect: str) -> list[dict] | None:
        """People named in this prospect's record; None when nobody read the record yet."""
        return self.s.get(f"record:{self.run}", prospect.strip().lower())

    def people_in(self, prospect: str) -> list[str]:
        """Everybody at this company we had mail with."""
        return sorted({n["subject"] for n in self.mem.live("prospect", None, "mail:") if self.company_of(n["subject"]) == prospect.lower()})

    def is_known(self, name: str, prospect: str) -> bool:
        n = clean_address(name)
        if self.s.get(f"people:{self.run}", n) or (self.company_of(n) and n != prospect.lower()):
            return True
        return n == prospect.lower() and self.people_of(prospect) == []  # this market has no separate people: the prospect is the address

    def opt_out(self, who: str, scope: str, words: str, source: str) -> None:
        key = self.who(who)
        if scope == "company":
            key = self.company_of(key) or key
        self.mem.put("prospect", key, "opt_out", f"asked to be left alone ({scope}): {words[:300]}", source, self.now,
                     {"scope": scope})

    def stop_words(self, who: str) -> str:
        n = self.mem.get("prospect", self.who(who), "opt_out")
        return (n or {}).get("text") or "asked to be left alone"

    def wrote(self, person: str) -> bool:
        return bool(person) and any(m["dir"] == "in" for m in self.thread(person))

    def opted_out(self, *names: str) -> str:
        """The name that must not be contacted, or ''. Checks the person, the company, the mail domain."""
        for n in names:
            if not n:
                continue
            p = self.who(n)
            for k in (p, clean_address(n)):
                if self.mem.get("prospect", k, "opt_out"):
                    return k
            c = self.company_of(p) or n.strip().lower()
            o = self.mem.get("prospect", c, "opt_out")
            if o and (o["value"] or {}).get("scope") == "company":
                return c
        return ""

    # ---- mail threads -----------------------------------------------------
    def add_mail(self, person: str, direction: str, mail_id: str, subject: str, body: str, at: str, **extra: Any) -> None:
        self.mem.put("prospect", self.who(person), f"mail:{mail_id}", body, f"mail {mail_id}", at,
                     {"dir": direction, "subject": subject, "id": mail_id, **extra})

    def thread(self, person: str) -> list[dict]:
        ms = [{"at": n["at"], "body": n["text"], **n["value"]} for n in self.mem.live("prospect", self.who(person), "mail:")]
        return sorted(ms, key=lambda m: when(m["at"]))

    def promises(self, prospect: str | None = None) -> list[dict]:
        return [n for n in self.mem.live("work", prospect, "promise:") if not n["value"].get("kept")]

    def owes(self, person: str) -> str:
        """What we still owe this person, or '': a promise that is due, or a price that changed after we named it.
        It gives a second reply to the same mail its own name in the ledger."""
        who = self.who(person)
        for n in self.promises(self.company_of(who) or None):
            if n["value"].get("due") and when(n["value"]["due"]) <= when(self.now):
                return n["k"]
        for o in self.offer():
            old = {float(x) for x in o.get("old_amounts") or []}
            last = next((m for m in reversed(self.thread(who)) if m["dir"] == "out" and re.search(r"\d", m["body"] or "")), None)
            if last and old and when(last["at"]) < when(o["since"]) and any(re.search(rf"(?<![\d.,]){x:g}(?![\d]|[.,]\d)", last["body"]) for x in old):
                return f"new_price:{o['note']}"
        return ""

    # ---- ledger -----------------------------------------------------------
    def actions(self, *states: str, tool: str | None = None) -> list[dict]:
        q, a = "SELECT * FROM actions WHERE run=?", [self.run]
        if states:
            q, a = q + f" AND state IN ({','.join('?' * len(states))})", a + list(states)
        if tool:
            q, a = q + " AND tool=?", a + [tool]
        return [{**r, "args": json.loads(r["args"]), "result": json.loads(r["result"]) if r["result"] else None}
                for r in self.s.rows(q + " ORDER BY seq", tuple(a))]

    def said(self, person: str, words: str) -> str:
        """The last mail of this person that holds these exact words, or ''."""
        yes = flat(words)
        return next((m["body"] for m in reversed(self.thread(person)) if m["dir"] == "in" and len(yes) > 1 and yes in flat(m["body"])), "")

    def writers(self, prospect: str, words: str) -> list[str]:
        """The people of this company who wrote these exact words to us."""
        return [p for p in self.people_in(prospect) if self.said(p, words)]

    def stage(self, prospect: str) -> str:
        n = self.mem.get("prospect", prospect, "stage")
        return n["value"]["stage"] if n else "new"


def is_person(value: str, path: str) -> bool:
    """Is this value the address or id of a person? An email always is; an id only under a people-like field."""
    v = value.strip()
    if re.fullmatch(r"[\w.+-]+@[\w.-]+\w", v):
        return True
    return bool(v) and len(v) <= 60 and " " not in v and bool(re.search(r"(person|people|contact|attendee|stakeholder)s?\w*(\.(id|key|handle))?$", path, re.I)) \
        and bool(re.search(r"id$|key$|handle$|(people|contacts|person)$", path, re.I))


def clean_address(name: str) -> str:
    m = re.search(r"[\w.+-]+@[\w.-]+\w", str(name or ""))
    return (m.group(0) if m else str(name or "")).strip().lower()
