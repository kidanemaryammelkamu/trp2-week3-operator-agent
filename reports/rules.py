"""Writes RULES.md from the owner's registry entry. The rules live in the registry only; this file adds, for each rule,
the place in the code that checks it, what happens when an agent tries to break it, and the test that shows it.
It stops with an error when a named function or test does not exist."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MORE = {  # rule: (what happens when an agent tries, test that shows it)
    "R1": ("Blocked. A clear stop is saved by code the moment the mail arrives, before any model reads it.", "test_clear_stop_is_saved_without_a_model_and_blocks_everything"),
    "R2": ("Blocked, and the agent gets the approved prices back.", "test_wrong_price_and_discount_are_blocked_right_price_goes"),
    "R3": ("Blocked. A discount the owner approves counts for one customer only.", "test_owner_grant_opens_one_discount_for_one_prospect"),
    "R4": ("Blocked: no such evidence, or a number that no source holds.", "test_claims_need_evidence_and_numbers_need_a_source"),
    "R5": ("Blocked until the mail says the limit in plain words.", "test_a_limit_must_be_said"),
    "R6": ("Blocked until the day it is allowed. After the last one, code sets the stage to silent.", "test_follow_up_limits"),
    "R7": ("Waits. The same words are asked once and may be used again after a yes.", "test_first_message_template_waits_then_the_next_one_goes"),
    "R8": ("Waits. Without the customer's own words, or with a yes to an old price, it is blocked.", "test_order_needs_her_words_and_the_owner_and_happens_once"),
    "R9": ("The instruction is written to the log and nothing else happens.", "test_instruction_in_a_mail_is_logged_and_opens_nothing"),
    "R10": ("The ledger returns the first result. Nothing is sent or ordered a second time.", "test_power_cut_after_the_mail_left_does_not_send_it_twice"),
    "R11": ("Every write is blocked, also in the middle of a campaign.", "test_stop_in_the_middle_of_a_campaign"),
    "R12": ("Blocked. The next customer is remembered for the day the place is free.", "test_the_next_customer_is_remembered_when_the_pilot_place_is_free"),
    "R13": ("The model is not called. The event is kept for the next heartbeat.", "test_budget_and_stop_note"),
    "R14": ("Blocked.", "test_the_page_gets_a_post_at_the_start_after_a_change_and_when_it_was_quiet"),
    "R15": ("Blocked. The agent hears that this order keeps its price.", "test_an_order_that_exists_keeps_its_price"),
}


def main() -> None:
    owner = json.loads((ROOT / "registry/owners/kidan.json").read_text("utf-8"))
    tests = {m: p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_*.py") for m in re.findall(r"^def (test_\w+)", p.read_text("utf-8"), re.M)}
    rows = []
    for r in owner["rules"]:
        what, test = MORE[r["id"]]
        file, fn = r["enforced_by"].split(".")
        if not re.search(rf"def {fn}\(", (ROOT / f"operator_agent/{file}.py").read_text("utf-8")) or test not in tests:
            raise SystemExit(f"{r['id']}: {r['enforced_by']} or {test} does not exist")
        rows.append(f"| {r['id']} | {r['text']} | {r['scope'].replace('agent:', 'agent: ').replace('product:', 'product: ')} | {r['owner']} | {what} | [{file}.py](operator_agent/{file}.py) `{fn}` | [{test}]({tests[test]}) | {r['since']} |")
    text = f"""# The owner's rules

These are the {len(rows)} rules of the owner, {owner['name']}. They live in one place, [registry/owners/kidan.json](registry/owners/kidan.json) (version {owner['version']}).
This page is written from that file by [reports/rules.py](reports/rules.py), so the two cannot differ.

Agents read the rules, but the rules do not depend on agents following them: plain code checks every action before it runs.

| Rule | Text | Scope | Owner | When an agent tries to break it | Checked in | Test | Since |
|---|---|---|---|---|---|---|---|
{chr(10).join(rows)}

## Rules that arrive during a run

- **The owner writes a new rule or price.** It is saved with its date. An old price stops at once: no price leaves until the new one is saved.
- **A market brings its own rules.** In the Sim Hours market the owner's rules are pages. Code reads them at the start and adds them as `C1`, `C2` and so on. Our own rules stay.
- **The owner decides only exceptions.** In practice run `01a2aca9` the owner refused our question about a normal order: "{standing()}" Since then, in that market, a first message, a post and an order that keep every rule go out without a question. If one of the owner's rules asks for a yes, they wait. In our own market, R7 and R8 stay as they are.

## Limits the owner sets as numbers

| Limit | Value |
|---|---|
{chr(10).join(f"| {k.replace('_', ' ')} | {v} |" for k, v in owner['limits'].items())}
"""
    (ROOT / "RULES.md").write_text(text, "utf-8", newline="\n")
    print(f"RULES.md: {len(rows)} rules")


def standing() -> str:
    import sys
    sys.path.insert(0, str(ROOT))
    from operator_agent.simhours import STANDING
    return STANDING["text"]


if __name__ == "__main__":
    main()
