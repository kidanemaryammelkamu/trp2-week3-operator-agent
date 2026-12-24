"""A tiny market for tests: same kinds of service as Sim Hours, with OTHER tool names, and faults on demand. No model, no network."""
from __future__ import annotations

from operator_agent.world import WorldError

S = {"type": "string"}


def tool(name, req, read=False, **props):
    return {"name": name, "description": name, "read_only": read, "input_schema": {"type": "object", "required": req, "properties": props}}


class SmallMarket:
    def __init__(self, with_keys: bool = True) -> None:
        k = {"idempotency_key": S} if with_keys else {}
        self._tools = [
            tool("mail_send", ["to", "subject", "body"], to=S, subject=S, body=S, in_reply_to=S, **k),
            tool("pipeline_list", [], True), tool("pipeline_get", ["prospect_id"], True, prospect_id=S),
            tool("pipeline_update", ["prospect_id", "stage"], prospect_id=S, stage={"type": "string", "enum": ["contacted", "engaged", "call_booked", "declined", "opted_out", "pilot_ordered", "handed_to_owner", "new", "no_response"]}, note=S, **k),
            tool("calendar_slots", [], True), tool("calendar_book", ["person_id", "start"], person_id=S, start=S, **k),
            tool("approval_request", ["kind", "details"], kind=S, details=S, **k),
            tool("submit_order", ["product", "scope"], product=S, scope=S, quantity={"type": "number"}, **k), tool("order_status", ["order_id"], True, order_id=S)]
        self.sent, self.log, self.faults, self.seen, self.n = [], [], {}, {}, 0

    def tools(self):
        return self._tools

    def call(self, name, args, budget_s=25, can_repeat=True, stop=None):
        fault = self.faults.pop(name, None)
        if fault == "down":
            raise WorldError(name, "503", "service unavailable")
        key = args.get("idempotency_key")
        if key and key in self.seen:
            return self.seen[key]
        self.n += 1
        self.log.append((name, args))
        if name == "mail_send":
            self.sent.append(args)
        out = {"approval_request": {"approval_id": f"ap{self.n}"}, "mail_send": {"message_id": f"m{self.n}"}, "submit_order": {"order_id": f"o{self.n}"},
               "calendar_slots": {"slots": ["2027-01-06T10:00:00+00:00"]}}.get(name, {"ok": "saved"})
        if key:
            self.seen[key] = out
        if fault == "lost":  # it happened, but the answer never came back
            raise WorldError(name, "timeout", "no answer", lost=True)
        if fault == "crash":
            raise KeyboardInterrupt("power cut")
        return out
