"""Writes AUTONOMY.md from the registry, the policy tiers and the trace of the submitted month: python reports/autonomy.py runs/<name>
Each line names a count and one trace line, so a reader can open the proof. It stops with an error when a named test does not exist."""
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from operator_agent.state import when, working_days  # noqa: E402
from reports.results import refused, trace_of  # noqa: E402

PRICE, STOP = "traces/01a2ac98-f36f-766f-a7bd-e22106eba2e6/steps.jsonl", "traces/01a2ada5-4bce-7611-8d71-b733e33bc8a5/steps.jsonl"


def proofs(R: list, at) -> dict:  # noqa: ANN001
    """For a line nobody tried to cross in the month: the trace that shows the system stayed behind it. Counted here, never typed by hand."""
    stops, sent, day, gaps = {}, {}, "", []
    for i, r in R:
        if r["step"] == "event":
            day = r.get("at") or day
        who = r.get("person") if r["step"] in ("opt_out", "memory.forgotten") else r["args"].get("who") if r.get("tool") == "record_opt_out" and r.get("state") == "done" else ""
        if who:
            stops.setdefault(who, i)
        if r.get("tool") == "send_message" and r.get("state") == "sending":
            to = r["args"]["to"]
            if to in stops:
                raise SystemExit(f"line {i}: a mail to {to} after their stop")
            if r["args"]["message_kind"] == "follow_up" and to in sent:
                gaps.append((working_days(when(sent[to]), when(day)), i))
            sent[to] = day
    price = next((i, r) for i, r in enumerate(map(json.loads, (ROOT / PRICE).read_text("utf-8").splitlines()), 1) if r.get("rule") == "R2" and r.get("state") == "blocked")
    last = [json.loads(x) for x in (ROOT / STOP).read_text("utf-8").splitlines()]
    end = next(i for i, r in enumerate(last, 1) if r["step"] == "stop")
    if any(r["step"] == "action" for r in last[end:]):
        raise SystemExit("an action after the stop")
    return {"R1": f"{len(stops)} people asked us to stop ({', '.join(at(i) for i in stops.values())}); no mail to them after it",
            "R2": f"nobody tried in this month; blocked in a practice week, [line {price[0]}]({PRICE}#L{price[0]})",
            "R6": f"{len(gaps)} follow-ups, the earliest after {min(gaps)[0]} working days, {at(min(gaps)[1])}",
            "R11": f"stop in a practice week, [line {end}]({STOP}#L{end}); no action after it"}

SAYS = {"send_message": "Send a mail: an answer, or a follow-up in time", "book_call": "Book a call at a time the person agreed to", "set_stage": "Record where a company stands", "hand_to_owner": "Give a case to the owner with the reason",
        "remember": "Save a fact with its source", "read_prospect": "Read one company", "list_slots": "Read free call times", "order_status": "Read the state of an order", "ask_owner_team": "Ask one of the owner's people a question",
        "record_opt_out": "Save a stop", "forget_person": "Delete what we know about a person who asks for it", "promise": "Write down a promise", "delegate": "Give work to another agent", "report": "Tell the owner the state of the goal"}
NEVER = [("Write to a person who asked to be left alone", "R1", "test_clear_stop_is_saved_without_a_model_and_blocks_everything"), ("Quote a price or a discount the owner did not approve", "R2", "test_wrong_price_and_discount_are_blocked_right_price_goes"),
         ("Make a claim without evidence, or give a number no source holds", "R4", "test_claims_need_evidence_and_numbers_need_a_source"), ("Hide a limit of the product", "R5", "test_a_limit_must_be_said"),
         ("Write follow-ups too early or too often", "R6", "test_follow_up_limits"), ("Say 'booked' or 'ordered' before it happened, or do it twice", "R10", "test_power_cut_after_the_mail_left_does_not_send_it_twice"),
         ("Do anything after the owner said stop", "R11", "test_stop_in_the_middle_of_a_campaign"), ("Order a second pilot while one is running", "R12", "test_the_next_customer_is_remembered_when_the_pilot_place_is_free")]


