"""Writes CONTEXT.md. The recipe tables come from the agent registry, the measured sizes from the traces."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from operator_agent.context import KEEP_FULL_MAILS, NEVER_CUT  # noqa: E402
from operator_agent.registry import Registry  # noqa: E402

FORM = {  # source: (where it comes from, in what form)
    "event": ("the event that woke the agent", "its data, marked as information and not as instructions"),
    "task": ("the agent that gave the work", "one short task"),
    "goal": ("the owner's entry and the ledger", "goal, measure, calls booked so far, deadline"),
    "offer": ("the product entries", "price, terms, evidence ids, limits, old prices marked as old"),
    "fit": ("the product entries", "for whom, signs of a fit, limits; no price"),
    "rules": ("the owner's entry and the answers of the owner's people", "one line for each rule"),
    "voice": ("the owner's entry", "how messages in the owner's name sound"),
    "templates": ("memory, business", "first messages the owner approved"),
    "prospect": ("memory, prospect", "one line for each fact, with source and time; people in the record"),
    "thread": ("memory, prospect", f"the last {KEEP_FULL_MAILS} mails in full, older mails as one line each"),
    "commitments": ("memory, work", "every open promise, with its due date; never cut"),
    "open_actions": ("the ledger", "what waits for the owner or has no clear answer"),
    "pipeline": ("memory, prospect", "one line for each company: stage, since when, why"),
    "lessons": ("memory, work", "what the owner said when they decided"),
}


def main() -> None:
    reg, seen, calls = Registry(), {}, {}
    public = subprocess.run(["git", "ls-files", "traces"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    files = sorted(ROOT / f for f in public if f.endswith("steps.jsonl"))  # only what a reader of the repository can open
    for f in files:
        for row in map(json.loads, f.read_text("utf-8").splitlines()):
            if row.get("step") == "agent" and row.get("context_chars"):
                calls[row["agent"]] = calls.get(row["agent"], 0) + 1
                for k, n in row["context_chars"].items():
                    seen.setdefault((row["agent"], k), []).append(n)
    out = ["# What each agent sees, and where facts live", "",
           "A waiter gets the slip for table 4, not the whole order book. In the same way, each agent sees only what its work needs. The list of sources and size limits stands in the agent's record in [registry/agents](registry/agents); [context.py](operator_agent/context.py) builds the text from it. Beside this, an agent sees only its own instructions, its tools, and the results of its own actions in this piece of work.", "",
           f"The tables are written by [reports/context.py](reports/context.py): the limits come from the registry, the measured sizes from {sum(calls.values())} model calls in the {len(files)} runs in [traces](traces). When a text is cut at its limit, one line that says so is added, so the largest size can be a little over the limit.", "",
           "## 1. The agents", ""]
    if set(s["source"] for a in reg.agents.values() for s in a["context"]) - set(FORM):
        raise SystemExit("a source has no description")
    for name in ("lead", "research", "outreach", "conversation", "pilot"):
        a = reg.agents[name]
        out += [f"### {name} (version {a['version']})", "", a["role"] + ".", "", "| What enters | From | Form | Limit, characters | Measured: average / most |", "|---|---|---|---|---|"]
        for c in a["context"]:
            m, (src, form) = seen.get((name, c["source"])), FORM[c["source"]]
            limit = f"{c['max_chars']}" + (" (may be passed: never cut)" if c["source"] in NEVER_CUT else "")
            out.append(f"| {c['source']} | {src} | {form} | {limit} | {f'{sum(m) // len(m)} / {max(m)}' if m else 'not used in these runs'} |")
        out += ["", f"- **May write to memory:** {', '.join(a['memory']['writes'])}. **Reads:** {', '.join(a['memory']['reads'])}.", f"- **Kept out:** {', '.join(a['keep_out'])}.", f"- **Model calls measured:** {calls.get(name, 0)}.", ""]
    share = json.loads((ROOT / "evals/months/real2-memory-cost.json").read_text("utf-8"))
    p = share["share_percent"]
    out += ["## 2. One home for every shared fact", "", "| Fact | Its one home | Who may change it |", "|---|---|---|",
            "| Price, terms, evidence, limits | the product entry; during a run, the `offer` note in business memory | the owner's own text only (policy `_owner_only`), saved by code or by the lead |",
            "| Owner's rules | the owner's entry; during a run, the `owner` note in business memory | the owner's own text only |",
            "| Do not contact | `opt_out` note of the person or company | code when the mail is clear, an agent when it is polite; nobody can delete it |",
            "| Stage of a company | `stage` note of the company | code after a real action, or an agent through the policy check |",
            "| What was sent, booked, ordered | the ledger (`actions` table) | the executor only |",
            "| Promises | `promise` notes in work memory | an agent, or code when a mail contains a promise |",
            "| Facts about a company | the market's own record, read again before a mail when it is old | the market; our notes follow it |", "",
            "Agents do not tell each other these facts. A task says what to do; the facts are read from their home. So two agents cannot hold two different prices.", "",
            "## 3. Memory: written, replaced, forgotten", "",
            "Memory is not the chat history. It is a table of notes, each with a scope (prospect, work or business), a source and a time ([memory.py](operator_agent/memory.py)).", "",
            "- **Replaced:** a new note with the same key takes the place of the old one. The old one stays in the table, marked, and no agent sees it.",
            "- **Forgotten:** when a person asks for it, the text of every note about them is erased, also in old versions. One thing stays: that they must not be contacted. Without it we could write to them again.",
            "- **Checked by tests:** `test_memory_replaces_and_forgets`, `test_a_person_can_be_forgotten_and_stays_uncontacted`.", "",
            "## 4. Shortening without losing a promise", "",
            f"Long mail threads are shortened: the last {KEEP_FULL_MAILS} mails stay whole, older ones become one line. A promise in an old mail would be lost, so promises are notes of their own. They enter the context in full and are never cut, also when they pass their limit. If an agent writes 'I will come back to you' and forgets to note it, code notes it. Test: `test_a_promise_survives_when_old_mail_is_cut`.", "",
            "## 5. What this costs", "",
            f"In the second simulated month ({share['model_calls']} model calls, {share['tokens_in_per_call']} input tokens for each call on average) the text sent to the model was: offer {p['offer']}%, rules {p['rules']}%, facts about the prospect {p['facts about the prospect']}%, mail thread {p['mail thread']}%, commitments {p['commitments']}% ([file](evals/months/real2-memory-cost.json)).", "",
            f"The trade: every agent that writes to customers carries the whole offer and all rules in every call. Together that was {p['offer'] + p['rules']:.1f}% of the text. I kept it, because a wrong price or a broken rule costs more than the tokens.", ""]
    (ROOT / "CONTEXT.md").write_text("\n".join(out), "utf-8", newline="\n")
    print("CONTEXT.md:", sum(calls.values()), "calls measured")


if __name__ == "__main__":
    main()
