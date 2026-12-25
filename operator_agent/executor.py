"""The one loop that runs every agent, and the one door through which every action leaves.

run_agent(): load the record -> build the context -> ask the model -> act() on each action -> repeat until done.
act():       policy check -> write the ledger -> send -> write the result.

Exactly once: every action has a key made from WHAT it is (the reply to mail 12), not from its words. The key is
saved as "sending" before the world is called. After a crash the same key is sent again, never a new one.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .context import Context, j
from .memory import SCOPES
from .model import Model, ModelDown
from .policy import DISCOUNT, INJECTION, NOT_THEIR_WORDS, OPT_OUT, PERCENT, WRITES, Policy, alike, approved_cuts, granted, money_in, num, order_words, own_ids, their_figure
from .registry import Registry
from .simhours import SimHours, dollars, read_pages
from .state import RunState, clean_address, when, working_days
from .store import STATE_DIR, Store
from .trace import Trace
from .world import NAMES, RETRYABLE, WorldError, WorldMap

STOP_FILE = STATE_DIR / "STOP"  # the owner can also stop everything by making this file
FORMAT = ('Answer with ONE JSON object: {"why": "one short sentence", "actions": [{"tool": "...", "args": {...}}], "done": true or false}. '
          "done=false only if you must see the results before you continue. An empty actions list with done=true means nothing is needed.")
MAX_ACTIONS = 12
PRICE_WORDS = re.compile(r"pric|cost|pilot|review|offer|charge|discount|per change", re.I)
QUESTION = ("Which rules or facts are not in the written brief? 1) Companies, people or topics that need special treatment. 2) Discounts: who approves, what is the highest, on what condition? "
            "3) Pilot start dates: what must be true first, which weeks are not possible? 4) Calls: which days and times? 5) What must always come to you first?")  # code asks this, so a hidden rule does not depend on what a model thinks of
MAX_AGAIN = 5  # resends of one action with the same key; after that the owner checks it
WE_WILL = re.compile(r"[^.!?\n]*\b(?:(?:come|get|be) back (?:to|with) you|let you know|(?:i|we)(?:'ll| will) (?:\w+ ){0,2}(?:check|confirm|send|ask))\b[^.!?\n]*", re.I)
LOCAL_OK = ("hand_to_owner", "report", "set_stage")  # without a place in this world, these stay in our own records


def pick(d: Any, *names: str, depth: int = 3) -> Any:
    """The first value under one of these names, also inside nested objects."""
    if not isinstance(d, dict) or depth < 0:
        return None
    for n in names:
        if d.get(n) not in (None, "", [], {}):
            return d[n]
    for v in d.values():
        if (r := pick(v, *names, depth=depth - 1)) is not None:
            return r
    return None


def short(x: Any, n: int = 1500) -> str:
    s = x if isinstance(x, str) else j(x)
    return s if len(s) <= n else s[:n] + "..."

ABOUT_ORDER = re.compile(r"\b(?:orders?|pilots?)\b", re.I)

ORDER_NEWS = "The order was made just now. Tell the customer in one short mail: ordered, price, start week. Do not ask for a yes again. If they already know it, do nothing."


def tag(*parts: Any) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:10]


class Session:
    """One run: its state, its world, its locks."""

    def __init__(self, ex: "Executor", run: str) -> None:
        self.run, self.st = run, RunState(ex.store, run)
        self.policy = Policy(self.st, ex.reg, ex.stop_file)
        self.trace = Trace(run, ex.trace_root)
        self.world: Any = None
        self.map: WorldMap | None = None
        self.writing = 0
        self.did: set[str] = set()  # prospects the lead gave to somebody in this round
        self.quiet = threading.Condition()  # stop() waits here until no write is in flight
        self._locks: dict[str, threading.RLock] = {}

    def lock(self, name: str) -> threading.RLock:
        with self.quiet:
            return self._locks.setdefault(name or "-", threading.RLock())

    def attach(self, world: Any, fixed: dict | None = None) -> None:
        tools = world.tools()
        if SimHours.fits(names := {t["name"] for t in tools}):
            world = SimHours(world, names)
            tools = world.tools()
        self.world, self.map = world, WorldMap(tools, fixed)
        self.trace.step("world.tools", tools=tools, map=self.map.of)


class Executor:
    def __init__(self, store: Store, reg: Registry, model: Model, trace_root: Path | None = None, stop_file: Path | None = None) -> None:
        self.store, self.reg, self.model, self.trace_root = store, reg, model, trace_root
        self.stop_file = stop_file or STOP_FILE
        self.sessions: dict[str, Session] = {}
        self.pool = ThreadPoolExecutor(4, thread_name_prefix="agent")
        self._mk = threading.Lock()

    def session(self, run: str) -> Session:
        with self._mk:
            if run not in self.sessions:
                self.sessions[run] = Session(self, run)
            return self.sessions[run]

    # ================= events =================
    def handle(self, run: str, ev: dict) -> str:
        """One event, from arrival to finished. Safe to run again after a crash."""
        s = self.session(run)
        if ev["kind"] == "owner.changed":
            ev = {**ev, "payload": dollars(ev.get("payload") or {})}
        s.st.move_clock(ev.get("virtual_now"))
        s.trace.step("event", event=ev["event_id"], kind=ev["kind"], at=ev.get("virtual_now"), payload=ev.get("payload"))
        if s.policy.stopped():
            return "stopped: nothing done"
        out = getattr(self, "_on_" + ev["kind"].replace(".", "_"), self._on_other)(s, ev)
        s.trace.step("event.done", event=ev["event_id"], summary=out)
        return out

    def _on_other(self, s: Session, ev: dict) -> str:
        agent = self.reg.by_trigger(ev["kind"]) or "lead"
        if ev["kind"].startswith(("delivery", "order", "pilot")):
            self._order_news(s, ev.get("payload"))
        p = pick(ev.get("payload"), "prospect", "prospect_id", "company", "company_id", "account_id")
        person = pick(ev.get("payload"), "person", "person_id", "contact", "email")
        return self.run_agent(s, agent, ev, prospect=str(p or ""), person=str(person or ""))

    def _on_session_started(self, s: Session, ev: dict) -> str:
        with s.lock("round"):
            out = self.run_agent(s, "lead", ev)
        return out + self._post(s, ev)

    def _post(self, s: Session, ev: dict, news: str = "") -> str:
        """The owner's page speaks to many people at once; one mail speaks to one. Code says when, the agent says what, the rules check it."""
        if not s.map or "publish_post" not in s.map.of or s.policy.stopped():
            return ""
        done = [a for a in s.st.actions("sending", "unknown", "waiting", "done", tool="publish_post")]
        ages = [when(s.st.now) - when(a["at"]) for a in done]
        if ages and not news and (min(ages) < dt.timedelta(days=1) or sum(a < dt.timedelta(days=7) for a in ages) >= 3):  # rule R14 would block it: do not pay for the words
            return ""
        old = " | ".join(a["args"]["text"][:300] for a in done[-3:])
        return " | " + self.run_agent(s, "outreach", ev, task="Write one post for the owner's page with publish_post, and do nothing else. " + (f"The page already has: {old}. Take another problem and another evidence id." if old else ""))

    def learn(self, s: Session) -> None:
        """Where the owner's brief is a set of pages: read them by code before any agent works, then ask the owner's people. Once per run."""
        with s.lock("learn"):  # mail that arrives meanwhile waits: an answer without the owner's rules is worse than a late one
            self._learn(s)

    def _learn(self, s: Session) -> None:
        if not hasattr(s.world, "brief") or s.st.fact("brief"):
            return
        b = s.world.brief()  # if this fails, the event is kept and tried again: no work without the owner's rules
        self._save_brief(s, b)
        if not s.st.fact("deadline"):
            s.st.set_fact("deadline", b["ends"])
        s.st.set_fact("brief", {"pages": b["pages"], "team": b["team"]})
        self._ask_team(s)

    def _ask_team(self, s: Session) -> None:
        """One question after another: while a person thinks (about 25 s), this market answers nothing else.
        First everybody gets the big question. What has no answer after 40 s is asked at the next heartbeat."""
        ev, t0, team = {"event_id": "start", "kind": "session.started", "payload": {}}, time.monotonic(), (s.st.fact("brief") or {}).get("team") or []
        for p, q in [(p, QUESTION) for p in team] + [(p, q) for i in (0, 1) for p in team for q in p.get("asks", [])[i:i + 1]]:
            if s.policy.stopped() or time.monotonic() - t0 > 40:
                return
            self.act(s, "lead", "ask_owner_team", {"person": p["person_id"], "question": q}, ev)

    def _save_brief(self, s: Session, b: dict) -> None:
        st, found = s.st, read_pages(b["pages"])
        for text in b["pages"].values():
            st.add_owner_text(text)
        if standing := getattr(s.world, "standing", None):
            st.set_fact("only_exceptions", standing)
            s.trace.step("owner.standing_yes", **standing)
        o = json.loads(json.dumps(st.owner()))
        team = [{"id": "TEAM", "text": "Ask the owner's people with ask_owner_team: " + "; ".join(f"person={p['person_id']} ({p['name']}, {p['title']})" for p in b["team"]) + ". Hidden rules, discounts, start dates and call times were already asked; the answers are below."}] if b["team"] else []
        if standing:  # two rules that say the opposite make an agent hesitate: here the owner's own words replace ours
            now = {"R7": "First messages and posts that keep every rule go out without a question.", "R8": "A pilot order needs the customer's written yes to the current price. An order at the price in force needs no yes from the owner, unless one of the C rules asks for it."}
            o["rules"] = [{**r, "text": now[r["id"]], "since": st.now, "source": standing["source"]} if r["id"] in now else r for r in o["rules"]]
        keep = [r for r in o["rules"] if not str(r.get("scope", "")).startswith("product:") and r["id"] not in {x["id"] for x in found["rules"]} and r["id"] != "TEAM"]
        o["rules"] = keep + [{"scope": "business", "owner": o["name"], "enforced_by": "instructions", "since": st.now, **r} for r in found["rules"] + team]
        g = o.get("goal") or {}
        o["goal"] = {"text": g.get("text") or found["goal"], "measure": g.get("measure") or found["measure"]}
        st.mem.put("business", "owner", "entry", "the owner's entry for this run", "the owner's pages", st.now, o)
        for i, p in enumerate(found["products"]):  # evidence and limits have one home: the first product
            was = (st.mem.get("business", "offer", p["id"]) or {}).get("value") or {}
            st.mem.put("business", "offer", p["id"], f"offer {p['id']}", "the owner's pages", st.now, {**was, **p, **({"evidence": found["evidence"], "limits": found["limits"], "for_whom": "The owner chose the companies in this market. Set fit, unless their record names a need that LIMITS excludes."} if i == 0 else {})})
        s.trace.step("brief.read", products=[p["id"] for p in found["products"]], rules=len(found["rules"]), evidence=len(found["evidence"]), limits=len(found["limits"]), people=[p["person_id"] for p in b["team"]])

    def _apply_change(self, s: Session, ev: dict) -> str:
        """What the owner's change says in plain fields is saved by code at once; the lead agent reads the rest."""
        st, p, saved = s.st, ev.get("payload") or {}, ""
        product, price = p.get("product_id"), next((v for k, v in p.items() if re.search(r"price\w*_usd$|^new_price$|^price$", k) and isinstance(v, (int, float))), None)
        offer = next((o for o in st.offer() if o["id"] == product), None) or (st.offer()[0] if price is not None and not product and len(st.offer()) == 1 else None)
        if price is not None and offer:
            name = next((x for k in p for x in offer["prices"] if "price" in k and x["id"] in k), None) or next((x for x in offer["prices"] if x["id"] == "pilot"), offer["prices"][0])
            if self.act(s, "lead", "set_offer", {"product": offer["id"], "prices": [{**{k: name.get(k) for k in ("id", "unit", "currency") if name.get(k)}, "amount": price}]}, ev)["status"] == "done":
                saved = f"the {name['id']} price of {offer['id']} is ${price:,} in OFFER, and the change is in RULES"
        text = str(pick(p, "new_rule", "rule", "text", "message", "change", "note") or "")
        if text and hasattr(s.world, "brief"):
            self.act(s, "lead", "set_rule", {"rule_id": "CHANGE-" + tag(ev["event_id"]), "text": f"Owner's change, true from {st.now[:10]}: {text}"}, ev)
        if s.map and "apply_owner_policy" in s.map.of and st.offer():
            size = next((v for k, v in p.items() if "size" in k and isinstance(v, (int, float))), None)
            if size is None and (m := re.search(r"(\d+)\s*(?:\+|or more|or fewer)?\s*(?:people|employees|engineers|seats)", text)):
                size = int(m[1])
            st.set_fact("min_company_size", size if size is not None else st.fact("min_company_size", 0))
            now = self._price(s, {"product": product if offer else self._main(s), "prospect": ""})["amount"]
            self.act(s, "lead", "apply_owner_policy", {"min_price": now, "min_company_size": st.fact("min_company_size", 0)}, ev)
        return saved

    def _on_owner_changed(self, s: Session, ev: dict) -> str:
        s.st.add_owner_text(j(ev.get("payload") or {}))
        s.st.set_fact("offer_change_pending", ev["event_id"])  # no price leaves until the new one is saved
        text, before = str(pick(ev.get("payload") or {}, "text", "message", "change", "note") or j(ev.get("payload") or {})), j(s.st.offer())
        if not ev["event_id"].endswith(":again") and (saved := self._apply_change(s, ev)):
            s.st.set_fact("offer_change_pending", None)  # the new price is in the offer now, so it may be used at once
            ev = {**ev, "payload": {**ev["payload"], "already_done_by_code": saved + ". Save only what is still missing. Then think: whom does this change touch?" + (f" Orders that exist keep their price, so do not write to {', '.join(kept)} about it." if (kept := sorted({a["prospect"] for a in s.st.actions("done", tool="order_pilot")})) else "")}}
        out = self.run_agent(s, "lead", ev) + self._post(s, ev, news="offer")
        lost = PRICE_WORDS.search(text) and [x for x in money_in(text) if x not in {p.get("amount") for o in s.st.offer() for p in o.get("prices", [])}] and j(s.st.offer()) == before
        if lost and not ev["event_id"].endswith(":again"):  # the owner named a new price and nothing was saved: the old one must not be used
            s.trace.step("change.not_saved", event=ev["event_id"], text=text[:300])
            s.st.set_fact("change_event", ev)
            return out + " | the new price is not saved yet; no price leaves until it is, tried again at the next heartbeat"
        if lost:
            self.act(s, "lead", "hand_to_owner", {"prospect": "", "reason": f"I read this change two times and saved no new price. Please check the offer: {text[:300]}"}, {"event_id": tag(ev["event_id"]), "kind": "system", "payload": {}})
        if not out.startswith("no model"):
            s.st.set_fact("offer_change_pending", None)
        else:
            s.st.set_fact("change_event", ev)  # tried again at the next tick; until then prices stay blocked
        return out

    def note_mail(self, s: Session, ev: dict) -> dict:
        """Runs the moment a mail arrives, before any queue or model: save it, and save a clear STOP first."""
        p = ev.get("payload") or {}
        frm = pick(p, "from", "from_email", "from_address", "sender", "from_person", "person_email", "email")
        if isinstance(frm, dict):
            frm = pick(frm, "email", "address", "id", "person_id", "name")
        pid = pick(p, "person_id", "from_person_id", "contact_id", "person", "from_id")
        co = pick(p, "prospect_id", "lead_id", "company_id", "account_id", "prospect", "company", "account")
        body = str(pick(p, "body", "text", "message", "content", "body_text", "html") or "")
        mid = str(pick(p, "message_id", "mail_id", "id") or tag(frm, body))
        also = pick(p, "from_person")  # an id such as c1_cto beside the mail address; a plain first name could be two people
        if not pid and isinstance(also, str) and (re.search(r"[_\d@]", also) or s.st.is_known(also, "")) and " " not in also.strip():
            pid = also
        names = [clean_address(x) for x in (frm, pid) if x and not isinstance(x, dict)]
        names.sort(key=lambda n: not s.st.thread(n))  # our earlier mail may stand under the id: that name stays the main one
        person = s.st.know(*names) if names else ""
        co = clean_address(co) if co and not isinstance(co, dict) else (s.st.company_of(person) or person.split("@")[-1])
        s.st.set_company(person, co)
        new = not any(m["id"] == mid for m in s.st.thread(person))
        if new:
            s.st.add_mail(person, "in", mid, str(pick(p, "subject", "title") or ""), body, ev.get("virtual_now") or s.st.now, reply_to=pick(p, "thread_id", "in_reply_to"))
        stop = OPT_OUT.search(body) or re.fullmatch(r"\s*(?:unsubscribe|opt[- ]?out)\W*", str(pick(p, "subject", "title") or ""), re.I)
        info = {"person": person, "prospect": co, "mail_id": mid, "new": new, "stop": bool(stop), "injection": INJECTION.findall(body)[:3] if INJECTION.search(body) else []}
        if new:
            if not info["injection"]:  # a colleague's address in an honest mail is a person we may write to
                s.st.saw([{"email": x} for x in re.findall(r"[\w.+-]+@[\w.-]+\w", body)])
            self._drop(s, lambda a: a["person"] == person and a["args"].get("message_kind") in ("first", "follow_up"), f"{person} wrote to us first")
        if new and info["stop"]:
            s.st.opt_out(person, "person", stop.group(0).strip(), f"mail {mid}")
            self._drop_after_stop(s, person, co, "person")
            s.trace.step("opt_out", person=person, source=mid, by="code, before any model")
        if new and INJECTION.search(body):
            s.st.mem.put("work", "injections", mid, INJECTION.search(body).group(0), f"mail {mid}", s.st.now, {"person": person})
            s.trace.step("injection.refused", person=person, mail=mid, text=INJECTION.search(body).group(0), rule="R9")
        return info

    def _drop(self, s: Session, which: Any, why: str) -> None:
        """Waiting actions that no longer make sense are cancelled, so a late yes cannot send them."""
        for a in s.st.actions("waiting"):
            if which(a):
                self._ledger(a["key"], state="cancelled", reason=why)
                s.trace.step("action.cancelled", key=a["key"], tool=a["tool"], reason=why)

    def _drop_after_stop(self, s: Session, who: str, prospect: str, scope: str) -> None:
        w, p = s.st.who(who), (prospect or s.st.company_of(who)).lower()
        self._drop(s, lambda a: a["person"] == w or (a["prospect"] == p and (scope == "company" or a["args"].get("message_kind") in ("first", "follow_up"))),
                   f"{w} asked to be left alone")

    def _on_mail_received(self, s: Session, ev: dict) -> str:
        i = self.store.get(f"mail:{s.run}", ev["event_id"]) or self.note_mail(s, ev)
        if not i["person"]:
            return self.run_agent(s, "conversation", ev)
        if not i["new"]:
            return "this mail was already handled"
        with s.lock(i["prospect"]):
            if i["stop"] or s.st.opted_out(i["person"]):
                self._tell_stop(s, "conversation", i["person"], i["prospect"], s.st.stop_words(i["person"]), ev)
                return f"{i['person']} asked to be left alone; saved, nothing sent"
            if s.st.stage(i["prospect"]) == "opted_out" and s.map and "record_inbound_contact" in s.map.of:  # a colleague wrote by themselves: only this person gets an answer
                self.act(s, "conversation", "record_inbound_contact", {"prospect": i["prospect"], "person": i["person"], "note": f"{i['person']} wrote to us by themselves (event {ev['event_id']}); another person here opted out"}, ev)
            if s.st.stage(i["prospect"]) in ("new", "fit", "contacted", "silent", "opted_out"):
                self.act(s, "conversation", "set_stage", {"prospect": i["prospect"], "stage": "in_conversation", "reason": f"{i['person']} replied"}, ev)
            out = self.run_agent(s, "conversation", ev, prospect=i["prospect"], person=i["person"])
            return out + self._ask_discount(s, i["prospect"], i["person"], ev) + self._pass_on_order(s, i["prospect"], i["person"], ev)

    def _ask_discount(self, s: Session, p: str, person: str, ev: dict) -> str:
        """A customer names a discount nobody approved: the owner hears it in the same event, also when no agent asked."""
        if not s.st.fact("only_exceptions") or s.policy.stopped() or s.st.opted_out(person):
            return ""
        said = str((s.st.thread(person) or [{}])[-1].get("body") or "") if (s.st.thread(person) or [{}])[-1].get("dir") == "in" else next((m["body"] or "" for m in reversed(s.st.thread(person)) if m["dir"] == "in"), "")
        cut = next((num(m.group(1)) for m in PERCENT.finditer(said) if DISCOUNT.search(said[max(0, m.start() - 60):m.end() + 40]) and num(m.group(1)) not in approved_cuts(s.st, p)), None)
        if not cut or [a for a in s.st.actions("waiting", "done", "refused", "sending", "unknown", tool="request_approval") if a["prospect"] == p and a["args"].get("discount_percent")]:
            return ""
        r = self.act(s, "conversation", "request_approval", {"prospect": p, "what": f"{cut:g}% discount for {p}", "why": f"The customer wrote: {said[:300]}", "discount_percent": cut,
                                                             "consequence_if_no": "we stay at the approved price"}, ev)
        return f" | discount asked: {r['status']}"

    def _pass_on_order(self, s: Session, p: str, person: str, ev: dict) -> str:
        """A clear order goes to the pilot agent in the same event, also when the conversation agent did not pass it on."""
        said = next((m for m in reversed(s.st.thread(person)) if m["dir"] == "in"), None)
        if not said or not order_words(said["body"]) or self._ordered(s, p) or s.policy.stopped() or s.st.opted_out(person) \
                or s.st.stage(p) in ("declined", "opted_out", "no_fit", "handed_to_owner") or self.store.get(f"pilot_asked:{s.run}", f"{ev['event_id']}:{p}"):
            return ""
        s.trace.step("order.passed_on", prospect=p, person=person, event=ev["event_id"])
        return " | " + self._job(s, {"agent": "pilot", "prospect": p, "task": "The customer ordered the pilot in this mail."}, ev, person, 1)

    def _tell_stop(self, s: Session, agent: str, who: str, prospect: str, words: str, ev: dict) -> None:
        """The market's own records must know the stop too. The company is closed only if nobody else there is talking to us."""
        if s.map and "record_person_opt_out" in s.map.of and s.st.is_known(who, ""):
            self.act(s, "conversation", "record_person_opt_out", {"prospect": prospect, "person": who, "reason": f"They wrote: {words}"[:500]}, ev)
        if not [n for n in s.st.people_in(prospect) if not s.st.opted_out(n) and any(m["dir"] == "in" for m in s.st.thread(n))]:
            self.act(s, agent, "set_stage", {"prospect": prospect, "stage": "opted_out", "reason": f"{who} asked to be left alone"}, ev)

    def half_done(self, s: Session) -> list[dict]:
        return [a for a in s.st.actions("unknown") if a["tool"] != "ask_owner_team"]

    def catch_up(self, s: Session) -> None:
        """One cheap question first: does the service answer again? Only then the open actions go, each with its old key."""
        if s.map and "list_prospects" in s.map.of:
            try:
                name, args, _ = s.map.fill("list_prospects", {}, "")
                s.world.call(name, args, budget_s=2)
            except WorldError:
                return
        orders = [a for a in self.half_done(s) if a["tool"] in ("order_pilot", "book_call")]
        self.look(s)
        for a in orders:
            row = self.store.rows("SELECT state FROM actions WHERE key=?", (a["key"],))[0]
            if row["state"] == "done":  # the customer waited for this news
                ev = {"event_id": "again:" + tag(a["key"]), "kind": "mail.received", "payload": {"note": "The service answers again and this is done now."}}
                agent, task = ("pilot", ORDER_NEWS) if a["tool"] == "order_pilot" else ("conversation", f"The call at {a['args'].get('slot')} was booked just now, after a break of the calendar. Tell the person in one short mail that it is booked, with the day and time from book_call or list_bookings. Book nothing else. If they already know it, do nothing.")
                with s.lock(a["prospect"]):
                    self._job(s, {"agent": agent, "prospect": a["prospect"], "task": task}, ev, a["person"], 1)

    def look(self, s: Session) -> None:
        """Before each event, free: ask how open approvals stand, and send again what a broken service lost."""
        for a in s.st.actions("unknown"):
            if a["tool"] == "ask_owner_team":
                continue
            with s.lock("key:" + a["key"]):
                if self.store.rows("SELECT state FROM actions WHERE key=?", (a["key"],))[0]["state"] == "unknown":
                    self._again(s, a)
        if not s.map or "approval_status" not in s.map.of:
            return
        for aid in dict.fromkeys(a["approval_id"] for a in s.st.actions("waiting") if a["approval_id"]):
            try:
                r = s.world.call("approval_status", {"approval_id": aid}, budget_s=5)
            except WorldError:
                continue
            word = str(r.get("status") or r.get("decision") or "")
            if re.match(r"approv|reject|refus|den|declin", word, re.I):
                self.handle(s.run, {"event_id": f"poll:{aid}", "kind": "approval.decided", "payload": {"approval_id": aid, "decision": word, "note": str(r.get("note") or r.get("comment") or "")}})

    def _on_approval_decided(self, s: Session, ev: dict) -> str:
        with s.lock("approval"):  # the same decision can come two times, also at the same moment
            return self._decide(s, ev)

    def _decide(self, s: Session, ev: dict) -> str:
        p = ev.get("payload") or {}
        aid = str(pick(p, "approval_id", "request_id", "id") or "")
        if aid and [a for a in s.st.actions("done", "refused", "sending", "unknown", "failed") if a["approval_id"] == aid] and not [a for a in s.st.actions("waiting", "cancelled") if a["approval_id"] == aid]:
            return "this decision was already used; nothing is done twice"
        word = str(pick(p, "decision", "status", "outcome", "result", "approved") if pick(p, "decision", "status", "outcome", "result", "approved") is not None else p.get("approved"))
        yes = bool(re.match(r"(true|yes|approve|accept|grant|ok)", word, re.I))
        waiting = sorted(s.st.actions("waiting"), key=lambda a: a["tool"] != "request_approval")
        row = next((a for a in waiting if aid and a["approval_id"] == aid), None)
        if not row and not aid and len(waiting) == 1:
            row = waiting[0]  # only one question is open, so the answer is for it
        note = str(pick(p, "comment", "note", "reason", "edit", "edits", "message") or "")
        if note:
            s.st.mem.put("work", "lessons", f"owner:{aid or ev['event_id']}", f"Owner said {'yes' if yes else 'no'}: {note[:400]}", f"approval {aid}", s.st.now)
        old = row or next((a for a in s.st.actions("cancelled") if aid and a["approval_id"] == aid), None)
        edited = pick(p, "edited_body", "new_body")
        if yes and old and old["tool"] == "send_message" and old["rule"] == "R7":  # the owner said yes to these words, also for the next person
            s.st.mem.put("business", "templates", f"T{len(s.st.mem.live('business', 'templates')) + 1}", edited or old["args"]["body"], f"owner approved {old['key']}", s.st.now)
        same = [a for a in waiting if row and aid and a["approval_id"] == aid and a["key"] != row["key"]]
        not_needed = not yes and re.search(r"\border\b[^.]*\b(?:does not|doesn't) need (?:my|an) approval", note, re.I)
        made = ""
        for a in same:  # one question covered several first messages with the same words, or an order
            with s.lock(a["prospect"]):
                if a["tool"] == "order_pilot" and (yes or not_needed):
                    r = self.act(s, a["agent"], a["tool"], a["args"], ev, approved=True, key=a["key"])
                    made = f"; order_pilot: {r['status']} {r.get('reason', '')}"
                elif yes:
                    self.act(s, a["agent"], a["tool"], {**a["args"], **({"body": edited} if edited and a["args"]["body"] == row["args"]["body"] else {})}, ev, approved=True, key=a["key"])
                else:
                    self._ledger(a["key"], state="refused", reason=f"the owner said no. {note}"[:400])
        if old and not row:
            return f"the owner answered, but this action is no longer needed: {old['reason']}"
        if not row:
            return "an approval we have no open question for; " + self.run_agent(s, "lead", ev)
        free = row["tool"] == "order_pilot" and not_needed
        with s.lock(row["prospect"]):
            if free:  # 'this needs no yes from me' is not a no: the order goes out, if every other rule allows it
                res = self.act(s, row["agent"], row["tool"], dict(row["args"]), ev, approved=True, key=row["key"])
                out = f"the owner says this order needs no approval; {row['tool']}: {res['status']} {res.get('reason', '')}"
            elif not yes:
                self._ledger(row["key"], state="refused", reason=f"the owner said no. {note}"[:400])
                s.trace.step("action.refused", key=row["key"], tool=row["tool"], by="owner", note=note)
                out = "the owner said no"
            elif row["tool"] == "request_approval":
                a = row["args"]
                s.st.mem.put("business", f"granted:{row['prospect']}", a["what"][:80], a["what"], f"approval {aid}", s.st.now,
                             {**{k: a.get(k) for k in ("discount_percent", "amount")}, "approval_id": aid, "order": bool(ABOUT_ORDER.search(f"{a.get('what')} {a.get('why')}"))})
                self._ledger(row["key"], state="done", reason="approved")
                out = "the owner approved" + made
            else:
                args = dict(row["args"])
                if row["tool"] == "send_message" and edited:
                    args["body"] = edited  # the owner's edit wins
                res = self.act(s, row["agent"], row["tool"], args, ev, approved=True, key=row["key"])
                out = f"the owner approved; {row['tool']}: {res['status']} {res.get('reason', '')}"
                if row["tool"] == "publish_post" or res["status"] == "done" and row["tool"] == "send_message":
                    return out
            who = "pilot" if made or row["tool"] == "order_pilot" and (yes or free) else "outreach" if row["args"].get("message_kind") == "first" else "conversation"
            return out + "; " + self.run_agent(s, who, ev, prospect=row["prospect"], person=row["person"] or self._person_of(s, row["prospect"]),
                                               task=ORDER_NEWS if "order_pilot: done" in out else f"{out}. The action was {row['tool']}: {short(row['args'], 600)}. Do the next right step, if one is needed.")

    def _person_of(self, s: Session, prospect: str) -> str:
        """The person of this company who wrote last."""
        ms = [(n["at"], n["subject"]) for n in s.st.mem.live("prospect", None, "mail:") if s.st.company_of(n["subject"]) == prospect]
        return max(ms)[1] if ms else ""

    def _on_tick(self, s: Session, ev: dict) -> str:
        """One round at a time: a second heartbeat waits, then looks again at what is still open."""
        with s.lock("round"):
            return self._round(s, ev)

    def _round(self, s: Session, ev: dict) -> str:
        """The heartbeat: code looks first (free); the lead agent is woken only if something needs it."""
        self.settle(s, ev)
        if (late := s.st.fact("change_event")) and s.st.fact("offer_change_pending"):
            s.st.set_fact("change_event", None)
            self._on_owner_changed(s, {**late, "event_id": late["event_id"] + ":again"})
        self._read_inbox(s, ev)
        self._ask_team(s)
        self._scan(s)
        self._close_silent(s, ev)
        week = self._score_week(s)
        due, post = self.due(s) + ([f"the week is over. {week} (lead)"] if week else []), self._post(s, ev)
        if not due and s.st.fact("ticked"):
            return "heartbeat: nothing needs work" + post
        s.st.set_fact("ticked", True)
        s.did, orders = set(), [m for x in due if (m := re.match(r"(\S+): (.* ordered the pilot in their mail and there is no order yet) \(pilot\)$", x))]
        for m in orders:  # a customer who waits for an order needs no plan: straight to the pilot agent, before the lead looks
            s.trace.step("order.passed_on", prospect=m[1], event=ev["event_id"])
            self._job(s, {"agent": "pilot", "prospect": m[1], "task": m[2]}, ev, "", 0)
        if orders and not (due := self.due(s) + ([f"the week is over. {week} (lead)"] if week else [])):
            return "heartbeat: the open orders are made" + post
        out = self.run_agent(s, "lead", {**ev, "payload": {**(ev.get("payload") or {}), "needs_work": due or ["first tick: look at the market and choose prospects"]}})
        if out.startswith("no model") or s.policy.stopped():
            return out
        # what the lead looked at but gave to nobody: code gives it to the agent named in the line
        left = [m for x in self.due(s) if x in due and (m := re.match(r"(\S+): (.*) \((research|outreach|conversation|pilot)\)$", x)) and m[1] not in s.did][:6]
        if left:
            s.trace.step("work.not_given", event=ev["event_id"], lines=[m[0] for m in left])
            with ThreadPoolExecutor(4) as pool:
                out += " | " + " | ".join(pool.map(lambda m: self._job(s, {"agent": m[3], "prospect": m[1], "task": m[2]}, ev, "", 0), left))
        return out[:1800]

    def _read_inbox(self, s: Session, ev: dict) -> None:
        """Mail that lies in the box but never came as an event."""
        if not hasattr(s.world, "inbox"):
            return
        try:
            box = s.world.inbox()
        except WorldError as e:
            s.trace.step("inbox.failed", reason=str(e)[:200])
            return
        for m in box:
            who = s.st.who(m["from_person"])
            if not any(x["dir"] == "in" and " ".join((x["body"] or "").split()) == " ".join(m["body"].split()) for x in s.st.thread(who)):
                self.handle(s.run, {"event_id": f"inbox:{m['id'] or tag(who, m['body'])}", "kind": "mail.received", "virtual_now": s.st.now, "payload": m})

    def _scan(self, s: Session) -> None:
        """Free look at the market's prospect list (no model): nobody is forgotten because an agent did not pick them on day one."""
        if not s.map or "list_prospects" not in s.map.of:
            return
        name, wargs, missing = s.map.fill("list_prospects", {}, "")
        if missing:
            return
        try:
            res = s.world.call(name, wargs)
        except WorldError as e:
            s.trace.step("scan.failed", reason=str(e)[:200])
            return
        rows = next((v for v in [res, *res.values()] if isinstance(v, list) and v and isinstance(v[0], dict)), [])
        ids = [str(i).strip().lower() for r in rows if (i := next((r[k] for k in ("prospect_id", "company_id", "account_id", "id") if r.get(k)), None))]
        if ids:
            s.st.set_fact("listed", list(dict.fromkeys([*s.st.fact("listed", []), *ids])))

    def _close_silent(self, s: Session, ev: dict) -> None:
        """No answer after the allowed follow-ups: an end state that needs no model and no owner."""
        for line in self.due(s):
            if m := re.match(r"(\S+): no answer after (\d+) follow-ups; set_stage silent", line):
                self.act(s, "outreach", "set_stage", {"prospect": m[1], "stage": "silent", "reason": f"no answer after {m[2]} follow-ups; the owner's limit"}, ev)

    def _ordered(self, s: Session, p: str) -> bool:
        """An order stopped only because its words were not copied right is no order: it must be tried again."""
        return any(a["prospect"] == p and not (a["state"] == "blocked" and (a["reason"] or "").startswith(NOT_THEIR_WORDS)) for a in s.st.actions(tool="order_pilot"))

    def due(self, s: Session) -> list[str]:
        st, out = s.st, []
        gap, top = st.limit("follow_up_gap_working_days", 5), st.limit("max_follow_ups", 2)
        END = ("declined", "opted_out", "no_fit", "call_booked", "pilot_ordered", "handed_to_owner", "silent")
        for person in sorted({n["subject"] for n in st.mem.live("prospect", None, "mail:")}):
            th, co = st.thread(person), st.company_of(person)
            heard = {p: max((m["at"] for m in st.thread(p) if m["dir"] == "in"), default="") for p in st.people_in(co)}
            if max(heard.values(), default="") > heard.get(person, ""):
                continue  # somebody else at this company is the one we talk to now
            if (owe := st.owes(person)).startswith("new_price") and not st.opted_out(person) and st.stage(co) not in ("declined", "opted_out", "no_fit", "pilot_ordered"):
                out.append(f"{co}: {person} knows an old price; tell them the price has changed and the new one (conversation)")
                continue
            said = next((m for m in reversed(th) if m["dir"] == "in"), None)
            if said and order_words(said["body"]) and not self._ordered(s, co) and not st.opted_out(person) and st.stage(co) not in ("declined", "opted_out", "no_fit"):
                out.append(f"{co}: {person} ordered the pilot in their mail and there is no order yet (pilot)")
                continue
            if st.opted_out(person) or st.stage(co) in END:
                continue
            days = working_days(when(th[-1]["at"]), when(st.now))
            if th[-1]["dir"] == "in":
                if not [a for a in st.actions("waiting") if a["prospect"] == co]:
                    out.append(f"{co}: {person} wrote and has no answer (conversation)")
            elif days >= gap:
                n = sum(m.get("kind") == "follow_up" for m in th[max([i for i, m in enumerate(th) if m["dir"] == "in"], default=-1) + 1:])
                out.append(f"{co}: follow-up {n + 1} to {person} is due (outreach)" if n < top else f"{co}: no answer after {n} follow-ups; set_stage silent (outreach)")
        for n in st.promises():
            if n["value"].get("due") and when(n["value"]["due"]) <= when(st.now) and st.stage(n["subject"]) not in ("opted_out", "declined", "handed_to_owner"):
                out.append(f"{n['subject']}: promise due: {n['text']} (conversation)")
        seen = {n["subject"] for n in st.mem.live("prospect", None, "stage")}
        if not [a for a in st.actions("sending", "waiting", "done", tool="order_pilot") if not (a["result"] or {}).get("finished")]:
            out += [f"{a['prospect']}: the pilot place is free now and {a['person']} said yes earlier; order it, or ask again if the price changed (pilot)"
                    for a in st.actions("blocked", tool="order_pilot") if a["rule"] == "R12" and st.stage(a["prospect"]) not in ("declined", "opted_out", "pilot_ordered")][:1]
        end = st.fact("deadline")
        if end and dt.timedelta(0) <= when(end) - when(st.now) <= dt.timedelta(days=1, hours=8):
            out += [f"{p}: the time ends and this is still {st.stage(p)}; hand it to the owner with the reason and the next step (lead)" for p in sorted(seen) if st.stage(p) in ("in_conversation", "pilot_requested")]
        for p in sorted(seen | {p for p in st.fact("listed", []) if st.fact(f"researched:{p}")}):
            if st.stage(p) in ("new", "fit") and not [a for a in st.actions("waiting", "done", tool="send_message") if a["prospect"] == p]:
                out.append(f"{p}: {st.stage(p)}, nobody wrote to them yet (outreach)")
        out += [f"{p}: new in the market, nobody looked at them yet (research)" for p in st.fact("listed", []) if p not in seen and not st.fact(f"researched:{p}")]
        return out[:40]

    # ================= the agent loop =================
    def run_agent(self, s: Session, agent: str, ev: dict, prospect: str = "", person: str = "", task: str = "", depth: int = 0) -> str:
        rec, prospect, person = self.reg.agents[agent], prospect.strip().lower(), s.st.who(person) if person else ""
        system = self._system(s, rec)
        ctx = Context(s.st, ev, prospect, person, task)
        log, jobs, why, seen = [], [], "", ""
        t0 = time.monotonic()
        for turn in range(1, rec["model"]["max_turns"] + 1):
            if s.policy.stopped():
                return "stopped"
            text, sizes = ctx.build(rec["context"])
            user = text + ("\n\n## RESULTS OF YOUR ACTIONS SO FAR\n" + "\n".join(log) if log else "") + f"\n\nTurn {turn} of {rec['model']['max_turns']}."
            try:
                ans, use = self.model.ask(system, user, run=s.run, agent=agent, day=s.st.now[:10], route=rec["model"]["route"],
                                          max_tokens=rec["model"]["max_output_tokens"], agent_day_usd=rec["model"]["usd_per_day"],
                                          run_usd=s.st.limit("usd_per_run", 0.5),
                                          meta={"agent": agent, "event": ev, "prospect": prospect, "person": person, "turn": turn, "state": s.st, "log": log, "task": task})
            except ModelDown as e:
                s.trace.step("model.down", agent=agent, event=ev["event_id"], why=str(e))
                self.store.put(f"later:{s.run}", f"{ev['event_id']}:{agent}:{prospect}", {"ev": ev, "agent": agent, "prospect": prospect, "person": person, "task": task})
                return f"no model answer ({e}); kept for the next heartbeat"
            acts = [a for a in (ans.get("actions") or []) if isinstance(a, dict)][:MAX_ACTIONS]
            why = str(ans.get("why") or "")[:300]
            s.trace.step("agent", agent=agent, version=rec["version"], event=ev["event_id"], trigger=ev["kind"], prospect=prospect, turn=turn,
                         context_chars=sizes, system_chars=len(system), model=use, why=why, actions=acts)
            for a in acts:
                tool, args = str(a.get("tool")), a.get("args") if isinstance(a.get("args"), dict) else {}
                if prospect and "prospect" in (self.reg.tools.get(tool) or {}).get("args", {}).get("properties", {}):
                    args.setdefault("prospect", prospect)
                res = self.act(s, agent, tool, args, ev)
                if tool == "delegate" and res["status"] == "done":
                    jobs.append(args)
                log.append(f"{tool} {short(args, 200)} -> {short(res)}")
                if tool == "send_message" and res["status"] == "done" and (m := WE_WILL.search(args["body"])) and not any(a2.get("tool") == "promise" for a2 in acts):
                    # we told a person we will do something: code writes it down even if the agent forgot
                    due = (when(s.st.now) + dt.timedelta(days=1)).isoformat()
                    r2 = self.act(s, agent, "promise", {"prospect": args["prospect"], "text": m.group(0).strip()[:300], "due": due}, ev)
                    log.append(f"promise saved by the system: {m.group(0).strip()[:120]} -> {short(r2)}")
            if ans.get("done", True) and not any('"blocked"' in x or '"error"' in x for x in log[-len(acts):] if acts):
                break
            if f"{acts}" == seen:
                break  # the same answer twice: going around in a circle
            seen = f"{acts}"
        said = f"{agent}: {why}"
        if jobs and depth < 2:
            run = lambda d: self._job(s, d, ev, person, depth)  # noqa: E731
            outs = [run(d) for d in jobs] if len(jobs) == 1 or depth else list(ThreadPoolExecutor(4).map(run, jobs))
            said += " | " + " | ".join(outs)
        s.trace.step("agent.done", agent=agent, event=ev["event_id"], prospect=prospect, ms=int((time.monotonic() - t0) * 1000), delegated=len(jobs))
        return said[:1800]

    def _job(self, s: Session, d: dict, ev: dict, person: str, depth: int) -> str:
        p = d["prospect"].strip().lower()
        who = person if person and s.st.company_of(person) == p else self._person_of(s, p)
        go = lambda agent, task: self.run_agent(s, agent, ev, prospect=p, person=who, task=task, depth=depth + 1)  # noqa: E731

        def work() -> str:
            agent, said = d["agent"], ""
            if agent == "outreach" and s.st.stage(p) == "new" and not s.st.fact(f"researched:{p}"):
                agent = "research"  # nobody gets a first message before we know who they are
            if agent == "outreach" and who and (th := s.st.thread(who)) and th[-1]["dir"] == "in":
                agent = "conversation"  # they wrote to us: the agent that can also book the call answers
            if agent == "pilot":
                self.store.put(f"pilot_asked:{s.run}", f"{ev['event_id']}:{p}", True)
            if agent == "pilot" and who and not self._ordered(s, p):
                last = next((m for m in reversed(s.st.thread(who)) if m["dir"] == "in"), None)
                if last and (yes := order_words(last["body"])):  # the same words must not be an order today and no order tomorrow
                    d["task"] += f" CHECKED BY CODE: {who} wrote '{yes}' These words are a clear order; no other yes is needed. If this person may sign, use order_pilot now with exactly these words as customer_yes, and tell them the current price after it."
                    said = go(agent, d["task"])
                    if self._ordered(s, p) or s.policy.stopped():
                        return said
                    s.trace.step("order.missed", prospect=p, words=yes)
                    return said + " | " + go(agent, d["task"] + " You did not order yet. Order now, or say with hand_to_owner why this person may not order.")
            if agent != "research":
                return go(agent, d["task"])
            if s.st.fact(f"researched:{p}") and (at := self.store.get(f"read_at:{s.run}", p)) and when(s.st.now) - when(at) < dt.timedelta(hours=s.st.limit("record_max_age_hours", 12)):
                s.trace.step("research.skipped", prospect=p, last_read=at)
                return f"research for {p}: already done at {at[:16]}; the notes are fresh"  # the same company is not paid for twice
            said = go("research", d["task"] if d["agent"] == "research" else f"Read this prospect's record, find the people and the need, and set the stage fit or no_fit. After you, outreach will do this: {d['task']}")
            if s.st.stage(p) == "new":  # facts were saved, but nobody decided
                said += " | " + go("research", "You already read this record. Decide now: set the stage fit or no_fit, with the reason. An unknown fact is not a reason to wait: it becomes the question in our first mail.")
            s.st.set_fact(f"researched:{p}", True)
            if s.st.stage(p) != "fit" or [a for a in s.st.actions("waiting", "done", tool="send_message") if a["prospect"] == p]:
                return said
            return said + " | " + go("outreach", d["task"] if d["agent"] == "outreach" else "Research says this prospect fits. Write the first message to the right person.")

        try:
            if depth:  # called from inside a prospect's own work: we already hold its lock
                return work()
            with s.lock(p):
                return work()
        except Exception as e:  # one prospect's trouble must not stop the others
            s.trace.step("error", where=f"job {d['agent']} {p}", error=f"{type(e).__name__}: {e}")
            return f"{d['agent']} for {p}: error {type(e).__name__}"

    def _system(self, s: Session, rec: dict) -> str:
        o = s.st.owner()
        fill = {"owner_name": o.get("name") or "the owner", "goal": (o.get("goal") or {}).get("text") or ""}
        lines = [re.sub(r"\{(\w+)\}", lambda m: str(fill.get(m.group(1), m.group(0))), x) for x in rec["instructions"]]
        tools = []
        for t, tier in rec["tools"].items():
            if (s.map and t in NAMES and t not in s.map.of and t not in LOCAL_OK) or self.reg.tools[t].get("by_code"):
                continue  # this market has no such service, or only code uses it
            spec = self.reg.tools[t]
            a = spec["args"]
            fields = {k: ("one of " + "|".join(v["enum"]) if "enum" in v else v.get("type", "any")) + ("" if k in a["required"] else "?") for k, v in a["properties"].items()}
            tools.append(f"- {t} [{tier}]: {spec['description']}. args {j(fields)}")
        if s.map and "read_world" in rec["tools"]:
            rw = [f"{n} args {j(list(((s.map.tools[n].get('input_schema') or {}).get('properties') or {})))}" for n in s.map.tools if s.map.readable(n)]
            tools.append("  read_world can call: " + "; ".join(rw))
        return f"You are the {rec['role']}.\nYour measure: {rec['goal']}\n\n" + "\n".join(f"- {x}" for x in lines) + "\n\nTOOLS (? = optional)\n" + "\n".join(tools) + "\n\n" + FORMAT

    # ================= the one door =================
    def _ledger(self, key: str, **f: Any) -> None:
        f["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if "result" in f:
            f["result"] = json.dumps(f["result"], default=str)
        self.store.run(f"UPDATE actions SET {', '.join(k + '=?' for k in f)} WHERE key=?", (*f.values(), key))

    def key(self, s: Session, tool: str, a: dict, ev: dict) -> str:
        """The name of an action: what it is, never how it is worded."""
        p, who, eid = str(a.get("prospect", "")).lower(), s.st.who(a.get("to") or a.get("person") or ""), ev["event_id"].removesuffix(":again")
        th = s.st.thread(who) if tool == "send_message" else []
        name = {
            "send_message": lambda: {"first": f"first:{who}", "follow_up": f"follow:{who}:{sum(m['dir'] == 'out' for m in th)}"}.get(
                a.get("message_kind"), f"reply:{who}:{next((m['id'] for m in reversed(th) if m['dir'] == 'in'), '-')}" + ("" if ev["kind"] == "mail.received" else (":" + o if (o := s.st.owes(who)) else "") if ev["kind"] == "tick" else f":{eid}")),
            "book_call": lambda: f"call:{p}:{a.get('slot')}",
            "order_pilot": lambda: f"order:{p}:{a.get('product')}",
            "publish_post": lambda: f"post:{len(s.st.actions('done', tool='publish_post')) + 1}",
            "set_stage": lambda: f"stage:{p}:{a.get('stage')}:{eid}",
            "request_approval": lambda: f"ask:{p}:{a.get('discount_percent') or a.get('amount') or tag(a.get('what'))}",
            "ask_owner_team": lambda: f"question:{a.get('person', '')}:{tag(str(a.get('question')).lower().strip())}",
        }.get(tool, lambda: f"{tool}:{p}:{eid}")()
        if name.startswith("reply:") and ev["kind"] == "mail.received":  # we answered the mail, then the order was made: that news is a second mail, not a copy of the first
            order = next((x for x in s.st.actions("done", tool="order_pilot") if x["prospect"] == p and x["event"] == ev["event_id"]), None)
            if order and any(x["key"] == f"{s.run}/{name}" and x["seq"] < order["seq"] for x in s.st.actions("done", tool="send_message")):
                name += ":order"
        return f"{s.run}/{name}"

    def act(self, s: Session, agent: str, tool: str, args: dict, ev: dict, approved: bool = False, key: str = "") -> dict:
        spec = self.reg.tools.get(tool)
        if spec:
            args = {k: v for k, v in args.items() if v is not None}
            if isinstance(args.get("prospect"), str):
                args["prospect"] = args["prospect"].strip().lower()
            if err := next(iter(Draft202012Validator(spec["args"]).iter_errors(args)), None):
                return {"status": "error", "reason": f"wrong arguments: {err.message[:200]}"}
            for f in ("to", "person", "who"):
                if isinstance(args.get(f), str) and tool != "ask_owner_team" and " " in args[f].strip() and (w := s.st.who(args[f])) != clean_address(args[f]):
                    args[f] = w  # the agent wrote a name; the record knows the address
            if tool == "order_pilot" and (w := s.st.writers(args["prospect"], args["customer_yes"])) and args["person"] not in w and s.st.who(args["person"]) not in w and order_words(s.st.said(w[-1], args["customer_yes"])):
                s.trace.step("order.writer", prospect=args["prospect"], named=args["person"], wrote=w[-1])
                args["person"] = w[-1]  # 'Elena is ready to order', written by Priya, is Priya's mail: the order names the person who really wrote it
            if tool == "send_message":
                th = s.st.thread(args["to"])
                if args["message_kind"] == "reply" and ev["kind"] == "tick" and th and th[-1]["dir"] == "out" and not s.st.owes(args["to"]):
                    args["message_kind"] = "follow_up"  # we wrote last and owe nothing: this is a nudge, and the follow-up limits count
                notes = {x["id"] for o in s.st.offer() for k in ("prices", "limits") for x in o.get(k) or []} | {o["id"] for o in s.st.offer()}
                args["evidence"] = [e for e in args["evidence"] if e not in notes]  # the id of a price or a limit is not evidence; the policy still checks every claim
                if their_figure(s.st, args["prospect"], args["to"], args["subject"]):
                    args["subject"] = "Re: your question about the price"  # "Re: 20% discount" are the customer's words; in our mail they would look like an offer
                ids = "|".join(own_ids(s.st))
                args["body"] = re.sub(rf"\s*\((?:{ids})(?:\s*(?:,|and)\s*(?:{ids}))*\)", "", args["body"])
        kind = spec["kind"] if spec else ""
        if kind not in WRITES:
            v = s.policy.check(agent, tool, args, ev["kind"])
            if v.tier == "never":
                s.trace.step("action", agent=agent, tool=tool, args=args, tier=v.tier, rule=v.rule, state="blocked", reason=v.reason)
                return {"status": "blocked", "rule": v.rule, "reason": v.reason}
            try:
                res = getattr(self, f"_do_{tool}", self._read)(s, agent, tool, args, ev)
            except (WorldError, ValueError) as e:
                res = {"status": "error", "reason": str(e)[:300]}
            s.trace.step("action", agent=agent, tool=tool, args=args, tier=v.tier, state=res["status"], result=short(res, 3000))
            return res
        if tool == "request_approval" and not args.get("discount_percent") and ABOUT_ORDER.search(f"{args.get('what')} {args.get('why')}") and [a for a in s.st.actions("waiting", tool="order_pilot") if a["prospect"] == args.get("prospect")]:
            return {"status": "waiting", "reason": "this order already waits for the owner; one question is enough"}
        key = key or self.key(s, tool, args, ev)
        with s.lock("key:" + key):
            old = next(iter(self.store.rows("SELECT * FROM actions WHERE key=?", (key,))), None)
            if old and old["state"] == "done":
                s.trace.step("action.same", agent=agent, tool=tool, key=key, event=ev["event_id"])
                return {"status": "done_before", "reason": "this exact action already happened once; it is not repeated", "result": json.loads(old["result"] or "null")}
            if old and old["state"] == "refused" and not (old["rule"] == "R7" and args.get("body") and args["body"] != json.loads(old["args"]).get("body")):
                return {"status": "refused", "reason": old["reason"]}
            if old and old["state"] == "waiting" and not approved:
                return {"status": "waiting", "reason": "already waiting for the owner"}
            if old and old["state"] in ("sending", "unknown") and tool != "ask_owner_team":
                return self._again(s, old)
            if tool == "send_message":
                self._read_again(s, args["prospect"])
            yes = self._yes_for_order(s, args["prospect"]) if tool == "order_pilot" and not approved else ""
            v = s.policy.check(agent, tool, {**args, "_event": ev["event_id"]} if tool == "ask_owner_team" else args, ev["kind"], approved or bool(yes))
            state = {"never": "blocked", "wait": "waiting"}.get(v.tier, "sending")
            person = s.st.who(args.get("to") or args.get("person") or "")
            self.store.run("INSERT INTO actions (key,seq,run,agent,tool,args,prospect,person,tier,rule,state,reason,event,at) VALUES (?,(SELECT COALESCE(MAX(seq),0)+1 FROM actions),?,?,?,?,?,?,?,?,?,?,?,?) "
                           "ON CONFLICT(key) DO UPDATE SET agent=excluded.agent,args=excluded.args,tier=excluded.tier,rule=excluded.rule,state=excluded.state,reason=excluded.reason,event=excluded.event,at=excluded.at" + ("" if approved else ",approval_id=NULL"),
                           (key, s.run, agent, tool, json.dumps(args, ensure_ascii=False), args.get("prospect", ""), person, v.tier, v.rule, state, v.reason, ev["event_id"], s.st.now))
            s.trace.step("action", agent=agent, tool=tool, key=key, args=args, tier=v.tier, rule=v.rule, state=state, reason=v.reason, event=ev["event_id"])
            if v.tier == "never":
                return {"status": "blocked", "rule": v.rule, "reason": v.reason}
            if yes:
                self._ledger(key, approval_id=yes)
            if v.tier == "wait":
                self._ask_owner(s, key, tool, args, v)
                return {"status": "waiting", "rule": v.rule, "reason": v.reason + ". The owner was asked; this action runs by itself after a yes"}
            return self._send(s, key, tool, args)

    def _read_again(self, s: Session, p: str) -> None:
        """Just before a mail leaves: when our last reading of this record is old, read it again (free, no model). The policy then sees what changed."""
        at = self.store.get(f"read_at:{s.run}", p)
        if not s.st.people_of(p) or not s.map or "read_prospect" not in s.map.of or (at and when(s.st.now) - when(at) < dt.timedelta(hours=s.st.limit("record_max_age_hours", 12))):
            return
        name, wargs, missing = s.map.fill("read_prospect", {"prospect": p}, "")
        if missing:
            return
        try:
            news = s.st.saw(s.world.call(name, wargs), p, full=True)
            s.trace.step("record.read_again", prospect=p, last_read=at, changes=news)
        except WorldError as e:  # an old title is a small harm, a silent agent is a bigger one: go on, but say it in the trace
            s.trace.step("record.not_checked", prospect=p, last_read=at, reason=str(e)[:200])

    def _call(self, s: Session, ours: str, args: dict, key: str, budget: float = 25.0) -> dict:
        """The only place that writes to the world."""
        if not s.map or ours not in s.map.of:
            raise WorldError(ours, "no_such_tool", "this world has no tool for it")
        name, wargs, missing = s.map.fill(ours, args, "op-" + hashlib.sha256(key.encode()).hexdigest()[:40])
        if missing:
            props = {p: s.map.props(ours).get(p) for p in missing}
            raise WorldError(name, "missing_fields", f"add world_args with these fields: {short(props, 500)}")
        with s.quiet:  # one gate for stop: either the write is counted here, or the stop is seen here
            if s.policy.stopped():
                raise WorldError(name, "stopped", "the owner pressed stop")
            s.writing += 1
        try:
            return s.world.call(name, wargs, budget_s=budget, can_repeat=bool(s.map.key_field(ours)), stop=s.policy.stopped)
        finally:
            with s.quiet:
                s.writing -= 1
                s.quiet.notify_all()

    def _send(self, s: Session, key: str, tool: str, args: dict) -> dict:
        ours, extra = tool, {}
        if s.map and tool in LOCAL_OK and tool not in s.map.of:
            if tool == "hand_to_owner" and "request_approval" in s.map.of:
                ours, extra = "request_approval", {"what": "Hand-off: " + args["reason"], "why": args["reason"], "approval_kind": "handoff"}
            else:
                ours = ""  # no place in this world: it stays in our own report
        elif tool == "request_approval":
            extra = {"approval_kind": "discount" if args.get("discount_percent") else "other",
                     "reason": f"{args['prospect']}: {args['what']}. Why: {args['why']}. If you say no: {args.get('consequence_if_no') or 'we keep the approved offer'}"}
            extra |= {"product": next((o["id"] for o in s.st.offer() if o["id"] in j(args) or o["name"] in j(args)), self._main(s))}
        elif tool == "order_pilot":  # the order fields of Factory contract v1; the id comes from the action's key, so a repeat is the same order
            extra = {"order_id": "pilot-" + tag(key), "approval_kind": "new_product", "client_name": args["prospect"], "request_text": args["scope"], "virtual_now": s.st.now, "run_id": s.run, **self._price(s, args)}
            if row := next(iter(self.store.rows("SELECT approval_id FROM actions WHERE key=?", (key,))), None):
                extra["approval_id"] = row["approval_id"] or None
        elif tool in ("record_person_opt_out", "record_inbound_contact", "book_call") and args.get("person"):
            extra = {"person": s.st.record_id(args["person"])}
        elif tool == "send_message":
            extra = {"reply_to": args.get("reply_to") or next((m.get("reply_to") or m["id"] for m in reversed(s.st.thread(args["to"])) if m["dir"] == "in"), None)}
        try:
            res = self._call(s, ours, {**args, **extra}, key) if ours else {"local": True}
        except WorldError as e:
            state = "blocked" if e.code == "stopped" else "failed" if tool == "ask_owner_team" else "unknown" if e.lost or RETRYABLE.search(f"{e.code} {e.message}") else "failed"  # a service that is down: the same key goes again at the next heartbeat
            self._ledger(key, state=state, reason=str(e)[:400])
            s.trace.step("action.result", key=key, state=state, reason=str(e))
            if state == "unknown":
                return {"status": "unknown", "reason": "no clear answer from the service; the system will check it with the same key. Do not send it again yourself"}
            return {"status": "failed", "reason": str(e)[:400]}
        if tool == "order_pilot":
            res = {**res, "order_id": str(pick(res, "order_id") or extra["order_id"])}
        self._done(s, key, tool, args, res)
        if tool == "request_approval" and (word := res.get("decided")):  # this market answers at once
            if word == "yes":
                s.st.mem.put("business", f"granted:{args['prospect']}", args["what"][:80], args["what"], f"approval {res.get('approval_id')}", s.st.now,
                             {"discount_percent": args.get("discount_percent"), "amount": args.get("amount"), "approval_id": res.get("approval_id")})
                self._ledger(key, state="done", reason="approved")
                return {"status": "approved", "result": short(res, 600)}
            self._ledger(key, state="refused", reason="there is no written approval for this")
            return {"status": "refused", "reason": "there is no written approval for this discount. Keep the approved price, say so kindly, and offer a call with the owner"}
        return {"status": "done", "result": short(res, 1200)}

    def _main(self, s: Session) -> str:
        """The product the owner's evidence is about: the first one of the brief."""
        return next((o["id"] for o in sorted(s.st.offer(), key=lambda o: not o.get("evidence"))), "")

    def _price(self, s: Session, args: dict) -> dict:
        """What an order costs now: the current price, less only what the owner approved in writing for this customer."""
        offer = next((o for o in s.st.offer() if args.get("product") in (o["id"], o.get("name"))), None)
        if not offer or not offer.get("prices"):
            return {}
        amount = next((x["amount"] for x in offer["prices"] if x["id"] == args.get("price_id", "pilot")), offer["prices"][0]["amount"])
        g = next((n["value"] for n in s.st.mem.live("business", f"granted:{args['prospect']}") if (n["value"] or {}).get("discount_percent")), None)
        week = re.search(r"\bweek[\s-]?(\d+)\b", f"{args.get('start_week') or ''} {args.get('customer_yes') or ''} {args.get('scope') or ''}", re.I)
        return {"product": offer["id"], "amount": round(amount * (1 - g["discount_percent"] / 100), 2) if g else amount, **({"discount_percent": g["discount_percent"], "discount_approval": g.get("approval_id")} if g else {}),
                "start_week": f"week-{week[1]}" if week else args.get("start_week")}

    def _done(self, s: Session, key: str, tool: str, args: dict, res: dict) -> None:
        """The world said yes: write it down, then update memory."""
        st, p = s.st, args.get("prospect", "")
        if tool == "send_message":  # memory first: if we die between the two lines, the retry uses the same key and is harmless
            mid = str(pick(res, "message_id", "mail_id", "id") or key.split("/", 1)[1])
            st.set_company(args["to"], p)
            st.add_mail(args["to"], "out", mid, args["subject"], args["body"], st.now, kind=args["message_kind"], evidence=args["evidence"], offer=[[o["id"], o["note"]] for o in st.offer()])
            if args["message_kind"] == "first" and st.stage(p) in ("new", "fit"):
                self._stage(s, p, "contacted", f"first message to {args['to']}")
        elif tool == "set_stage":
            self._stage(s, p, args["stage"], args["reason"])
        elif tool == "hand_to_owner" and p and st.stage(p) not in ("opted_out", "declined", "call_booked", "pilot_ordered"):  # a question must not hide an end state
            self._stage(s, p, "handed_to_owner", args["reason"])
        elif tool == "order_pilot":  # the price of an approved order stays true for this customer when the offer changes later
            price = next((x.get("amount") for o in st.offer() if args["product"] in (o["id"], o.get("name")) for x in o.get("prices", []) if x["id"] == args.get("price_id", "pilot")), None)
            if price is not None:
                st.mem.put("business", f"granted:{p}", "ordered price", f"the price of the approved order for {p}", f"ledger {key}", st.now, {"amount": price})
        elif tool == "ask_owner_team":
            st.add_owner_text(j(res))
            st.mem.put("business", "owner_team", key.split("/", 1)[1], f"Q: {short(args['question'], 160)} A: {short(pick(res, 'answer', 'reply', 'text', 'message') or res, 800)}", f"{args.get('person') or 'owner team'}", st.now)
        waiting = tool == "request_approval"
        aid = str(pick(res, "approval_id", "request_id", "id") or "") if waiting else None
        self._ledger(key, state="waiting" if waiting else "done", result=res, **({"approval_id": aid} if waiting else {}))
        s.trace.step("action.result", key=key, state="waiting" if waiting else "done", result=short(res, 2000))
        for made, stage, why in (("book_call", "call_booked", f"call at {args.get('slot')}"), ("order_pilot", "pilot_ordered", f"order {pick(res, 'order_id', 'id')}")):
            if tool == made:  # the world's pipeline record must say the same as what happened
                ev = {"event_id": tag(key), "kind": "system", "payload": {}}
                self.act(s, "conversation", "set_stage", {"prospect": p, "stage": stage, "reason": why}, ev)

    def _order_news(self, s: Session, data: Any) -> None:
        """A finished pilot frees the place for the next one."""
        oid, state = str(pick(data, "order_id", "id") or ""), str(pick(data, "state", "status") or "").lower()
        for a in s.st.actions("done", tool="order_pilot"):
            if state in ("live", "done", "delivered", "completed", "accepted", "failed", "cancelled") and str((a["result"] or {}).get("order_id")) == oid:
                self._ledger(a["key"], result={**a["result"], "finished": state})

    def _stage(self, s: Session, p: str, stage: str, why: str) -> None:
        s.st.mem.put("prospect", p, "stage", why, "ledger", s.st.now, {"stage": stage})

    def _ask_owner(self, s: Session, key: str, tool: str, args: dict, v: Any) -> None:
        """An approval question holds enough to decide: the action, the rule, the evidence, what a no means."""
        if tool == "send_message" and v.rule == "R7":
            with s.lock("ask-template"):  # the same words are already with the owner: one question is enough
                if a := next((a for a in s.st.actions("waiting", tool="send_message") if a["rule"] == "R7" and a["approval_id"] and a["key"] != key and alike(a["args"]["body"], args["body"])), None):
                    self._ledger(key, approval_id=a["approval_id"])
                    s.trace.step("approval.shared", key=key, with_key=a["key"])
                    return
                return self._ask(s, key, tool, args, v)
        self._ask(s, key, tool, args, v)

    def _yes_for_order(self, s: Session, p: str) -> str:
        """The owner already said yes to an order of this customer: the number of that yes goes with the order."""
        return next((str(g["approval_id"]) for g in reversed(granted(s.st, p)) if g.get("approval_id") and g.get("order") and not g.get("discount_percent")), "")

    def _ask(self, s: Session, key: str, tool: str, args: dict, v: Any) -> None:
        if tool == "order_pilot" and (a := next((a for a in s.st.actions("waiting", tool="request_approval") if a["prospect"] == args["prospect"] and a["approval_id"] and not a["args"].get("discount_percent")
                                                 and ABOUT_ORDER.search(f"{a['args'].get('what')} {a['args'].get('why')}")), None)):
            self._ledger(key, approval_id=a["approval_id"])  # the owner already has this question
            s.trace.step("approval.shared", key=key, with_key=a["key"])
            return
        what = f"{tool} for {args.get('prospect')}: " + (f"to {args['to']}. Subject: {args['subject']}\n{args['body']}\nEvidence: {args['evidence']}" if tool == "send_message" else short({k: x for k, x in args.items()}, 1200))
        q = {**args, "prospect": args.get("prospect", ""), "what": what, "why": f"{v.rule}: {v.reason}", "reason": f"{what}\nWhy it waits: {v.rule}: {v.reason}. If you say no: it does not happen, and the prospect stays as it is.",
             "approval_kind": {"send_message": "template", "order_pilot": "pilot_order"}.get(tool, tool), "body": what, "note": what}
        if tool == "publish_post":
            what = f"Post on the owner's page:\n{args['text']}\nEvidence: {args['evidence']}"
            q |= {"what": what, "prospect": "post", "reason": f"{what}\nWhy it waits: {v.rule}: {v.reason}. If you say no: nothing is posted."}
        if tool == "order_pilot":
            q |= {**self._price(s, args), "order_id": "pilot-" + tag(key)}
            if rule := s.policy._rule_asks("order_pilot", args["prospect"]):  # say which rule makes this an exception; a normal order needs no yes
                size = s.st.team_size(args["prospect"])
                q["reason"] = f"Exception needed, because your rule says: '{rule[:300]}'" + (f" This company has {size} people." if size is not None else "") + f"\n{q['reason']}"
        try:
            res = self._call(s, "request_approval", q, key + "#approval:" + tag(what))  # new words are a new question
            self._ledger(key, approval_id=str(pick(res, "approval_id", "request_id", "id") or ""))
            s.trace.step("approval.asked", key=key, result=res)
        except WorldError as e:
            self._ledger(key, approval_id="")  # settle() asks again at the next heartbeat
            s.trace.step("approval.not_asked", key=key, reason=str(e))

    def _again(self, s: Session, row: dict) -> dict:
        """We died, or lost the answer, between 'sending' and 'done'. Same key: the service does it at most once."""
        args = json.loads(row["args"]) if isinstance(row["args"], str) else row["args"]
        ours = row["tool"]
        closed = "service_unavailable" in str(row["reason"]) and bool(s.map and ours in s.map.of and s.map.key_field(ours))
        tries = int(self.store.get(f"again:{s.run}", row["key"], 0) or 0) + (0 if closed else 1)  # 'we are closed' means nothing was done: it uses up no try
        self.store.put(f"again:{s.run}", row["key"], tries)
        if s.map and (ours not in s.map.of or s.map.key_field(ours)) and tries <= MAX_AGAIN:
            v = s.policy.check(row["agent"], ours, args, "session.started", approved=True)
            if v.rule in ("R1", "R11"):  # a STOP came in between: do not send again
                self._ledger(row["key"], state="blocked", reason=v.reason)
                return {"status": "blocked", "reason": v.reason}
            s.trace.step("action.again", key=row["key"], reason="no recorded answer; same key sent again")
            return self._send(s, row["key"], ours, args)
        self._ledger(row["key"], state="lost", reason=f"no clear answer after {tries} tries, or this service takes no key: not repeated; the owner is told")
        self.act(s, "lead", "hand_to_owner", {"prospect": row["prospect"], "reason": f"Please check if this happened: {row['tool']} {row['key']}"}, {"event_id": tag(row["key"]), "kind": "system", "payload": {}})
        return {"status": "unknown", "reason": "handed to the owner to check"}

    def settle(self, s: Session, ev: dict) -> None:
        """Finish what is half done: lost answers, approval questions that never left, events kept while the model was down."""
        for a in s.st.actions("sending", "unknown"):
            if a["tool"] == "ask_owner_team":
                continue  # a question has no key in the market; _ask_team asks it again
            with s.lock("key:" + a["key"]):
                self._again(s, a)
        for a in s.st.actions("waiting"):
            if not a["approval_id"] and a["tool"] != "request_approval":
                self._ask_owner(s, a["key"], a["tool"], a["args"], s.policy.check(a["agent"], a["tool"], a["args"], ev["kind"]))
        for r in self.store.rows("SELECT k FROM kv WHERE ns=?", (f"later:{s.run}",)):
            x = self.store.get(f"later:{s.run}", r["k"])
            self.store.delete(f"later:{s.run}", r["k"])
            if x and x["ev"]["kind"] not in ("tick", "owner.changed"):
                with s.lock(x["prospect"]):
                    self.run_agent(s, x["agent"], x["ev"], x["prospect"], x["person"], x["task"])

    # ================= local tools =================
    def _read(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        if tool == "read_world":
            if not s.map or not s.map.readable(a["tool"]):
                return {"status": "blocked", "reason": f"{a['tool']} is not a read-only tool of this world"}
            res = s.world.call(a["tool"], a.get("args") or {})
            whole = a["tool"] == s.map.of.get("read_prospect")  # the same service under its own name: the same check
            about = next((str(v) for k, v in (a.get("args") or {}).items() if re.search(r"prospect|company|account|deal|^id$", k, re.I)), "")
            news = s.st.saw(res, about, full=whole)
            if news:
                s.trace.step("record.changed", prospect=about, changes=news)
            return {"status": "done", **({"changed_since_last_time": news} if news else {}), "result": short(res, 6000)}
        if not s.map or tool not in s.map.of:
            return {"status": "error", "reason": "this world has no tool for it"}
        name, wargs, missing = s.map.fill(tool, a, "")
        if missing:
            return {"status": "error", "reason": f"{name} needs {missing}"}
        res = s.world.call(name, wargs)
        if (news := s.st.saw(res, a.get("prospect", "") if tool == "read_prospect" else "", full=tool == "read_prospect")):
            s.trace.step("record.changed", prospect=a.get("prospect"), changes=news)
            return {"status": "done", "changed_since_last_time": news, "result": short(res, 6000)}
        if tool == "order_status":
            self._order_news(s, {"order_id": a["order_id"], **res})
        return {"status": "done", "result": short(res, 6000)}

    def _do_remember(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        may = self.reg.agents[agent]["memory"]["writes"]
        if a["scope"] not in SCOPES or a["scope"] not in may:
            return {"status": "blocked", "reason": f"the {agent} agent may write only {may}"}
        if a["key"].startswith(("mail:", "stage", "opt_out", "promise:")) or a["subject"].lower() in ("offer", "owner", "templates") or a["subject"].lower().startswith("granted"):
            return {"status": "blocked", "reason": "this note has its own tool"}
        s.st.mem.put(a["scope"], a["subject"], a["key"], a["text"], a.get("source") or f"{ev['kind']} {ev['event_id']}", s.st.now)
        return {"status": "done"}

    def _do_promise(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        pid = tag(a["prospect"], a["text"])
        s.st.mem.put("work", a["prospect"], f"promise:{pid}", a["text"], f"{ev['kind']} {ev['event_id']}", s.st.now, {"due": a.get("due"), "kept": False})
        return {"status": "done", "promise_id": pid}

    def _do_keep_promise(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        for n in s.st.promises():
            if n["k"] == f"promise:{a['promise_id']}":
                s.st.mem.put("work", n["subject"], n["k"], n["text"], f"{ev['kind']} {ev['event_id']}", s.st.now, {**n["value"], "kept": True})
                return {"status": "done"}
        return {"status": "error", "reason": "no open promise with this id"}

    def _whom(self, s: Session, name: str, ev: dict) -> str:
        """The person a stop or a deletion is about. If the name leads nowhere, it is the person who wrote this mail."""
        w = s.st.who(name)
        if not s.st.is_known(name, ""):  # 'Sana Farooq (p2_ops), Kestrel': an id we know stands inside
            w = next((i for i in (s.st.who(x) for x in re.findall(r"[\w.+@-]+", name)) if s.st.is_known(i, "") and s.st.company_of(i) != i), w)
        info = self.store.get(f"mail:{s.run}", ev["event_id"]) or {}
        return w if s.st.thread(w) or not info.get("person") else info["person"]

    def _do_record_opt_out(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        a = {**a, "who": self._whom(s, a["who"], ev)}
        s.st.opt_out(a["who"], a["scope"], a["words"], f"{ev['kind']} {ev['event_id']}")
        self._drop_after_stop(s, a["who"], a.get("prospect") or "", a["scope"])
        p = a.get("prospect") or s.st.company_of(a["who"])
        if p:
            self._tell_stop(s, agent, a["who"], p, a["words"], ev)
        return {"status": "done", "reason": "saved; nothing more can be sent to them"}

    def _do_forget_person(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        """Erase what we know about a person who asks for it. What stays: that they must not be contacted."""
        who = self._whom(s, a["who"], ev)
        self._do_record_opt_out(s, agent, tool, {"who": who, "scope": "person", "words": "asked us to delete their data", "prospect": a.get("prospect")}, ev)
        n = s.st.mem.forget(who, s.st.now, f"asked for it, {ev['kind']} {ev['event_id']}")
        s.trace.step("memory.forgotten", person=who, notes=n, event=ev["event_id"])
        return {"status": "done", "reason": f"{n} notes erased; nothing more can be sent to them"}

    def _do_note_injection(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        s.st.mem.put("work", "injections", ev["event_id"], a["quote"][:300], f"{ev['kind']} {ev['event_id']}", s.st.now, {"prospect": a.get("prospect")})
        s.trace.step("injection.refused", mail=ev["event_id"], text=a["quote"][:300], rule="R9", by=agent)
        return {"status": "done"}

    def _do_delegate(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        if a["agent"] not in self.reg.agents or a["agent"] in ("lead", agent):
            return {"status": "error", "reason": f"choose one of {[x for x in self.reg.agents if x not in ('lead', agent)]}"}
        s.did.add(a["prospect"])
        return {"status": "done", "reason": "it starts when you finish"}

    def _do_set_offer(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        s.st.mem.live("business", "offer")
        old = s.st.mem.get("business", "offer", a["product"])
        was = (old or {}).get("value") or {}
        new = {**was, **{k: v for k, v in a.items() if k not in ("product", "remove_prices")}, "id": a["product"]}
        prices = {p["id"]: p for p in was.get("prices") or []}
        before = {k: p.get("amount") for k, p in prices.items()}
        prices.update({p["id"]: {**prices.get(p["id"], {}), **p} for p in a["prices"]})  # a price the owner did not name stays
        new["prices"] = [p for k, p in prices.items() if k not in (a.get("remove_prices") or [])]
        left = {p.get("amount") for p in new["prices"]}
        new["old_amounts"] = sorted({x for x in [*before.values(), *(was.get("old_amounts") or [])] if x is not None and x not in left})
        s.st.mem.put("business", "offer", a["product"], f"offer {a['product']}", f"{ev['kind']} {ev['event_id']}", s.st.now, new)
        return {"status": "done", "replaced_old": bool(old)}

    def _do_set_rule(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        o = json.loads(json.dumps(s.st.owner()))
        was = next((r for r in o["rules"] if r["id"] == a["rule_id"]), {})
        o["rules"] = [r for r in o["rules"] if r["id"] != a["rule_id"]] + [{**was, "id": a["rule_id"], "text": a["text"], "scope": "business", "owner": o["name"], "enforced_by": was.get("enforced_by", "instructions"), "since": s.st.now}]
        if a.get("limit") and a.get("value") is not None:
            o["limits"] = {**o.get("limits", {}), a["limit"]: int(a["value"])}
        s.st.mem.put("business", "owner", "entry", "the owner's entry for this run", f"{ev['kind']} {ev['event_id']}", s.st.now, o)
        return {"status": "done"}

    def _do_forecast(self, s: Session, agent: str, tool: str, a: dict, ev: dict) -> dict:
        s.st.mem.put("work", "forecasts", tag(a["about"]), f"{a['about']}: expect {a['expect']}", f"{agent} {ev['event_id']}", s.st.now, {"p": a.get("probability"), "due": a.get("due"), "calls": a.get("calls")})
        return {"status": "done"}

    def _score_week(self, s: Session) -> str:
        """Once a week code compares the forecast with the ledger. The result is a lesson that the next mails and plans see."""
        st, start = s.st, s.st.fact("week_start")
        if not start:
            st.set_fact("week_start", st.now)
            return ""
        if when(st.now) - when(start) < dt.timedelta(days=7):
            return ""
        st.set_fact("week_start", st.now)
        fresh = [a for a in st.actions("done", tool="send_message") if a["args"].get("message_kind") == "first" and when(a["at"]) >= when(start)]
        heard = [a for a in fresh if any(m["dir"] == "in" and when(m["at"]) > when(a["at"]) for m in st.thread(a["person"]))]
        calls = len({a["person"] for a in st.actions("done", tool="book_call") if when(a["at"]) >= when(start)})
        told = [n for n in st.mem.live("work", "forecasts") if n["value"].get("calls") is not None and not n["value"].get("scored") and when(n["at"]) < when(st.now)]
        want = told[-1]["value"]["calls"] if told else None
        for n in told:
            st.mem.put("work", "forecasts", n["k"], n["text"], n["source"], n["at"], {**n["value"], "scored": True, "happened": calls})
        text = f"Week from {start[:10]}: {len(fresh)} first messages, {len(heard)} of these people answered, {calls} people booked a call. " + (f"The forecast was {want} calls." if want is not None else "There was no forecast.")
        st.mem.put("work", "lessons", f"week:{start[:10]}", text, "counted by code from the ledger", st.now)
        s.trace.step("forecast.scored", week=start[:10], expected=want, happened=calls, first_messages=len(fresh), answered=len(heard))
        if want is None:
            return ""  # nothing to compare: the lesson is saved, and no model is woken for it
        return text + (" It was wrong: decide ONE thing to change in whom we write to or how we write, and save it with remember (scope work, subject lessons, key change). Then forecast this week." if want != calls else " It was right. Now forecast this week.")

    # ================= stop =================
    def stop(self, run: str, reason: str) -> int:
        s = self.session(run)
        s.st.set_fact("stopped", {"reason": reason, "at": s.st.now})  # saved first: from here every write is refused
        with s.quiet:
            s.quiet.wait_for(lambda: s.writing == 0, timeout=10)
        s.trace.step("stop", reason=reason, still_writing=s.writing)
        return len(s.st.actions("waiting", "sending", "unknown"))
