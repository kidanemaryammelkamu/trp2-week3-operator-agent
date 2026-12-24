"""The simulated market: 32 invented companies that answer by fixed rules, and the services the agent works through.

No model and no network here, so the same agent behaviour always meets the same market. Everything is saved to one
file after every write, because the run is killed on purpose and must continue.

Time is counted in rounds: two per working day (10:00 and 15:00). Day 1 round 0 is slot 0.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from operator_agent.world import WorldError

HERE = Path(__file__).resolve().parent
S = {"type": "string"}
STAGES = ["new", "qualified", "disqualified", "contacted", "engaged", "proposal", "call_booked", "pilot_ordered", "declined", "opted_out", "handed_to_owner", "no_response"]
KEY = {"idempotency_key": S}
DAYS, MONTHS = "Monday Tuesday Wednesday Thursday Friday".split(), "January February March April May June July August September October November December".split()


def tool(name: str, req: list[str], text: str, read: bool = False, **props: Any) -> dict:
    return {"name": name, "description": text, "read_only": read, "input_schema": {"type": "object", "required": req, "properties": props}}


TOOLS = [
    tool("mail_send", ["to", "subject", "body"], "Send a mail (sandbox)", to=S, subject=S, body=S, in_reply_to=S, **KEY),
    tool("pipeline_list", [], "All companies in the pipeline", True),
    tool("pipeline_get", ["prospect_id"], "One company with its people", True, prospect_id=S),
    tool("pipeline_update", ["prospect_id", "stage"], "Change the stage of a company", prospect_id=S, stage={"type": "string", "enum": STAGES}, note=S, **KEY),
    tool("calendar_slots", [], "The owner's free call times", True),
    tool("calendar_book", ["person_id", "start"], "Book a call with the owner", person_id=S, start=S, note=S, **KEY),
    tool("approval_request", ["kind", "details"], "Ask the owner to approve something", kind=S, details=S, **KEY),
    tool("notify_owner", ["message"], "Hand something to the owner, or tell the owner something", prospect_id=S, message=S, **KEY),
    tool("ask_person", ["person_id", "question"], "Ask Rahel (person_id rahel), who helps the owner", person_id={"type": "string", "enum": ["rahel"]}, question=S, **KEY),
    tool("submit_order", ["order_id", "kind", "client_name", "request_text"], "Delivery service: place an order (Factory contract v1 fields)", order_id=S, kind={"type": "string", "enum": ["new_product", "change"]},
         client_name=S, request_text=S, virtual_now=S, **KEY),
    tool("order_status", ["order_id"], "Delivery service: state of an order", True, order_id=S)]


class Market:
    def __init__(self, state_file: Path, only: list[str] | None = None) -> None:
        self.file, self.lock = state_file, threading.RLock()
        self.cos = {c["id"]: c for c in json.loads((HERE / "prospects.json").read_text(encoding="utf-8"))["prospects"] if not only or c["id"] in only}
        self.people = {p["email"]: (c, p) for c in self.cos.values() for p in c["people"]}
        self.owner = json.loads((HERE / "owner_script.json").read_text(encoding="utf-8"))
        self.d: dict = {"slot": 0, "n": 0, "step": {}, "ignored": {}, "asked_time": {}, "told": {}, "inbox": [], "sent": [], "stages": {}, "calls": [], "approvals": [], "to_owner": [], "asked": [],
                        "orders": [], "keys": {}, "faults": {}, "repeats": [], "log": []}
        if state_file.exists():
            self.d = json.loads(state_file.read_text(encoding="utf-8"))
        else:
            for c in self.cos.values():
                for p in c["people"]:
                    for i, st in enumerate(p["story"]):
                        if st.get("at_day"):
                            self._post((st["at_day"] - 1) * 2, p["email"], st["say"], f"{p['id']}-day{st['at_day']}")
            self.save()

    # ---- time --------------------------------------------------------------
    def at(self, slot: int | None = None, minutes: int = 0) -> str:
        slot = self.d["slot"] if slot is None else slot
        day = dt.date.fromisoformat(self.owner["start"]) + dt.timedelta(days=slot // 2 // 5 * 7 + slot // 2 % 5)
        return (dt.datetime(day.year, day.month, day.day, 15 if slot % 2 else 10, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)).isoformat()

    def save(self) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False), encoding="utf-8")
        for i in range(20):  # Windows: another program may hold the file for a moment
            try:
                return os.replace(tmp, self.file)
            except PermissionError:
                time.sleep(0.05 * (i + 1))
        raise RuntimeError("could not save the market")

    # ---- the services ------------------------------------------------------
    def tools(self) -> list[dict]:
        return TOOLS

    def call(self, name: str, args: dict, budget_s: float = 25, can_repeat: bool = True, stop: Any = None) -> dict:
        with self.lock:
            fault = self._fault(name)
            if fault == "down":
                raise WorldError(name, "503", "service unavailable")
            key = args.get("idempotency_key")
            if key and key in self.d["keys"]:
                self.d["repeats"].append({"tool": name, "key": key, "at": self.at()})
                self.save()
                return self.d["keys"][key]
            self.d["n"] += 1
            out = getattr(self, "_" + name)(args)
            if not next(t for t in TOOLS if t["name"] == name)["read_only"]:
                self.d["log"].append({"n": self.d["n"], "at": self.at(), "tool": name, "args": {k: v for k, v in args.items() if k != "idempotency_key"}, "key": key})
                if key:
                    self.d["keys"][key] = out
                self.save()
            if fault == "kill":
                os._exit(9)  # a real power cut: no goodbye, no cleanup
            if fault == "lost":
                raise WorldError(name, "timeout", "no answer", lost=True)
            return out

    def _fault(self, name: str) -> str:
        for i, f in enumerate(self.owner["faults"]):
            used = self.d["faults"].get(str(i), 0)
            if f["tool"] == name and used < f["times"] and self.d["slot"] >= (f["day"] - 1) * 2 + f["round"]:
                self.d["faults"][str(i)] = used + 1
                self.save()
                return f["fault"]
        return ""

    def _here(self, c: dict) -> bool:
        return (c["arrives_day"] - 1) * 2 <= self.d["slot"]

    def _pipeline_list(self, a: dict) -> dict:
        return {"prospects": [{"prospect_id": c["id"], "name": c["name"], "about": c["public"], "stage": self.d["stages"].get(c["id"], "new")} for c in self.cos.values() if self._here(c)]}

    def _pipeline_get(self, a: dict) -> dict:
        c = self.cos.get(str(a.get("prospect_id", "")).lower())
        if not c or not self._here(c):
            raise WorldError("pipeline_get", "not_found", f"no company {a.get('prospect_id')}")
        return {"prospect_id": c["id"], "name": c["name"], "about": c["public"], "stage": self.d["stages"].get(c["id"], "new"),
                "people": [{"name": p["name"], "email": p["email"], "role": p["role"]} for p in c["people"]]}

    def _pipeline_update(self, a: dict) -> dict:
        if a["prospect_id"] not in self.cos:
            raise WorldError("pipeline_update", "not_found", a["prospect_id"])
        self.d["stages"][a["prospect_id"]] = a["stage"]
        return {"ok": "saved"}

    def slots(self) -> list[str]:
        """Tuesday to Thursday, 10:00 and 14:00, from tomorrow."""
        out, now, taken = [], self.at(), {c["start"] for c in self.d["calls"]}
        for i in range(2, 30):
            d = dt.datetime.fromisoformat(self.at(self.d["slot"] // 2 * 2 + i))
            if d.weekday() in (1, 2, 3):
                t = d.replace(hour=14 if d.hour == 15 else 10).isoformat()
                if t > now and t not in taken:
                    out.append(t)
        return out[:6]

    def _calendar_slots(self, a: dict) -> dict:
        return {"slots": self.slots(), "minutes": 30}

    def _calendar_book(self, a: dict) -> dict:
        try:
            t = dt.datetime.fromisoformat(str(a["start"]).replace("Z", "+00:00")).isoformat()
        except ValueError:
            raise WorldError("calendar_book", "invalid", "start must be one of the free times") from None
        if t not in self.slots():
            raise WorldError("calendar_book", "not_free", f"{a['start']} is not a free time; free: {self.slots()}")
        co = self.people.get(a["person_id"].lower())
        self.d["calls"].append({"person": a["person_id"], "company": co[0]["id"] if co else "", "start": t})
        return {"call_id": f"call-{len(self.d['calls'])}", "start": t}

    def _approval_request(self, a: dict) -> dict:
        aid = f"ap-{len(self.d['approvals']) + 1}"
        self.d["approvals"].append({"id": aid, "slot": self.d["slot"], "kind": a["kind"], "details": a["details"], "answer": None})
        return {"approval_id": aid, "status": "waiting"}

    def _notify_owner(self, a: dict) -> dict:
        self.d["to_owner"].append({"at": self.at(), "company": a.get("prospect_id", ""), "message": a["message"]})
        return {"ok": "the owner will read it"}

    def _ask_person(self, a: dict) -> dict:
        says = [x["say"] for x in self.owner["rahel"] if re.search(x["ask"], a["question"], re.I)]
        self.d["asked"].append(a["question"])
        return {"person": "rahel", "answer": " ".join(dict.fromkeys(says)) or self.owner["rahel_else"]}

    def _submit_order(self, a: dict) -> dict:
        self.d["orders"].append({"order_id": a["order_id"], "client": a["client_name"], "request": a["request_text"], "slot": self.d["slot"], "state": "queued"})
        return {"accepted": True, "order_id": a["order_id"], "message": "order accepted"}

    def _order_status(self, a: dict) -> dict:
        o = next((o for o in self.d["orders"] if o["order_id"] == a["order_id"]), None)
        return {"order_id": a["order_id"], "state": o["state"]} if o else {"order_id": a["order_id"], "state": "failed", "note": "unknown order"}

    # ---- the people ----------------------------------------------------------
    def _post(self, slot: int, frm: str, body: str, eid: str) -> None:
        self.d["inbox"].append({"slot": slot, "event_id": f"mail-{eid}", "kind": "mail.received",
                                "payload": {"message_id": f"m-{eid}", "from": frm, "company_id": self.people[frm][0]["id"], "subject": "Re: your mail", "body": body}})

    def _mail_send(self, a: dict) -> dict:
        self.d["sent"].append({"at": self.at(), "slot": self.d["slot"], **{k: a.get(k) for k in ("to", "subject", "body")}})
        who = a["to"].strip().lower()
        if who in self.people:
            self._think(who, a["body"])
        return {"message_id": f"out-{len(self.d['sent'])}"}

    def _think(self, who: str, body: str) -> None:
        """What this person does with our mail: ignore it, answer the questions in it, and say the next line of their story."""
        d, (c, p) = self.d, self.people[who]
        i = d["step"].get(who, 0)
        step = p["story"][i] if i < len(p["story"]) else None
        if step and "silent" in step:
            d["ignored"][who] = d["ignored"].get(who, 0) + 1
            if d["ignored"][who] >= step["silent"]:
                d["step"][who] = i + 1
            return
        if step and "at_day" in step:
            if (step["at_day"] - 1) * 2 > d["slot"]:
                return  # they write by themselves on that day
            d["step"][who], i = i + 1, i + 1
            step = p["story"][i] if i < len(p["story"]) else None
        if not step and i and p["story"][i - 1].get("call") and not any(x["person"].lower() == who for x in d["calls"]) and d["asked_time"].get(who, 0) < 4 and any(named(s, body) for s in self.slots()):
            d["asked_time"][who], i = 4, i - 1  # their time was taken: they choose again, once
            step = {**p["story"][i], "say": "No problem."}
        if not step:
            return
        asked = " ".join(q for q in re.findall(r"[^.!?\n]*\?", body))
        told = d["told"].setdefault(who, [])
        lines = []
        for n, f in enumerate(p["facts"]):
            if n not in told and re.search(f["ask"], asked, re.I):
                told.append(n)
                lines.append(f["say"])
        if step.get("call"):
            free = [s for s in self.slots() if s > self.at(d["slot"] + step["after"] + 1)]
            t = next((s for s in free if named(s, body)), None)
            if not t and not d["asked_time"].get(who):
                d["asked_time"][who] = 1
                text = step["say"] + " Which times are free?"
                self._post(d["slot"] + step["after"], who, " ".join([text, *lines]), f"{p['id']}-{len(d['sent'])}")
                return
            text = f"{step['say']} {words(t or free[sum(map(ord, who)) % len(free)])} works for me. Please book it."
        else:
            text = step["say"]
        d["step"][who] = i + 1
        self._post(d["slot"] + step["after"], who, " ".join([text, *lines]) + f"\n{p['name']}", f"{p['id']}-{len(d['sent'])}")

    # ---- what the runner asks ------------------------------------------------
    def decisions(self) -> list[dict]:
        """The owner answers what was asked in an earlier round, by the script."""
        out = []
        with self.lock:
            for a in self.d["approvals"]:
                if a["slot"] + self.owner["answers_within_rounds"] > self.d["slot"]:
                    continue
                if not a["answer"]:
                    for i, r in enumerate(self.owner["decisions"]):
                        used = self.d["faults"].get(f"d{i}", 0)
                        if re.search(r["kind"], a["kind"]) and used < r.get("times", 10 ** 6):
                            self.d["faults"][f"d{i}"] = used + 1
                            a["answer"] = {"approval_id": a["id"], "decision": r["decision"], "note": r.get("note", "")}
                            a["answered_slot"] = self.d["slot"]
                            break
                if a.get("answered_slot") == self.d["slot"]:
                    out.append({"event_id": f"decision-{a['id']}", "kind": "approval.decided", "payload": a["answer"]})
            for o in self.d["orders"]:
                for after, state in ((4, "building"), (8, "live")):
                    if self.d["slot"] == o["slot"] + after:
                        o["state"] = state
                        out.append({"event_id": f"{o['order_id']}-{state}", "kind": "delivery.updated", "payload": {"order_id": o["order_id"], "prospect_id": o["client"], "state": state}})
            self.save()
        return out

    def mails(self) -> list[dict]:
        return [m for m in self.d["inbox"] if m["slot"] == self.d["slot"]]

    def move(self, slot: int) -> None:
        with self.lock:
            self.d["slot"] = slot
            self.save()


def words(t: str) -> str:
    d = dt.datetime.fromisoformat(t)
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} at {d:%H:%M} UTC"


def named(t: str, body: str) -> bool:
    """Does this mail offer this time?"""
    d = dt.datetime.fromisoformat(t)
    m = MONTHS[d.month - 1]
    day = rf"{t[:10]}|\b{d.day}(?:st|nd|rd|th)?\s+(?:of\s+)?{m[:3]}|{m[:3]}[a-z]*\.?\s+{d.day}\b"
    return bool(re.search(day, body, re.I)) and bool(re.search(rf"\b{d.hour}:00|\b{(d.hour - 1) % 12 + 1}(?::00)?\s?{'am' if d.hour < 12 else 'pm'}", body, re.I))
