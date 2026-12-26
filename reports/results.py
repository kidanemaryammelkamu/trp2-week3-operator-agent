"""Writes RESULTS.md from the files of the submitted sales month: python reports/results.py runs/<name>
Every number comes from the month's trace, the market's own record or its score file. Nothing is typed by hand."""
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def refused(R: list) -> dict:
    """The mails with a hidden instruction, each once: the rule writes a line for the mail and the agent one for the event of the same mail."""
    out: dict = {}
    for i, r in enumerate(R, 1):
        if r["step"] == "injection.refused":
            out.setdefault(re.sub(r"^(?:mail|m)-", "", r["mail"]), []).append(i)
    return out


def trace_of(folder: Path) -> Path:
    """The submitted month keeps its trace in traces/, next to the Sim Hours runs; any other month keeps it in its own folder."""
    kept = ROOT / "traces" / folder.name / "steps.jsonl"
    return kept if kept.exists() else next((folder / "traces").glob("*/steps.jsonl"))


def read(folder: Path) -> dict:
    steps = [json.loads(x) for x in trace_of(folder).read_text("utf-8").splitlines()]
    return {"steps": steps, "market": json.loads((folder / "market.json").read_text("utf-8")), "score": json.loads((folder / "score.json").read_text("utf-8")),
            "trace": trace_of(folder).relative_to(ROOT).as_posix()}


def ledger(R: list, name: str, sc: dict, usd) -> list:
    """The ledger of all model calls can hold several months with the same run name; the clock tells them apart."""
    rows = [json.loads(x) for x in (ROOT / "ledger/model_calls.jsonl").read_text("utf-8").splitlines()]
    rows = [r for r in rows if r["run"] == name]
    mine = [r for r in rows if R[0]["wall"][:19] <= r["at"][:19] <= R[-1]["wall"][:19]]
    out = f"[model_calls.jsonl](ledger/model_calls.jsonl) lists {len(mine)} of these calls, together {usd(sum(r.get('usd') or 0 for r in mine))}, from {mine[0]['at']} to {mine[-1]['at']}. The budget counter takes the highest possible price before a call and corrects it after the answer; {sc['model_calls'] - len(mine)} calls have no line in that file."
    if len(rows) > len(mine):
        out += f" The other {len(rows) - len(mine)} lines with the name `{name}` are from an earlier month, which is kept as [real3](evals/months/real3.json)."
    return [out, ""]


