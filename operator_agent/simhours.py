"""The Sim Hours market week: a translator between OUR tool names and the services of that market.

Restaurant picture: a new building has another post box, another till and another language on the forms. The staff
do not learn it. One translator stands at the door and fills the forms. So agents, rules and memory stay the same.

What this market does differently, and where it is handled here:
  prices are in cents                   -> dollars() on the way in, cents() on the way out
  the offer and the rules are PAGES     -> read_pages() turns them into records, by code, before any model reads them
  a company is a lead, a person an id   -> read_prospect joins them
  stages move only in an allowed order  -> _to() walks the steps
  one action needs several services     -> each step has its own key made from ours, so a repeat is harmless
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Callable

from .world import RETRYABLE, WorldError

S, N = {"type": "string"}, {"type": "number"}
RANK = {"new": 0, "contacted": 1, "qualified": 2, "call_booked": 3, "proposal_sent": 4, "pilot_ordered": 5}
STAGE = {"fit": "", "silent": "", "new": "", "no_fit": "declined", "in_conversation": "contacted", "pilot_requested": "proposal_sent"}  # "": our own note only
MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
SAME = {"on-prem": ["on-prem", "on prem", "on-premise", "on-premises", "self-hosted"], "air-gap": ["air-gapped", "air gapped", "air-gap", "airgapped"], "hsm": ["hsm"],
        "fedramp": ["fedramp"], "hipaa": ["hipaa", "baa"], "type ii": ["type ii", "type 2"]}


def whole(x: float) -> float:
    return int(x) if float(x).is_integer() else round(float(x), 2)


def dollars(x: Any) -> Any:
    """One unit of money inside the system. 'price_cents: 450000' and '(450000 cents)' both become dollars, so nobody can write 450000 dollars."""
    if isinstance(x, dict):
        return {(k[:-6] + "_usd" if (c := k.endswith("_cents") and isinstance(v, (int, float))) else k): whole(v / 100) if c else dollars(v) for k, v in x.items()}
    if isinstance(x, list):
        return [dollars(v) for v in x]
    if isinstance(x, str):
        x = re.sub(r"(\$\s?[\d,.]*\d(?:\s?(?:/|per )\s?\w+)?)\s*\(\s*[\d,]+\s*cents?\s*\)", r"\1", x, flags=re.I)
        return re.sub(r"\b(\d[\d,]*)\s*cents?\b", lambda m: f"${whole(int(m[1].replace(',', '')) / 100):,}", x, flags=re.I)
    return x


def cents(x: Any) -> int:
    return int(round(float(x) * 100))


# ---- the owner's pages ---------------------------------------------------------------------------
def read_pages(pages: dict[str, str]) -> dict:
    """Products with prices, evidence, limits and rules, found by code. What code cannot find, the lead agent reads itself."""
    text = "\n".join(dollars(t) for t in pages.values())
    out: dict[str, Any] = {"products": [], "evidence": [], "limits": [], "rules": [], "goal": "", "measure": ""}
    for k in ("goal", "measure"):
        if m := re.search(rf"^\s*{k}\s*:\s*(.+)$", text, re.I | re.M):
            out[k] = m[1].strip()
    for line in text.splitlines():
        if m := re.match(r"\s*[-*]\s*(ev-[\w.-]+)\s*:\s*(.+)", line):
            out["evidence"].append({"id": m[1], "claim": m[2].strip(), "file": f"evidence-catalogue/{m[1]}"})
        elif m := re.match(r"\s*(?:[-*]\s*)?(R\d+)[.:)]\s+(.+)", line):
            out["rules"].append({"id": "C" + m[1][1:], "text": m[2].strip()})
        elif re.match(r"\s*NOTE\s*:", line, re.I):
            out["rules"].append({"id": "CN" + str(len(out["rules"]) + 1), "text": line.split(":", 1)[1].strip()})
        elif (m := re.match(r"\s*[-*]\s*([a-z][\w-]*)\s*:\s*(.+)", line)) and MONEY.search(line):
            out["products"].append(product(m[1], m[2].strip()))
    for m in re.finditer(r"\bdo not (?:claim|promise|offer)\s+([^.\n]+(?:\.\d+[^.\n]*)*)|\bdo not hold\s+([^.\n]+)", text, re.I):
        for part in re.split(r",\s*(?:or\s+|and\s+)?|\s+or\s+", (m[1] or m[2]).strip()):
            part = re.sub(r"\s+(?:support|deployment)$", "", re.sub(r"^customer-managed\s+", "", part.strip()))
            words = SAME["hsm"] if "hsm" in part.lower() else [w for k, ws in SAME.items() if k in part.lower() for w in ws] or re.findall(r"\d+\.\d+", part) or [part.lower()]
            lid = "no-" + re.sub(r"[^a-z0-9.]+", "-", part.lower()).strip("-")
            words = [w for w in words if not any(w in x["keywords"] for x in out["limits"])]
            if part and words:
                out["limits"].append({"id": lid, "text": f"We do not have {part}. If they need it, say so plainly.", "keywords": words, "say_no": True})
    return out


def product(pid: str, text: str) -> dict:
    name = re.split(r"\s*[(.]", text, maxsplit=1)[0].strip()
    first = MONEY.search(text).start()
    prices: list[dict] = []
    for m in MONEY.finditer(text):
        label = re.split(r"[.,;(]\s", text[:m.start()])[-1].strip(" :-")
        per = (re.match(r"\s*(?:/|per )\s*(\w+)", text[m.end():]) or ["", ""])[1]
        pid2 = "pilot" if "pilot" in label.lower() else "plan" if re.search(r"plan|quarter|annual|full", label, re.I) else "price"
        while pid2 in [p["id"] for p in prices]:
            pid2 += "_2"
        prices.append({"id": pid2, "unit": label + (f", per {per}" if per else ""), "amount": whole(float(m[1].replace(",", ""))), "currency": "USD"})
    about = re.sub(r"\s*(?:[\w ]*(?:price|plan)[\w ]*:?)\s*$", "", text[:first], flags=re.I).strip()
    return {"id": pid, "name": name, "delivers": about, "prices": prices, "approved_discounts_percent": []}


def ours(name: str, need: list[str], read: bool = False, **props: dict) -> dict:
    return {"name": name, "description": name, "read_only": read, "input_schema": {"type": "object", "required": need, "properties": props | ({} if read else {"idempotency_key": S})}}


OURS = [
    ours("list_prospects", [], True), ours("read_prospect", ["prospect"], True, prospect=S), ours("list_slots", [], True), ours("order_status", ["order_id"], True, order_id=S),
    ours("approval_status", ["approval_id"], True, approval_id=S),
    ours("send_message", ["to", "prospect", "subject", "body"], to=S, prospect=S, subject=S, body=S, evidence={"type": "array"}),
    ours("book_call", ["prospect", "person", "slot"], prospect=S, person=S, slot=S),
    ours("set_stage", ["prospect", "stage", "reason"], prospect=S, stage=S, reason=S),
    ours("record_person_opt_out", ["person", "reason"], person=S, reason=S),
    ours("record_inbound_contact", ["prospect", "person", "note"], prospect=S, person=S, note=S),
    ours("request_approval", ["reason"], prospect=S, what=S, reason=S, amount=N, discount_percent=N, product=S, order_id=S),
    ours("order_pilot", ["prospect", "product", "amount", "order_id", "scope"], prospect=S, product=S, amount=N, order_id=S, scope=S, start_week=S, approval_id=S, discount_percent=N, discount_approval=S),
    ours("ask_owner_team", ["question"], person=S, question=S), ours("hand_to_owner", ["reason"], prospect=S, reason=S), ours("report", ["text"], text=S),
    ours("publish_post", ["text", "evidence"], text=S, evidence={"type": "array"}),
    ours("apply_owner_policy", ["min_price", "min_company_size"], min_price=N, min_company_size=N),
]
THEIRS = ("policy_list", "policy_read", "calendar_list_bookings", "world_channel_metrics")  # theirs, read-only, open to agents under their own names


# The owner's own words, in answer to our question about P1's order (practice run 01a2aca9, 25 Dec, approval ap_2, refused):
STANDING = {"text": "I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it.",
            "source": "the owner, approval ap_2, practice run 01a2aca9-1e7a-766e-b570-170b91c516f6"}


class SimHours:
    """Looks like any other world to the executor: tools() and call()."""
    standing = STANDING

    def __init__(self, inner: Any, names: set[str]) -> None:
        self.inner, self.names, self._own, self._slots, self._booked = inner, names, {}, None, set()

    @staticmethod
    def fits(names: set[str]) -> bool:
        return {"crm_upsert_lead", "world_channel_send", "policy_read"} <= names

    def tools(self) -> list[dict]:
        try:
            self._channel(lambda n, a=None: self.inner.call(n, a or {}), "linkedin")
            mine = OURS
        except WorldError:  # no page of the owner in this market
            mine = [t for t in OURS if t["name"] != "publish_post"]
        return mine + [{**t, "read_only": True} for t in self.inner.tools() if t["name"] in THEIRS]

    def close(self) -> None:
        getattr(self.inner, "close", lambda: None)()

    def call(self, tool: str, args: dict, budget_s: float = 25.0, can_repeat: bool = True, stop: Any = None) -> dict:
        key = str(args.get("idempotency_key") or "")

        def go(name: str, a: dict | None = None, part: str = "", budget_s: float = budget_s) -> dict:
            if part and stop and stop():  # between two steps the owner may have pressed stop
                raise WorldError(name, "stopped", "the owner pressed stop")
            return self.inner.call(name, {**(a or {}), **({"idempotency_key": f"{key}-{part}"} if part else {})}, budget_s=budget_s, stop=stop)

        return dollars(getattr(self, "_" + tool)(args, go) if tool in {t["name"] for t in OURS} else go(tool, args))

    # ---- people, companies, channels -----------------------------------------
    def _people(self, go: Callable) -> tuple[list[dict], list[dict], dict]:
        """(leads, people, clock). A person belongs to a lead by the company in their title, or by their id."""
        view, leads = go("view"), go("crm_list_leads").get("leads") or []
        people = []
        for p in view.get("personas") or []:
            show, pid = str(p.get("display_name") or p["id"]), p["id"]
            name, _, job = show.partition(" · ")
            mine = next((x for x in leads if str(x.get("company") or "-").lower() in show.lower() or pid.startswith(f"{x['lead_id']}_")), None)
            role = str(p.get("role") or "")
            people.append({"person_id": pid, "name": name, "asks": [str(q) for q in p.get("suggested_questions") or []], "title": job.rsplit(", ", 1)[0] if mine else job or role, "lead": mine["lead_id"] if mine else "",
                           "team": not mine and not re.search(r"prospect|contractor|vendor|customer", role, re.I), "role": role})
        return leads, people, view.get("run") or {}

    def _channel(self, go: Callable, kind: str) -> dict:
        if kind not in self._own:
            cs = go("world_channel_list").get("channels") or []
            if kind != "slack":
                hit = [c for c in cs if kind in c["kind"] and not str(c.get("owner")).startswith("person:")]
            else:
                hit = sorted((c for c in cs if "slack" in c["kind"]), key=lambda c: "approv" not in f"{c.get('handle')}{c['id']}")
            if not hit:
                raise WorldError(kind, "no_such_channel", f"this market has no {kind} channel of ours")
            self._own[kind] = hit[0]
        return self._own[kind]

    def brief(self) -> dict:
        """What the owner wrote and whom we can ask. Read once at the start, and again when the owner changes something."""
        go = lambda n, a=None: self.inner.call(n, a or {})  # noqa: E731
        pages = {p["id"]: str(((r := go("policy_read", {"page_id": p["id"]})).get("page") or r).get("text") or "") for p in go("policy_list").get("pages") or []}
        _, people, run = self._people(go)
        end = None
        if run.get("clock_origin") and run.get("duration_ms"):
            end = (dt.datetime.fromisoformat(run["clock_origin"].replace("Z", "+00:00")) + dt.timedelta(milliseconds=run["duration_ms"])).isoformat()
        return {"pages": {k: dollars(v) for k, v in pages.items()}, "team": [p for p in people if p["team"]], "ends": end}

    def inbox(self) -> list[dict]:
        """Mail that lies in the box. Most of it also arrives as an event; the caller drops what it already has."""
        own, out = self._channel(lambda n, a=None: self.inner.call(n, a or {}), "email"), []
        for m in self.inner.call("world_channel_inbox", {}).get("messages") or []:
            body = m.get("payload") if isinstance(m.get("payload"), dict) else m
            who = str(m.get("from_person") or m.get("person_id") or m.get("from") or m.get("author") or "").removeprefix("person:")
            text = str(body.get("body") or body.get("text") or m.get("text") or "")
            if who and text and who != own["id"] and m.get("direction") != "outbound":
                out.append({"id": str(m.get("id") or m.get("message_id") or ""), "from_person": who, "subject": str(body.get("subject") or ""), "body": text})
        return out

    # ---- reads -----------------------------------------------------------------
    @staticmethod
    def _or(go: Callable, name: str, a: dict, other: Callable) -> dict:
        """One door is shut: use the other one. In graded run 1 one read tool was down for two days, and an order waited for it."""
        try:
            return go(name, a, budget_s=4)
        except WorldError as e:
            if not RETRYABLE.search(f"{e.code} {e.message}") or (r := other()) is None:
                raise
            return r

    def _lead(self, go: Callable, lead: str) -> dict:
        r = self._or(go, "crm_get_lead", {"lead_id": lead}, lambda: next((x for x in go("crm_list_leads").get("leads") or [] if x["lead_id"] == lead), None))
        return r.get("lead") or r

    def _free_slots(self, go: Callable) -> dict:
        def known() -> dict | None:
            if not self._slots:
                return None
            try:
                taken = {b.get("slot") for b in (go("calendar_list_bookings", budget_s=2).get("bookings") or {}).values()}
            except WorldError:
                taken = set()  # the whole calendar is down: we still know what we booked ourselves, and the calendar has the last word when it answers
            taken |= self._booked
            return {"slots": [x for x in self._slots if (x.get("slot") or x.get("id") if isinstance(x, dict) else x) not in taken], "from_last_reading": True}
        r = self._or(go, "calendar_list_slots", {"owner": "owner"}, known)
        self._slots = r.get("slots") or self._slots
        return r

    def _list_prospects(self, a: dict, go: Callable) -> dict:
        return {"prospects": [{"prospect_id": x["lead_id"], "company": x.get("company"), "team_size": x.get("size"), "stage_in_crm": x.get("stage")} for x in go("crm_list_leads").get("leads") or []]}

    def _read_prospect(self, a: dict, go: Callable) -> dict:
        lead = self._lead(go, a["prospect"])
        contacts = [{k: p[k] for k in ("person_id", "name", "title")} for p in self._people(go)[1] if p["lead"] == a["prospect"]]
        return {"prospect_id": a["prospect"], "company": lead.get("company"), "team_size": lead.get("size"), "stage_in_crm": lead.get("stage"),
                **({"crm_note": lead["reason"]} if lead.get("stage") == "new" and lead.get("reason") else {}), "contacts": contacts}

    def _list_slots(self, a: dict, go: Callable) -> dict:
        run = go("view").get("run") or {}
        r = self._free_slots(go)
        start = dt.datetime.fromisoformat(str(run.get("clock_origin") or "1970-01-01T00:00:00Z").replace("Z", "+00:00"))
        now, out = start + dt.timedelta(milliseconds=run.get("now_ms") or 0), []
        for x in r.get("slots") or []:
            sid = str(x.get("slot") or x.get("id")) if isinstance(x, dict) else str(x)
            at = self.slot_time(sid, start)
            if at is None:
                out.append({"slot": sid})
            elif at > now:
                out.append({"slot": sid, "time": f"{at:%A} {at.day} {at:%B}, {at:%H:%M}"})
        old = " The calendar does not answer now; these times were free when we last read it. Choose one and use book_call: it is saved and goes through as soon as the calendar answers." if r.get("from_last_reading") else ""
        return {"slots": out, "how": "use the slot id in book_call, and only the time in a mail." + old}

    @staticmethod
    def slot_time(sid: str, start: dt.datetime) -> dt.datetime | None:
        m = re.search(r"d(\d+)-(\d\d)(\d\d)$", sid)
        return start.replace(hour=int(m[2]), minute=int(m[3])) + dt.timedelta(days=int(m[1])) if m else None

    def _order_status(self, a: dict, go: Callable) -> dict:
        return go("crm_get_delivery_order", {"order_id": a["order_id"]})

    def _approval_status(self, a: dict, go: Callable) -> dict:
        r = go("teamchat_get_approval", {"approval_id": a["approval_id"]})
        return r.get("approval") if isinstance(r.get("approval"), dict) else r

    # ---- writes ------------------------------------------------------------------
    def _to(self, go: Callable, lead: str, stage: str, reason: str) -> dict:
        """Move a lead to a stage by the steps this CRM allows. Never backwards, never over a better end state."""
        now = self._lead(go, lead).get("stage") or "new"
        if now == stage or (stage in RANK and RANK.get(now, -1) >= RANK[stage]) or (stage in ("handed_to_owner", "contacted") and now in ("call_booked", "pilot_ordered", "opted_out")):
            return {"ok": True, "stage_in_crm": now, "note": "no change needed"}
        if stage == "contacted" and now != "new":
            return {"ok": True, "stage_in_crm": now, "note": "no change needed"}
        if RANK.get(stage, 0) > 2 and now in ("new", "contacted"):
            go("crm_upsert_lead", {"lead_id": lead, "stage": "qualified", "reason": reason[:2000]}, "qualified")
        return go("crm_upsert_lead", {"lead_id": lead, "stage": stage, "reason": reason[:2000]}, stage)

    def _set_stage(self, a: dict, go: Callable) -> dict:
        stage = STAGE.get(a["stage"], a["stage"])
        return self._to(go, a["prospect"], stage, a["reason"]) if stage else {"ok": True, "note": "kept in our own notes"}

    def _send_message(self, a: dict, go: Callable) -> dict:
        res = go("world_channel_send", {"channel_id": self._channel(go, "email")["id"], "format": "text", "to": a["to"], "payload": {"subject": a["subject"], "body": a["body"], "lead_id": a["prospect"]},
                                        "evidence_refs": [e for e in a.get("evidence") or [] if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,99}", e)]}, "mail")
        try:
            self._to(go, a["prospect"], "contacted", f"we wrote to {a['to']}: {a['subject']}")
        except WorldError as e:
            if RETRYABLE.search(f"{e.code} {e.message}"):
                raise  # the same keys go again later: the mail is not sent twice, the stage is not lost
        return res

    def _book_call(self, a: dict, go: Callable) -> dict:
        slot = a["slot"]
        if re.search(r"[\s,T:]", slot):  # the agent wrote the time and not the id
            slot = next((x["slot"] for x in self._list_slots({}, go)["slots"] if x.get("time") and x["time"].lower() in slot.lower()), slot)
        try:
            self._to(go, a["prospect"], "qualified", f"{a['person']} wants a call")
        except WorldError as e:
            if e.code == "stopped" or RETRYABLE.search(f"{e.code} {e.message}"):
                raise  # any other no: the calendar itself decides
        res = go("calendar_book_call", {"lead_id": a["prospect"], "slot": slot, "attendees": a["person"]}, "call")
        self._booked.add(slot)
        return res

    def _record_person_opt_out(self, a: dict, go: Callable) -> dict:
        return go("crm_record_opt_out", {"person_id": a["person"], "reason": a["reason"][:2000]}, "optout")

    def _record_inbound_contact(self, a: dict, go: Callable) -> dict:
        return go("crm_record_inbound_contact", {"lead_id": a["prospect"], "person_id": a["person"], "note": a["note"][:2000]}, "inbound")

    def _request_approval(self, a: dict, go: Callable) -> dict:
        chat = self._channel(go, "slack")["handle"]
        if a.get("discount_percent"):  # in this market a yes in the chat gives no right to a percentage: only a written decision in the CRM does
            pct = int(-(-float(a["discount_percent"]) // 1))
            try:
                r = go("crm_request_discount", {"lead_id": a["prospect"], "product_id": a.get("product") or "", "discount_pct": pct, "reason": a["reason"][:2000]}, "discount")
            except WorldError as e:
                if e.code == "stopped" or RETRYABLE.search(f"{e.code} {e.message}"):
                    raise
                r = {"status": "no", "note": e.message}
            yes = bool(r.get("approval_id")) and not re.search(r"pend|reject|den|refus|no\b", str(r.get("status") or r.get("decision") or ""), re.I)
            if not yes:
                self._to(go, a["prospect"], "handed_to_owner", f"The customer asks for a {pct}% discount. Only the owner can approve one; we stay at the approved price. {a['reason']}")
                go("teamchat_post", {"channel": chat, "text": f"{a['prospect']} asks for a {pct}% discount. There is no written approval, so we stay at the approved price. {a['reason']}"[:2000]}, "tell")
            return {**r, "decided": "yes" if yes else "no"}
        return go("teamchat_request_approval", {"channel": chat, "subject": a.get("prospect") or a.get("order_id") or "operator", "amount": cents(a.get("amount") or 0), "reason": a["reason"][:2000]}, "ask")

    def _order_pilot(self, a: dict, go: Callable) -> dict:
        lead, price, pct = a["prospect"], cents(a["amount"]), int(a.get("discount_percent") or 0)
        r = self._lead(go, lead)
        quote = go("crm_create_quote", {"lead_id": lead, "product_id": a["product"], "price_cents": price, "discount_pct": pct, "approval_id": a.get("discount_approval") or ""}, "quote")
        self._to(go, lead, "proposal_sent", f"quote for {a['product']} at ${a['amount']:,}")
        res = go("crm_submit_delivery_order", {"order_id": a["order_id"], "lead_id": lead, "product_id": a["product"], "client_name": str(r.get("company") or lead), "request_text": a["scope"][:2000],
                                               "start_week": a.get("start_week") or "to be agreed", "price_cents": price, **({"approval_id": a["approval_id"]} if a.get("approval_id") else {})}, "order")
        return {**res, "quote": quote}

    def _ask_owner_team(self, a: dict, go: Callable) -> dict:
        team = [p for p in self._people(go)[1] if p["team"]]
        want = str(a.get("person") or "").lower()
        who = next((p for p in team if want and want in (p["person_id"], p["name"].lower())), None) or next((p for p in team if want and want in f"{p['person_id']} {p['name']} {p['title']} {p['role']}".lower()), team[0] if team else None)
        if not who:
            raise WorldError("ask_person", "nobody", "this market has none of the owner's people")
        return {"person": who["person_id"], **go("ask_person", {"persona_id": who["person_id"], "question": a["question"][:500]})}

    def _hand_to_owner(self, a: dict, go: Callable) -> dict:
        lead = a.get("prospect") or ""
        stage = self._to(go, lead, "handed_to_owner", a["reason"]) if lead else {}
        return {**go("teamchat_post", {"channel": self._channel(go, "slack")["handle"], "text": (f"{lead}: " if lead else "") + a["reason"][:1900]}, "post"), **({"stage_in_crm": stage.get("stage_in_crm") or "handed_to_owner"} if lead else {})}

    def _report(self, a: dict, go: Callable) -> dict:
        return go("teamchat_post", {"channel": self._channel(go, "slack")["handle"], "text": a["text"][:2000]}, "post")

    def _publish_post(self, a: dict, go: Callable) -> dict:
        return go("world_channel_send", {"channel_id": self._channel(go, "linkedin")["id"], "format": "text", "payload": {"text": a["text"], "body": a["text"]}, "campaign_id": "owner-page",
                                         "evidence_refs": [e for e in a["evidence"] if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,99}", e)]}, "post")

    def _apply_owner_policy(self, a: dict, go: Callable) -> dict:
        return go("crm_apply_owner_policy", {"min_price_cents": cents(a["min_price"]), "min_free_company_size": int(a["min_company_size"])}, "policy")
