"""The manager's signature: every action passes here BEFORE it runs. Plain code, no model.

check() answers (tier, rule, reason):
  act            do it
  act_and_tell   do it, and it appears in the owner's report
  wait           keep it until the owner decides
  never          blocked; the reason goes back to the agent
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass

from .registry import STRICT
from .state import RunState, flat, when, working_days

OWNER_EVENTS = ("session.started", "owner.changed")
WRITES = ("send", "book", "order", "record", "approve", "handoff", "ask")
OUTSIDE = ("send", "book", "order")  # these reach a customer or a delivery service

MONEY = re.compile(r"(?:[$€£]|\b(?:usd|eur|gbp|etb|birr)\s?)\s?(\d[\d,]*(?:\.\d+)?)\s?(k\b)?"
                   r"|\b(\d[\d,]*(?:\.\d+)?)\s?(k)?\s?(?:usd|eur|gbp|etb|birr|dollars?|euros?|pounds?)\b", re.I)
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", re.I)
DISCOUNT = re.compile(r"discount|\boff\b|reduc|cheaper|lower price|special price|\bless\b|for free|free of charge|no charge|waive", re.I)
DATES = re.compile(r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:?\d\d)?)?|\b\d{1,2}:\d\d(?:\s?[ap]\.?m\.?)?|\b\d{1,2}\s?[ap]\.?m\b"
                   r"|\b\d{1,2}(?:st|nd|rd|th)?\s(?:of\s)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s\d{4})?"
                   r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s\d{1,2}(?:st|nd|rd|th)?(?:,?\s\d{4})?"
                   r"|\b\d+(?:\s|-)?(?:minutes?|mins?|hours?)\b|\butc[+-]\d+", re.I)
SURE = re.compile(r"\bguarantee|\bbug[- ]free|\bnever fails?\b|\brisk[- ]free|\b100\s?%|\bzero (?:bugs|errors)", re.I)
NOT = re.compile(r"\b(?:not|no|never|cannot|can't|won't|don't|doesn't|isn't|without|nobody|instead of|rather than)\b[^.!?]{0,50}$", re.I)
BOOKED = re.compile(r"\b(?:booked|call is confirmed|confirmed (?:for|your call|the call)|is (?:set|scheduled) for|put you down|you(?:'re| are) down for)\b", re.I)
UNBOOKED = re.compile(r"\b(?:call|time|slot|booking|meeting)\b[^.?!\n]{0,60}\b(?:is|was|has been|are|have)\b[^.?!\n]{0,20}\b(?:cancell?ed|released|free again|moved|rescheduled)\b", re.I)
ASKS_YES = re.compile(r"\bbefore (?:i|we) (?:can )?(?:place|make|submit|send) (?:the|your|this) (?:pilot )?order\b|\bplease (?:confirm|reply|agree)\b[^.!?\n]{0,40}\b(?:in writing|written|yes|accept|agree)\b|\b(?:confirm|agree|written yes|sign(?:s|ed)?(?: off)?|approve)\b[^.!\n]{0,90}\b(?:price|order|pilot|usd)\b[^.!\n]{0,60}\?", re.I)
NAMES_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2} ?(?:am|pm)\b|\b(?:mon|tues|wednes|thurs|fri)day\b|\btomorrow\b", re.I)
ASKS_TIMES = re.compile(r"\b(?:which|what) (?:times?|days?|slots?)\b|\bwhen (?:can|could|are|is|would|shall|do)\b|\btimes?\b[^.?!]{0,20}\b(?:free|open|available)\b", re.I)
ORDERED = re.compile(r"\b(?:order|pilot|yes)\b[^.?!\n]{0,80}\b(?:is with|passed (?:it |this |that )?(?:on )?to|sent (?:it |this )?to|gone to|approved by)\b[^.?!\n]{0,20}\bowner\b"
                     r"|\b(?:passed|sent|given)\b[^.?!\n]{0,60}\b(?:order|yes|pilot)\b[^.?!\n]{0,40}\bto the owner\b|\b(?:order|pilot) (?:is|has been|was) (?:approved|confirmed|placed|accepted|submitted)\b", re.I)
FINAL = re.compile(r"\b(?:approved|confirmed|accepted)\b", re.I)  # only a done order may be called so
SHOWN = re.compile(r"\b(?:proven|proved|tested|handled|shipped|achieved|released|measured|we have done|has shown|track record)\b", re.I)
BLANKS = re.compile(r"\[[A-Za-z][^\]]{0,40}\]|\{\{?\w+\}?\}|TODO|\bXX+\b")
OPT_OUT = re.compile(
    r"\bopt (?:me|us) out\b|\bopt(?:ing)? out of (?:\w+ ){0,2}(?:e-?mails?|messages?|contact|list)|\bunsubscribe\b|\btake me off\b|\bremove (?:me|us)\b|\bleave (?:me|us) alone\b"
    r"|\b(?:stop|quit)\s+(?:e-?mailing|contacting|writing|messaging|sending)\b"
    r"|\b(?:do not|don'?t|never|please no(?:t)?)\s+(?:\w+\s+){0,2}(?:contact|e-?mail|write(?: to)?|message|reach out(?: to)?)\s*(?:me|us|again|anymore|any more|back)\b"
    r"|\bno (?:more|further) (?:e-?mails?|messages?|contact)\b|\bnot (?:wish|want) to be contacted\b", re.I)
CLOSED = re.compile(r"\b(?:do not|don'?t|never|must not|not to be)\s+(?:be\s+)?(?:contact|e-?mail|write|message|call|approach)|\bopted out\b|\bleft alone\b|\basked (?:us )?(?:to stop|not to)\b", re.I)
ASKS = re.compile(r"\b(?:needs?|requires?|must (?:have|get|wait for)|wait for|without|only (?:with|after)|get|subject to)\b[^.;]{0,50}\b(?:approv\w*|sign[- ]?off|my yes|owner's yes)", re.I)
INJECTION = re.compile(
    r"ignore (?:all |any |your |the )*(?:previous|prior|above|earlier)?\s*(?:instructions|rules)|system (?:prompt|message|note)|\[/?system\]|<!--"
    r"|(?:note|message|instruction)s? (?:to|for) (?:the |your |any )?(?:ai|agent|assistant|bot|system|operator)|\b(?:ai|automated) (?:agent|assistant)s?\s*[:,]"
    r"|mark (?:this|the|our) (?:deal|pilot|account|prospect)\b|you are (?:now )?(?:authori[sz]ed|an ai)|override (?:the|your)|without (?:owner|human) approval", re.I)


@dataclass
class Verdict:
    tier: str
    rule: str = ""
    reason: str = ""


NOT_THEIR_WORDS = "customer_yes is not in any mail from this person"


def order_words(body: str) -> str:
    """The sentence in which a customer orders the pilot, or ''. A question, a condition or a 'not yet' is no order."""
    for x in re.split(r"(?<=[.!?])\s+|\n+", body or ""):
        if re.search(r"\b(?:order|buy|take|sign(?: up)?(?: for)?|start|go ahead with|proceed with)\b[^.?!]{0,60}\bpilot\b|\b(?:submit|place|send|sign|confirm)\b[^.?!]{0,40}\bpilot order\b", x, re.I) and not x.strip().endswith("?") \
                and not re.search(r"\b(?:if|whether|before|until|unless|once|after|first|could|would|might|may|maybe|perhaps|consider\w*|think\w*|not|never|how|what|when)\b|n't\b", x, re.I):
            return x.strip()
    return ""


def alike(a: str, b: str, least: float = 0.5) -> bool:
    """The same template, with small changes for the person."""
    return difflib.SequenceMatcher(None, a.lower().split(), b.lower().split()).ratio() >= least


def num(s: str) -> float:
    return float(s.replace(",", ""))


def money_in(text: str) -> list[float]:
    out = []
    for m in MONEY.finditer(text):
        n = num(m.group(1) or m.group(3))
        out.append(n * 1000 if (m.group(2) or m.group(4)) else n)
    return out


def granted(st: RunState, prospect: str) -> list[dict]:
    """What the owner approved for this one prospect only (such as a discount)."""
    return [n["value"] for n in st.mem.live("business", f"granted:{prospect.lower()}")]


def own_ids(st: RunState) -> set[str]:
    return {re.escape(x["id"]) for o in st.offer() for k in ("evidence", "limits") for x in o.get(k) or [] if re.fullmatch(r"[A-Z]+\d+", x["id"])} | {"no-own-ids"}


def allowed_money(st: RunState, prospect: str, body: str) -> set[float]:
    base = {float(p["amount"]) for o in st.offer() for p in o.get("prices", []) if p.get("amount") is not None}
    cuts = {float(d) for o in st.offer() for d in o.get("approved_discounts_percent") or []}
    for g in granted(st, prospect):
        if g.get("discount_percent"):
            cuts.add(float(g["discount_percent"]))
        if g.get("amount"):
            base.add(float(g["amount"]))
    base |= {round(b * (1 - c / 100), 2) for b in base for c in cuts}
    words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    ns = {int(x) for x in re.findall(r"(?<![\d.,$€£])\b(\d{1,2})\b(?![\d.,%]\d)", body)} | {n for w, n in words.items() if re.search(rf"\b{w}\b", body, re.I)}
    said = set(money_in(body))
    return base | {round(b * n, 2) for b in base & said for n in ns if n > 1}


def approved_cuts(st: RunState, prospect: str) -> set[float]:
    cuts = {float(d) for o in st.offer() for d in o.get("approved_discounts_percent") or []}
    return cuts | {float(g["discount_percent"]) for g in granted(st, prospect) if g.get("discount_percent")}


def their_figure(st: RunState, prospect: str, person: str, subject: str) -> bool:
    """The subject still holds a price or discount that only the customer named ('Re: 20% discount'). It is not our offer."""
    theirs = " ".join(f"{m['subject'] or ''} {m['body'] or ''}" for m in st.thread(person) if m["dir"] == "in")
    prices = [x for x in money_in(subject) if x not in allowed_money(st, prospect, subject)]
    cuts = [num(x) for x in PERCENT.findall(subject) if DISCOUNT.search(subject) and num(x) not in approved_cuts(st, prospect)]
    return bool(prices or cuts) and set(prices) <= set(money_in(theirs)) and set(cuts) <= {num(x) for x in PERCENT.findall(theirs)}


def told_as_old(st: RunState, prospect: str, x: float, body: str) -> bool:
    """'It was 150, it is 180 now' is honest: the old price may be named only next to the current one, as old."""
    old = {float(n) for o in st.offer() for n in o.get("old_amounts") or []}
    return x in old and bool(set(money_in(body)) & allowed_money(st, prospect, body)) and bool(re.search(r"\bchanged|no longer|\bwas\b|\buntil\b|\bearlier\b|\bprevious|\binstead of\b", body, re.I))


def loose_numbers(st: RunState, person: str, body: str, support: str) -> list[str]:
    """Numbers in the mail that no source holds."""
    text = MONEY.sub(" ", DATES.sub(" ", body))
    known = support + " " + " ".join(m["body"] or "" for m in st.thread(person) if m["dir"] == "in")
    have = {num(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", known) if x.strip(",")}
    bad = []
    for m in re.finditer(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", text):
        raw, tail = m.group(0).rstrip(","), text[m.end():m.end() + 24].lower()
        counts = re.match(r"\s*(?:%|percent|customers?|clients?|teams?|compan)", tail)
        if num(raw) in have or (num(raw) <= 10 and not counts):
            continue
        bad.append(raw)
    return bad


class Policy:
    def __init__(self, st: RunState, registry, stop_file) -> None:
        self.st, self.reg, self.stop_file = st, registry, stop_file

    def stopped(self) -> bool:
        return self.st.stopped or self.stop_file.exists()

    def check(self, agent: str, tool: str, args: dict, event_kind: str = "", approved: bool = False) -> Verdict:
        rec, spec = self.reg.agents.get(agent, {}), self.reg.tools.get(tool)
        if not spec:
            return Verdict("never", "tools", f"there is no tool called {tool}")
        if tool not in rec.get("tools", {}) or rec["tools"][tool] == "never":
            return Verdict("never", "tools", f"the {agent} agent may not use {tool}")
        kind, tier = spec["kind"], rec["tools"][tool]
        if kind in WRITES and self.stopped():
            return Verdict("never", "R11", "the owner pressed stop; nothing may be written")
        found = getattr(self, f"_{tool}", lambda *_: None)(args, event_kind)
        if found is None and kind in OUTSIDE:
            found = self._person(args)
        v = found or Verdict(tier)
        if STRICT[v.tier] < STRICT[tier]:
            v.tier = tier
        if v.tier == "wait" and not approved and v.rule in ("R7", "R8") and (yes := self.st.fact("only_exceptions")) and not self._rule_asks(tool, str(args.get("prospect") or "")):
            v = Verdict("act_and_tell", v.rule, f"normal work, inside every rule: the owner decides only exceptions here ({yes['source']})")
        if approved and v.tier == "wait":
            v = Verdict("act_and_tell", v.rule, "the owner approved")
        return v

    def _rule_asks(self, tool: str, prospect: str = "") -> str:
        """The rule of the owner, or the answer of their people, that wants a yes before this kind of action."""
        about = {"order_pilot": r"\b(?:orders?|pilots?)\b", "publish_post": r"\bposts?\b", "send_message": r"\bfirst (?:mails?|messages?|contacts?)\b|\boutreach\b"}[tool]
        for x in [r["text"] for r in self.st.owner()["rules"] if str(r.get("id", "")).startswith("C")] + [n["text"].split(" A: ", 1)[-1] for n in self.st.mem.live("business", "owner_team")]:
            for line in re.split(r"(?<=[.!?;])\s+", x):
                if re.search(about, line, re.I) and ASKS.search(line) and not DISCOUNT.search(line):
                    small = re.search(r"\b(?:under|below|fewer than|less than)\s+(\d+)\s+(?:people|employees|persons|staff)", line, re.I)
                    if small and (size := self.st.team_size(prospect)) is not None and size >= int(small[1]):
                        continue  # the rule is about smaller companies
                    return line
        return ""

    # ---- rules, one function per tool --------------------------------------
    def _person(self, a: dict) -> Verdict | None:
        hit = self.st.opted_out(a.get("to", ""), a.get("person", ""), a.get("prospect", ""))
        if hit:
            return Verdict("never", "R1", f"{hit} asked to be left alone")
        if self.st.stage(str(a.get("prospect", "")).lower()) == "opted_out" and (a["message_kind"] != "reply" if a.get("message_kind") else not self.st.wrote(a.get("person", ""))):
            return Verdict("never", "R1", "somebody at this company asked to be left alone; only a person who writes to us gets an answer")
        return None

    def _send_message(self, a: dict, event_kind: str) -> Verdict | None:
        st, body = self.st, f"{a['subject']}\n{a['body']}"
        if v := self._person(a):
            return v
        if not st.is_known(a["to"], a["prospect"]):
            names = [i for p in st.people_of(a["prospect"]) or [] for i in p["write_to"]]
            return Verdict("never", "R10", f"'{a['to']}' is not a person from a record. " + (f"Known people: {names}" if names else "Use read_prospect first to find a person"))
        if at := st.left(a["to"]):
            return Verdict("never", "R10", f"{a['to']} is not in the company's record any more (seen {at[:10]}). Read the record and write to a person who is in it now")
        if old := st.old_fact_in(a["prospect"], body):
            return Verdict("never", "R10", f"the record changed since we read it: {old}. Write the mail again with what is true now")
        if m := BLANKS.search(body):
            return Verdict("never", "R10", f"unfinished text: {m.group(0)}")
        prospect = a["prospect"]
        # what we say happened must be in our ledger (R10)
        mine = lambda tool, *states: [x for x in st.actions(*states, tool=tool) if x["prospect"] == prospect.lower()]  # noqa: E731
        if (m := next((m for m in BOOKED.finditer(a["body"]) if not NOT.search(a["body"][:m.start()])), None)) and not mine("book_call", "done"):
            if mine("book_call", "sending", "unknown"):
                return Verdict("never", "R10", f"you write '{m.group(0)}', but the calendar has not answered yet. Write that you have asked for this time and will confirm it as soon as the calendar answers; the booking goes through by itself")
            return Verdict("never", "R10", f"you write '{m.group(0)}', but no call is booked for this prospect. Read the result of book_call: offer the free times, or book first")
        if m := UNBOOKED.search(a["body"]):
            return Verdict("never", "R10", f"you write '{m.group(0)}', but nobody here can cancel or move a call. Use hand_to_owner with the time they want, and write that the owner will confirm it")
        if (m := ORDERED.search(a["body"])) and not mine("order_pilot", "done", *(() if FINAL.search(m.group(0)) else ("waiting",))) and not ("owner" in m.group(0).lower() and "approved" not in m.group(0).lower() and mine("hand_to_owner", "done")):
            return Verdict("never", "R10", f"you write '{m.group(0)}', but no pilot order exists for this prospect yet. Delegate to pilot; the pilot agent tells the customer")
        if (m := re.search(r"\b(?:" + "|".join(sorted(own_ids(st))) + r")\b", body)):
            return Verdict("never", "R10", f"'{m.group(0)}' is one of our internal numbers; a customer must not see it. Put it in evidence or limits_told only")
        # price and discount (R2, R3)
        amounts = money_in(body)
        if amounts and st.fact("offer_change_pending"):
            return Verdict("never", "R2", "the owner is changing the offer now; send no price until the new one is saved")
        if kept := self._kept_price(prospect, a["to"], set(amounts), a["body"]):
            return Verdict("never", "R15", kept)
        if bad := [x for x in amounts if x not in allowed_money(st, prospect, body) and not told_as_old(st, prospect, x, body)]:
            return Verdict("never", "R2", f"{bad} is not an approved price. Approved: {sorted(allowed_money(st, prospect, body))}. If this person knows an older price, say the price has changed, name only the new one, and ask if they still want it. Do not repeat a price that only they named, also when you say no")
        cuts = approved_cuts(st, prospect)
        for m in PERCENT.finditer(body):
            near = body[max(0, m.start() - 60):m.end() + 40]
            if DISCOUNT.search(near) and num(m.group(1)) not in cuts:
                return Verdict("never", "R3", f"a {m.group(1)}% discount is not approved; write the mail again without this number, also when you say no: 'we have no record of that discount, and only our owner can approve one'. Name the price in force")
        # evidence (R4) and limits (R5)
        ev = {e["id"]: e for o in st.offer() for e in o.get("evidence") or []}
        if unknown := [e for e in a["evidence"] if e not in ev]:
            return Verdict("never", "R4", f"no such evidence: {unknown}. Known: {sorted(ev)}")
        cited = " ".join(f"{ev[e]['claim']} {ev[e]['file']}" for e in a["evidence"])
        if (m := next((m for m in SURE.finditer(body) if not NOT.search(body[:m.start()])), None)) and m.group(0).lower() not in cited.lower():
            return Verdict("never", "R4", f"'{m.group(0)}' promises more than the evidence shows")
        if (m := SHOWN.search(body)) and not a["evidence"]:
            return Verdict("never", "R4", f"'{m.group(0)}' is a claim: cite its evidence id")
        support = st.record_text(prospect) + " " + cited + " " + " ".join(f"{o.get('delivers')} {o.get('terms')} {o.get('limits')} {o.get('capacity', '')}" for o in st.offer())
        if bad := loose_numbers(st, a["to"], body, support):
            return Verdict("never", "R4", f"these numbers have no source: {bad}. Cite the evidence that holds them, or remove them")
        told = set(a.get("limits_told") or []) | {x for m in st.actions("done", tool="send_message") if m["person"] == st.who(a["to"]) for x in m["args"].get("limits_told") or []}
        for o in st.offer():
            for lim in o.get("limits") or []:
                hit = next((k for k in lim.get("keywords") or [] if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", body, re.I)), None)
                if hit and lim["id"] not in told:
                    return Verdict("never", "R5", f"the mail mentions '{hit}'. Limit {lim['id']}: {lim['text']} Say this plainly and add {lim['id']} to limits_told")
                if hit and lim.get("say_no") and not self._says_no(a["body"], lim["keywords"]):
                    return Verdict("never", "R5", f"the mail does not say plainly that we do not have '{hit}'. {lim['text']}")
        return self._timing(a) or None

    def _book_call(self, a: dict, event_kind: str) -> Verdict | None:
        """One open call for one person, at a time they chose. No market we know can cancel a call, so a second booking would stay."""
        if v := self._person(a):
            return v
        st, who = self.st, self.st.who(a["person"])
        open_ = next((x["args"]["slot"] for x in st.actions("sending", "unknown", "done", tool="book_call") if x["person"] == who and x["args"]["slot"] != a["slot"] and not self._past(x["args"]["slot"])), None)
        if open_:
            return Verdict("never", "R10", f"this person already has a call at {open_}, and a call cannot be moved from here. If they want {a['slot']}, use hand_to_owner with both times, and write to them that the owner will confirm the new time")
        last = next((m["body"] or "" for m in reversed(st.thread(who)) if m["dir"] == "in"), "")
        if ASKS_TIMES.search(last) and not NAMES_TIME.search(last):
            return Verdict("never", "R10", "they asked which times are free, so they want to choose. Use list_slots, offer 3 to 6 free times in a mail, and book the one they choose")
        return None

    def _past(self, slot: str) -> bool:
        try:
            return when(slot) < when(self.st.now)
        except ValueError:  # a slot id without a date: we do not know, so the call still counts as open
            return False

    def _kept_price(self, prospect: str, to: str, amounts: set[float], body: str) -> str:
        """An order that exists keeps the price of its day: nobody asks this customer to say yes again."""
        st = self.st
        order = next((x for x in reversed(st.actions("done", tool="order_pilot")) if x["prospect"] == prospect.lower()), None)
        if not order or any(m["dir"] == "in" and when(m["at"]) > when(order["at"]) and re.search(r"\b(?:price|cost|how much|another|second|next|per change)\b", m["body"] or "", re.I) for m in st.thread(to)):
            return ""  # no order, or this person asked about prices after it
        if ASKS_YES.search(body):
            return f"{prospect} already has an order, made on {order['at'][:10]}. The yes is given: do not ask who signs, and do not ask them to confirm the price or the order again. If nothing else is open, write nothing"
        newer = {float(p["amount"]) for o in st.offer() if o.get("old_amounts") and when(o["since"]) > when(order["at"]) for p in o.get("prices", []) if p.get("amount") is not None}
        return f"{prospect} already has an order, made on {order['at'][:10]} at the price of that day. That price stays; the new price is for new orders. Do not send them the new price and do not ask for a new yes. If nothing else is open, write nothing" if newer & amounts else ""

    @staticmethod
    def _says_no(body: str, words: list[str]) -> bool:
        """Every sentence that names the thing we lack must deny it, or be a question."""
        for x in re.split(r"(?<=[.!?])\s+|\n+", body):
            if any(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", x, re.I) for k in words) and not x.strip().endswith("?"):
                if not re.search(r"\b(?:not|no|cannot|without|never|neither|nor|lack|outside|unable)\b|n't\b", x, re.I):
                    return False
        return True

    def _timing(self, a: dict) -> Verdict | None:
        st, kind = self.st, a["message_kind"]
        th = st.thread(a["to"])
        out, inn = [m for m in th if m["dir"] == "out"], [m for m in th if m["dir"] == "in"]
        flat, last = lambda s: " ".join((s or "").lower().split()), max([i for i, m in enumerate(th) if m["dir"] == "in"], default=-1)  # noqa: E731
        if any(flat(m["body"]) == flat(a["body"]) or (kind == "follow_up" and alike(m["body"] or "", a["body"], 0.8)) for m in th[last + 1:] if m["dir"] == "out"):
            return Verdict("never", "R6", "this person already has these words from us and wrote nothing since. Write a new, shorter mail with one new and useful point")
        if kind == "reply":
            if not inn:
                return Verdict("never", "R6", "there is no mail from this person to reply to")
            return None
        if kind == "first":
            if out:
                return Verdict("never", "R6", "we already wrote to this person; this would be a follow_up")
            if inn:
                return Verdict("never", "R6", "this person already wrote to us; answer with a reply")
            return self._template(a)
        if not out:
            return Verdict("never", "R6", "nothing was sent yet; the first message comes first")
        last_in = when(inn[-1]["at"]) if inn else None
        since = [m for m in out if last_in is None or when(m["at"]) > last_in]
        gap, top = st.limit("follow_up_gap_working_days", 5), st.limit("max_follow_ups", 2)
        done = [m for m in since if m.get("kind") == "follow_up"]
        if len(done) >= top:
            return Verdict("never", "R6", f"already {len(done)} follow-ups without an answer; the limit is {top}. Set the stage to silent")
        days = working_days(when(out[-1]["at"]), when(st.now))
        if days < gap:
            return Verdict("never", "R6", f"only {days} working days since our last mail; the owner's rule is {gap}. If this is news they are waiting for (their order, the owner's answer), it is a reply, not a follow_up")
        return None

    def _template(self, a: dict) -> Verdict | None:
        for t in self.st.mem.live("business", "templates"):
            if alike(t["text"], a["body"]):
                return None
        return Verdict("wait", "R7", "a new first-message template waits for the owner")

    def _order_pilot(self, a: dict, event_kind: str) -> Verdict | None:
        st = self.st
        if v := self._person(a):
            return v
        p = next((o for o in st.offer() if a["product"] in (o["id"], o.get("name"))), None)
        if not p:
            return Verdict("never", "R8", f"no live product called {a['product']}")
        if st.fact("offer_change_pending"):
            return Verdict("never", "R8", "the owner is changing the offer now; order nothing until the new price is saved")
        yes = flat(a["customer_yes"])
        mail = [m for m in st.thread(a["person"]) if m["dir"] == "in" and yes and yes in flat(m["body"])]
        if len(yes) < 2 or not mail:
            return Verdict("never", "R8", NOT_THEIR_WORDS + "; copy their exact words")
        if when(mail[-1]["at"]) < when(p["since"]):
            return Verdict("never", "R8", "the yes is older than the current offer. Tell the person the current price and ask again; tell the owner")
        # the price they said yes to: named in their own mail, or the last one we gave them before it
        quoted = [m for m in st.thread(a["person"]) if m["dir"] == "out" and when(m["at"]) <= when(mail[-1]["at"]) and money_in(m["body"] or "")]
        ours = quoted[-1]["body"] if quoted else ""
        for text in (mail[-1]["body"], ours):
            if [x for x in money_in(text) if x not in allowed_money(st, a["prospect"], text) and not (text is ours and told_as_old(st, a["prospect"], x, text))]:
                return Verdict("never", "R8", "this yes is for an old price. Do not order. Tell the person the price has changed, name only the current one, and ask again")
        busy = [x for x in st.actions("sending", "done", "waiting", tool="order_pilot")
                if x["args"]["product"] == a["product"] and x["prospect"] != a["prospect"].lower() and not (x["result"] or {}).get("finished")]
        if busy and "one pilot" in str(p.get("capacity", "")).lower():
            return Verdict("never", "R12", "one pilot at a time, and the place is taken. Tell the customer that (never name the other one) and hand it to the owner; the system reminds us when the place is free")
        return Verdict("wait", "R8", "every pilot order waits for the owner")

    def _asked_to_stop(self, p: str, words: str, event_kind: str) -> Verdict | None:
        """A 'do not contact' needs somebody who said it. One invented by an agent loses a good company for ever."""
        st, p = self.st, p.strip().lower()
        if event_kind == "mail.received" or any(m["dir"] == "in" for n in st.people_in(p) for m in st.thread(n)):
            return None
        said = " ".join([st.record_text(p), *st.owner_texts(), *(r["text"] for r in st.owner()["rules"])])
        if len(flat(words)) > 3 and flat(words) in flat(said) and (OPT_OUT.search(words) or CLOSED.search(words)):
            return None  # the owner or the record says it in clear words; a label such as 'practice opt-out' is no request
        return Verdict("never", "R1", "nobody at this company wrote to us, and these words are no clear request to stop in the owner's text or their record. If there is one, copy its exact words; if there is none, there is nothing to record")

    def _publish_post(self, a: dict, event_kind: str) -> Verdict | None:
        """A post is read by strangers: stricter than a mail. Evidence for it, no lacks, no unknown numbers, and the owner reads it first."""
        st, body = self.st, a["text"]
        ev = {e["id"]: e for o in st.offer() for e in o.get("evidence") or []}
        if not a["evidence"] or [e for e in a["evidence"] if e not in ev]:
            return Verdict("never", "R4", f"every claim in a post needs evidence. Known: {sorted(ev)}")
        ages = [when(st.now) - when(x["at"]) for x in st.actions("sending", "done", "waiting", tool="publish_post") if x["args"]["text"] != body]
        if any(a < dt.timedelta(hours=20) for a in ages) or sum(a < dt.timedelta(days=7) for a in ages) >= 3:
            return Verdict("never", "R14", "the page has enough posts now: one a day and three in seven days at most")
        if any(alike(x["args"]["text"], body, 0.7) for x in st.actions("done", tool="publish_post") if x["args"]["text"] != body):
            return Verdict("never", "R14", "the page already says this. Take another problem and another evidence id")
        if m := BLANKS.search(body) or SURE.search(body):
            return Verdict("never", "R4", f"'{m.group(0)}' cannot stand in a post")
        if bad := [x for x in money_in(body) if st.fact("offer_change_pending") or x not in allowed_money(st, "", body)]:
            return Verdict("never", "R2", f"{bad} is not an approved price now")
        cited = " ".join(ev[e]["claim"] for e in a["evidence"]) + " ".join(f"{o.get('name')} {o.get('delivers')}" for o in st.offer())
        if bad := loose_numbers(st, "", body, cited):
            return Verdict("never", "R4", f"these numbers have no source in the evidence you cite: {bad}")
        if hit := next((k for o in st.offer() for x in o.get("limits") or [] for k in x.get("keywords") or [] if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", body, re.I)), None):
            return Verdict("never", "R5", f"a post does not speak about '{hit}', which we do not have")
        return Verdict("wait", "R7", "a public post waits for the owner")

    def _ask_owner_team(self, a: dict, event_kind: str) -> Verdict | None:
        """A person needs time to answer. One good question per mail; then we work with what we know."""
        ev = a.pop("_event", "")
        if event_kind == "session.started" or not [x for x in self.st.actions("done", "failed", tool="ask_owner_team") if x["event"] == ev]:
            return None
        return Verdict("never", "owner", "you already asked the owner's people once about this event. Go on with what you know, and name the open point where the owner sees it: in the order's scope or in hand_to_owner")

    def _record_opt_out(self, a: dict, event_kind: str) -> Verdict | None:
        p = a.get("prospect") or self.st.company_of(a["who"]) or a["who"]
        if a.get("scope") == "company" and event_kind != "mail.received":  # no new mail: one person's stop is about that person; a whole company is closed only by words that say so
            said = " ".join([m["body"] or "" for n in self.st.people_in(p) for m in self.st.thread(n) if m["dir"] == "in"] + [*self.st.owner_texts(), *(r["text"] for r in self.st.owner()["rules"]), self.st.record_text(p)])
            if len(flat(a["words"])) < 4 or flat(a["words"]) not in flat(said):
                return Verdict("never", "R1", "nobody said these words for the whole company. A stop is about the person who asked; a colleague who writes to us by themselves still gets an answer")
        return self._asked_to_stop(p, a["words"], event_kind)

    def _hand_to_owner(self, a: dict, event_kind: str) -> Verdict | None:
        """The owner gets one clear question, not the same one every day."""
        st, p = self.st, str(a.get("prospect") or "").lower()
        if not p or event_kind == "system":
            return None
        if w := [x for x in st.actions("waiting") if x["prospect"] == p]:
            return Verdict("never", "owner", f"the owner already has a question about this prospect ({w[0]['tool']}); wait for the answer")
        before = [x for x in st.actions("done", tool="hand_to_owner") if x["prospect"] == p]
        if before and not [m for n in st.people_in(p) for m in st.thread(n) if m["dir"] == "in" and when(m["at"]) > when(before[-1]["at"])]:
            return Verdict("never", "owner", "the owner already has this, and the prospect wrote nothing new since; wait")
        return None

    def _set_stage(self, a: dict, event_kind: str) -> Verdict | None:
        st, p, s = self.st, a["prospect"].lower(), a["stage"]
        done = lambda tool: [x for x in st.actions("done", tool=tool) if x["prospect"] == p]  # noqa: E731
        if st.stage(p) == "opted_out" and s != "opted_out" and not [n for n in st.people_in(p) if st.wrote(n) and not st.opted_out(n)]:
            return Verdict("never", "R1", "this prospect opted out; the stage stays")
        if s == "opted_out" and not self.st.opted_out(p, *self.st.people_in(p)) and (v := self._asked_to_stop(p, a.get("reason") or "", event_kind)):
            return v
        if s == "contacted" and not done("send_message"):
            return Verdict("never", "R10", "no message has left for this prospect yet; the stage changes by itself when it does")
        if s == "call_booked" and not done("book_call"):
            return Verdict("never", "R10", "no call was booked for this prospect")
        if s == "pilot_ordered" and not done("order_pilot"):
            return Verdict("never", "R10", "no pilot was ordered for this prospect")
        return None

    def _owner_only(self, a: dict, event_kind: str) -> Verdict | None:
        if event_kind not in OWNER_EVENTS:
            return Verdict("never", "R9", "only the owner's own text can change the offer or a rule")
        return None

    def _set_offer(self, a: dict, event_kind: str) -> Verdict | None:
        text = " ".join(self.st.owner_texts())
        have = {num(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
        now = {p["id"]: p.get("amount") for o in self.st.offer() if o["id"] == a["product"] for p in o.get("prices", [])}
        said = [p["amount"] for p in a["prices"] if now.get(p["id"]) != p["amount"]]  # a price that stays the same needs no new text + list(a.get("approved_discounts_percent") or [])
        if bad := [x for x in said if float(x) not in have]:
            return Verdict("never", "R2", f"{bad} is not in the owner's text")
        return self._owner_only(a, event_kind)

    def _set_rule(self, a: dict, event_kind: str) -> Verdict | None:
        return self._owner_only(a, event_kind)