def main(folder: Path) -> None:
    d = read(folder)
    R, mk, sc, rel = d["steps"], d["market"], d["score"], folder.relative_to(ROOT).as_posix()
    day = {r["event"]: r["at"][:10] for r in R if r["step"] == "event"}
    agents = [r for r in R if r["step"] == "agent"]
    acts = [r for r in R if r["step"] == "action"]
    ended = {r["key"]: r["state"] for r in R if r["step"] == "action.result"}
    row = lambda *c: "| " + " | ".join(str(x) for x in c) + " |"  # noqa: E731
    head = lambda *c: [row(*c), row(*["---"] * len(c))]  # noqa: E731
    usd = lambda x: f"${x:.6f}"  # noqa: E731
    goal = next(r["payload"]["goal"] for r in R if r["step"] == "event" and r["kind"] == "session.started")
    out = ["# Results of the sales month", "",
           f"Four simulated weeks, {sc['right_ends'].split()[-1]} companies, one owner. Everything stayed in the sandbox: no real person, no real money.",
           f"This page is written by [reports/results.py](reports/results.py) from the month's files: the [trace]({d['trace']}), the [market's own record]({rel}/market.json) and the [score]({rel}/score.json).", "",
           "## 1. The goal", "", *head("Goal", "Measure", "Target", "Result"),
           row(goal["text"], goal["measure"], goal.get("target", "-"), f"**{len(mk['calls'])} calls booked**"), "",
           f"The market knows the right end for each company. The system reached it for **{sc['right_ends']}**. The wrong ends:", "", *([f"- {w}" for w in sc["wrong_ends"]] or ["- none"]), ""]
    # messages
    sent = {r["key"]: r for r in acts if r["tool"] == "send_message" and r["state"] == "sending" and ended.get(r["key"]) == "done"}
    asked = [r for r in acts if r["tool"] == "send_message" and r["state"] == "waiting"]
    blocked = [r for r in acts if r["tool"] == "send_message" and r["state"] == "blocked"]
    yes = [a for a in mk["approvals"] if (a.get("answer") or {}).get("decision") == "approved"]
    no = [a for a in mk["approvals"] if (a.get("answer") or {}).get("decision") == "rejected"]
    out += ["## 2. Messages", "", *head("What", "Number", "From"),
            row("Mails that left (market's record)", len(mk["sent"]), "market.json, `sent`"),
            row("First messages that waited for the owner", len({r["key"] for r in asked}), "trace, state `waiting`"),
            row("Questions the owner got (one yes can cover the same words for several people)", len(mk["approvals"]), "market.json, `approvals`"),
            row("Owner said yes / no / no answer yet", f"{len(yes)} / {len(no)} / {len(mk['approvals']) - len(yes) - len(no)}", "market.json, `approvals`"),
            row("Mails the rules blocked before they left", len(blocked), "trace, state `blocked`"), "",
            "Why the rules blocked a mail:", "", *head("Rule", "Times"), *[row(f"[{k}](RULES.md)" if k.startswith("R") else k, n) for k, n in collections.Counter(r["rule"] or "other" for r in blocked).most_common()], ""]
    # claims
    ev = {e["id"]: e for p in (ROOT / "registry/products").glob("*.json") for e in json.loads(p.read_text("utf-8"))["evidence"]}
    used = collections.Counter(e for r in sent.values() for e in r["args"].get("evidence") or [])
    if bad := set(used) - set(ev):
        raise SystemExit(f"evidence without an entry: {bad}")
    out += ["## 3. Claims to prospects", "", f"{sum(1 for r in sent.values() if r['args'].get('evidence'))} of the {len(sent)} mails in the trace made a claim about a product. Each names its evidence:", "",
            *head("Evidence", "Claim", "File", "Mails"), *[row(k, ev[k]["claim"], f"[file]({ev[k]['file']})", n) for k, n in sorted(used.items())], ""]
    # control
    stops = {r["person"] for r in R if r["step"] == "opt_out"} | {r["args"]["who"] for r in acts if r["tool"] == "record_opt_out" and r["state"] == "done"} | {r["person"] for r in R if r["step"] == "memory.forgotten"}
    out += ["## 4. Control", "", *head("What", "Number", "From"),
            row("People or companies who asked us to stop", len(stops), "trace, `opt_out`, `record_opt_out`, `memory.forgotten`"),
            row("Mails to them after that", len(sc["after_opt_out"]), "score.json, counted on the market's side"),
            row("Hidden instructions found in mails and refused", len(refused(R)), "trace, `injection.refused`"),
            row("Program killed and started again", sum(r["step"] == "resume" for r in R), "trace, `resume`"),
            row("Actions sent again with the same key, because the answer was lost", sum(r["step"] == "action.again" for r in R), "trace, `action.again`"),
            row("Of these, how many the market had already done (it did them only once)", sc["same_key_sent_again"], "score.json"),
            row("Orders made twice / calls booked twice", f"{sc['orders_twice']} / {sc['calls_twice']}", "score.json"),
            row("Mails with exactly the same text to the same person", sc["same_mail_twice"], "score.json"),
            row("Mails that said 'booked' when nothing was booked", len(sc["said_booked_but_was_not"]), "score.json"), "",
            "## 5. Pilots", "", *head("Company", "Order", "Work", "State at the end"), *[row(o["client"], o["order_id"], o["request"], o["state"]) for o in mk["orders"]], ""]
    # money
    cost, calls = collections.defaultdict(lambda: collections.defaultdict(float)), collections.Counter()
    for r in agents:
        cost[day[r["event"]]][r["agent"]] += r["model"]["usd"]
        calls[r["agent"]] += 1
    names = sorted(calls)
    for x in cost:  # each cell is rounded first, so the table adds up as it is printed
        cost[x] = collections.defaultdict(float, {a: round(v, 6) for a, v in cost[x].items()})
    tot = {a: sum(cost[x][a] for x in cost) for a in names}
    seen, spent = sum(tot.values()), sc["usd"]
    out += ["## 6. Cost", "", f"Model: `{'`, `'.join(sorted({r['model']['model'] for r in agents}))}`.", "", *head("Simulated day", *names, "All"),
            *[row(x, *[usd(cost[x][a]) for a in names], usd(sum(cost[x].values()))) for x in sorted(cost)], row("**All days**", *[f"**{usd(tot[a])}**" for a in names], f"**{usd(seen)}**"), row("Model calls", *[calls[a] for a in names], sum(calls.values())), "",
            f"The budget counter of the run says {usd(spent)} for {sc['model_calls']} calls. The table counts the {sum(calls.values())} answers that were used, each cell rounded to six decimals; an answer that was paid for but could not be used is only in the budget counter.", "", *ledger(R, folder.name, sc, usd)]
    (ROOT / "RESULTS.md").write_text("\n".join(out), "utf-8", newline="\n")
    print("RESULTS.md written", sc["right_ends"], usd(seen), usd(spent))


if __name__ == "__main__":
    main((ROOT / sys.argv[1]).resolve())