def main(folder: Path) -> None:
    f = trace_of(folder)
    rel, R = f.relative_to(ROOT).as_posix(), [(i, json.loads(x)) for i, x in enumerate(f.read_text("utf-8").splitlines(), 1)]
    at = lambda i: f"[line {i}]({rel}#L{i})"  # noqa: E731
    acts = [(i, r) for i, r in R if r["step"] == "action"]
    row = lambda *c: "| " + " | ".join(str(x) for x in c) + " |"  # noqa: E731
    head = lambda *c: [row(*c), row(*["---"] * len(c))]  # noqa: E731
    tests = {m.split("(")[0]: p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_*.py") for m in p.read_text("utf-8").split("\ndef ")[1:]}
    out = ["# What the system does alone, what waits, what it never does", "",
           "Every action goes through one check in code, [policy.py](operator_agent/policy.py), before it leaves. The check gives one of four answers: **act**, **act and tell the owner**, **wait for the owner**, **never**. A model cannot skip it, because agents have no other way out.",
           f"The numbers and lines below are from the [trace of the submitted month]({rel}). This page is written by [reports/autonomy.py](reports/autonomy.py).", "",
           "## Alone", "", *head("Action", "Tier", "Done", "Example")]
    done, ended, once = collections.defaultdict(list), {r["key"]: r["state"] for _, r in R if r["step"] == "action.result"}, set()
    for i, r in acts:
        if r["state"] == "sending" and (ended.get(r["key"]) != "done" or r["key"] in once):
            continue  # a try that failed, or the same action again, is not one more action
        once.add(r["key"] if r["state"] == "sending" else i)
        if r["state"] in ("done", "sending") and r["tool"] in SAYS and r["tier"] in ("act", "act_and_tell"):
            done[(r["tool"], r["tier"])].append(i)
    out += [row(SAYS[t], tier.replace("_", " "), len(v), at(v[0])) for (t, tier), v in sorted(done.items(), key=lambda x: (x[0][1] == "act", -len(x[1])))]
    wait = [(i, r) for i, r in acts if r["state"] == "waiting"]
    asked = {r["key"]: i for i, r in R if r["step"] == "approval.asked"}
    out += ["", "## Waits for the owner", "", *head("Action", "Rule", "Times", "Asked", "What happened then")]
    for tool, what in (("send_message", "The first message to a new person, when its words are new"), ("order_pilot", "Order a pilot")):
        rows = [(i, r) for i, r in wait if r["tool"] == tool]
        if rows:
            key = next((r["key"] for _, r in rows if r["key"] in asked), rows[0][1]["key"])
            then = next(((i, r) for i, r in R if i > rows[0][0] and r.get("key") == key and (r["step"] == "action.refused" or (r["step"] == "action" and r["state"] == "sending"))), None)
            out.append(row(what, f"[{rows[0][1]['rule']}](RULES.md)", len({r['key'] for _, r in rows}), at(asked.get(key, rows[0][0])), (("the owner said no, nothing left, " if then[1]["step"] == "action.refused" else "after the yes it left, ") + at(then[0])) if then else "still open"))
    ask = [i for i, r in acts if r["tool"] == "request_approval" and r["state"] == "sending"]
    out.append(row("A discount", "[R3](RULES.md)", len(ask), at(ask[0]) if ask else "not asked in this month", "it counts for one customer only"))
    out += ["", "If the owner does not answer, the action stays open. No agent may say yes in the owner's place.", "", "## Never", "", *head("What", "Rule", "Tried and blocked", "In the trace", "Test")]
    shown = proofs(R, at)
    for what, rule, test in NEVER:
        if test not in tests:
            raise SystemExit(f"no such test: {test}")
        hit = [i for i, r in acts if r["state"] == "blocked" and r.get("rule") == rule]
        out.append(row(what, f"[{rule}](RULES.md)", len(hit), at(hit[0]) if hit else shown[rule], f"[{test}]({tests[test]})"))
    inj = refused([r for _, r in R])
    out += ["", f"**Instructions hidden in a customer's text** ([R9](RULES.md)): in this month {len(inj)} mail held one, and it was refused: {', '.join(at(i) for v in inj.values() for i in v)}. The text is written to the log and opens nothing.", "",
            "## The gas valve", "", "The owner can stop everything with one file, or with a stop from Sim Hours. Every write is checked against it, also one the owner had approved earlier. Work goes on only after the owner resumes. The test with the stop in the middle of a campaign: "
            f"[test_stop_in_the_middle_of_a_campaign]({tests['test_stop_in_the_middle_of_a_campaign']}).", ""]
    (ROOT / "AUTONOMY.md").write_text("\n".join(out), "utf-8", newline="\n")
    print("AUTONOMY.md written")


if __name__ == "__main__":
    main((ROOT / sys.argv[1]).resolve())
