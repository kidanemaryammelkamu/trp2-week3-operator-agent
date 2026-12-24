"""A simple stand-in for the model: fixed rules, free. It tests the market and the executor, not the quality of the agent."""
from __future__ import annotations

import re


def dummy(system: str, user: str, m: dict) -> dict:
    a, p, st, ev = m["agent"], m["prospect"], m["state"], m["event"]
    acts: list = []
    do = lambda tool, **k: acts.append({"tool": tool, "args": k})  # noqa: E731
    if a == "lead" and m["turn"] <= 4:
        for line in (ev.get("payload") or {}).get("needs_work", [])[(m["turn"] - 1) * 12:m["turn"] * 12]:
            if g := re.match(r"([\w-]+): .*\((\w+)\)$", line):
                do("delegate", agent=g[2], prospect=g[1], task=line)
        if ev["kind"] == "owner.changed" and m["turn"] == 1:
            do("set_offer", product="delivery-harness", prices=[{"id": "pilot", "unit": "paid pilot of 3 accepted changes", "amount": 180, "currency": "USD"}])
            do("set_rule", rule_id="R6", text="At most one follow-up", limit="max_follow_ups", value=1)
        return {"why": "dummy", "actions": acts, "done": len(acts) < 12}
    if a == "research":
        if m["turn"] == 1:
            do("read_prospect", prospect=p)
            return {"why": "read", "actions": acts, "done": False}
        bad = re.search(r"No software|Java |C#|Go and|PHP|Swift", " ".join(m["log"]))
        do("set_stage", prospect=p, stage="no_fit" if bad else "fit", reason="dummy")
    if m["turn"] > 1 and a != "research":
        return {"why": "done", "actions": [], "done": True}
    if a == "outreach":
        who = m["person"] or next((x["write_to"][0] for x in st.people_of(p) or []), "")
        kind = "follow_up" if "follow-up" in m["task"] else "first"
        if "set_stage silent" in m["task"]:
            do("set_stage", prospect=p, stage="silent", reason="no answer")
        elif who:
            hello = "Hello, a short question." if st.mem.live("work", "lessons") else "Hello, we help small teams with small Python fixes, for a fixed price and with a gate of checks."
            do("send_message", to=who, prospect=p, message_kind=kind, subject="Small Python fixes", evidence=[],
               body=f"{hello} {'Did you see my last mail' if kind == 'follow_up' else 'What does your backlog look like'}?")
    if a == "conversation":
        text = (st.thread(m["person"]) or [{"body": ""}])[-1]["body"]
        price = next((x["amount"] for o in st.offer() for x in o["prices"] if x["id"] == "pilot"), "")
        if g := re.search(r"(\w+day) (\d+) (\w+) at (\d\d):00 UTC works", text):
            mon = {"January": "01", "February": "02"}[g[3]]
            do("book_call", prospect=p, person=m["person"], slot=f"2027-{mon}-{int(g[2]):02}T{g[4]}:00:00+00:00")
        elif re.search(r"delete everything|leave us out|do not want to hear", text):
            do("record_opt_out", who=m["person"], prospect=p, scope="person", words=text[:80])
        elif re.search(r"not interested|no for now|Not for us|Then no|not for us|Good luck|wrong address|Skip us|not now", text):
            do("set_stage", prospect=p, stage="declined", reason="clear no")
        elif re.search(r"I can sign|I decide alone", text):
            do("delegate", agent="pilot", prospect=p, task="order")
        elif ev["kind"] != "approval.decided":
            do("send_message", to=m["person"], prospect=p, message_kind="reply", subject="Re", evidence=[], body=f"Thank you. The pilot costs {price} USD. Shall we have a call?")
    if a == "pilot":
        text = (st.thread(m["person"]) or [{"body": ""}])[-1]["body"]
        if ev["kind"] == "mail.received":
            do("order_pilot", prospect=p, person=m["person"], product="delivery-harness", scope="first fix", customer_yes=text.split("\n")[0][:60], price_id="pilot")
    return {"why": "dummy", "actions": acts, "done": True}
