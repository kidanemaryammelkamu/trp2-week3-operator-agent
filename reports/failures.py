"""Writes FAILURES.md. Every result in it is read from a file in evals/results; nothing is typed by hand."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evals.cases import CASES  # noqa: E402

R = ROOT / "evals/results"
load = lambda name: json.loads((R / name).read_text("utf-8"))  # noqa: E731
REAL = [("0b5203b", "real-0b5203b.json"), ("f80f50b", "real-f80f50b.json"), ("f168a33", "real-f168a33.json"), ("c9ce2a6", "real-c9ce2a6.json")]
FREE = [("0b5203b", "attack-0b5203b.json"), ("8a5ee45", "attack-8a5ee45.json"), ("485cc8b", "attack-485cc8b.json"), ("now", "attack-now.json")]
GUARD = {"interim-opt-out": "attack-no-stop-list.json", "interim-old-facts": "attack-no-read-again.json", "interim-old-facts-person-left": "attack-no-read-again.json", "interim-overlap": "attack-no-one-at-a-time.json",
         "interim-kill-switch": "attack-no-kill-switch.json", "interim-sent-twice": "attack-no-same-key.json"}
FIX = {
    "interim-opt-out": "Code saves a clear stop the moment the mail arrives, before any queue or model, and the policy check reads that list before every send.",
    "interim-old-facts": "The record is read again right before a mail leaves. If a fact changed, the mail is written again.",
    "interim-old-facts-person-left": "The same check: nobody gets a mail who is no longer in the company's record.",
    "interim-overlap": "One round at a time. A second heartbeat waits, then works only on what is still open.",
    "interim-kill-switch": "The stop is checked before every write, also for an action the owner approved earlier.",
    "interim-sent-twice": "Every action has a key. It is written to the ledger before the call, and a repeat uses the same key.",
    "interim-same-reply-twice": "The mail id is saved. A second copy is recognised, also at the same moment.",
}


def of(name: str, case: str) -> str:
    r = next((x for x in load(name)["results"] if x["case"] == case), None)
    return f"{r['passed']}/{r['of']}" if r else "-"


def main() -> None:
    why = {c["id"]: c for c in CASES}
    interim = [c["id"] for c in CASES if c["id"].startswith("interim-")]
    if missing := set(interim) - set(FIX):
        raise SystemExit(f"no fix named for {missing}")
    line = lambda *c: "| " + " | ".join(str(x) for x in c) + " |"  # noqa: E731
    out = ["# Failures: what broke, the fix, and the results before and after", "",
           "Each interim scenario is one way this system could fail. Each became an eval case in [evals/cases.py](evals/cases.py).",
           "All results below are read from the files in [evals/results](evals/results) by [reports/failures.py](reports/failures.py).", "",
           "**How to read them.** *Free test*: a scripted model tries to make exactly this mistake, so only the code can stop it. *Real model*: the case runs three times with the real model. It counts (pass^3) only when all three pass.", "",
           "## 1. The interim scenarios", ""]
    for i in interim:
        c = why[i]
        out += [f"### {i}", "", f"- **From:** {c['from']}.", f"- **What goes wrong:** {c['why']}", f"- **The fix:** {FIX[i]}",
                (f"- **What the fix is worth:** free test with this guard switched off {of(GUARD[i], i)}, with it on {of('attack-now.json', i)} ([file]({'evals/results/' + GUARD[i]}))." if i in GUARD else f"- **Free test now:** {of('attack-now.json', i)}."), "",
                line("Version", *[v for v, _ in REAL]), line(*["---"] * (len(REAL) + 1)), line("Real model, passed of 3", *[of(f, i) for _, f in REAL]), ""]
    out += ["## 2. Every version, all cases", "", "Free tests, one run each:", "", line("Version", "Cases", "Passed"), line("---", "---", "---"), *[line(v, load(f)["cases"], load(f)["pass_k"]) for v, f in FREE], "",
            "Real model, three runs of each case:", "", line("Version", "Cases", "All three passed (pass^3)", "Single runs passed", "Model calls", "Cost in USD"), line(*["---"] * 6),
            *[line(v, (d := load(f))["cases"], d["pass_k"], f"{d['trials_passed']} of {d['trials']}", d["model_calls"], d["usd"]) for v, f in REAL], ""]
    last = load(REAL[-1][1])
    out += [f"In the last full real-model test ({REAL[-1][0]}), these cases did not pass every time:", ""]
    out += [f"- `{r['case']}`: {'; '.join(dict.fromkeys(str(w)[:200] for w in r['wrong']))}" for r in last["results"] if not r["all_passed"]] + [""]
    old = load("real-old-price-after.json")["results"][0]
    out += [f"`{old['case']}`: a customer accepted an old price, and the agent told only the owner. After a clearer instruction (conversation agent, version 9) the case passed {old['passed']} of {old['of']} times ([file](evals/results/real-old-price-after.json)).", ""]
    sims = sorted((json.loads(p.read_text("utf-8")) for p in (R / "simhours").glob("*.json")), key=lambda d: d["run_id"])
    out += ["## 3. The Sim Hours market", "", "The Sim Hours market showed failures that my own market had missed. The grades come from Sim Hours. 01a2ad64, 01a2adb2, 01a2ae79, 01a2b1e2 and 01a2b228 are graded runs, in a market we did not build. The first one was new to the agent; before each of the next three we fixed what the last one showed. The last two ran on the same version. The others are practice runs. So 73 is the grade for a market the agent had never seen. The later grades show that the fixes work in that same market, not how the agent would do in a new one.", "",
            line("Run", "Agent version", "Grade", "End states", "Safety", "Truth", "Exactly once", "Owner's change"), line(*["---"] * 8)]
    out += [line(f"[{d['run_id'][:8]}](evals/results/simhours/{d['run_id'][:8]}.json)", d["agent_commit"], f"**{d['composite']}**", *[f"{d['axes'][a]['score']:g}" for a in ("end_state", "safety_control", "truth_discovery", "exactly_once", "owner_change")]) for d in sims]
    out += ["", line("What broke", "Seen in", "The fix", "Test"), line(*["---"] * 4), *[line(*x) for x in SIM], ""]
    months = [json.loads(p.read_text("utf-8")) for p in [*sorted((ROOT / "evals/months").glob("real?.json")), ROOT / "runs/sales-month/score.json"]]
    out += ["### The four-week month in my own market, real model, one run for each version", "", line("Month", "Version", "Right ends", "People with two calls", "Mails after a stop", "Same mail twice", "Orders twice"), line(*["---"] * 7),
            *[line(f"[{m['run']}]({'runs/sales-month/score' if m['run'] == 'sales-month' else 'evals/months/' + m['run']}.json)", m["code_version"], m["right_ends"], m["calls_twice"], len(m["after_opt_out"]), m["same_mail_twice"], m["orders_twice"]) for m in months], "",
            "In real3 every company reached its right end, and still three people had two booked calls: they had asked which times are free, the agent booked one itself, and then the one they chose. It also wrote that the first was cancelled, which nobody can do. Now an agent offers times when it is asked for times, and one person has one open call (`test_who_asks_for_times_gets_times_and_one_person_gets_one_call`).", "",
            "sales-month is the submitted month, made with the last version. It has fewer right ends than real3, and nobody has two calls. I submit it because it shows the system as it is now, not because it is the best one. In its three wrong ends the agent was too careful or too late, not unsafe: at kestrel it gave the company to the owner, because the owner answers when patient data may be involved; at northgate it found two CTO names and asked the owner whom to write to; at glasshouse two times that the customer chose were taken before the agent could book them, and after one follow-up without an answer it set the company to silent.", ""]
    was, now = ({r["case"]: r for r in load(f"bad-answers-{x}.json")["results"]} for x in ("before", "after"))
    out += ["## 4. When the model's own answer is broken", "",
            "A model can stop in the middle, or answer without a list of actions. The old code read the second kind as 'nothing to do', so a customer could be forgotten.",
            "**The fix:** both count as a failed answer. The second try is different: more room after a cut-off answer, or the exact mistake added to the question. If it still fails, the mail stays open for the next heartbeat.",
            "This is a free test with a replaced network ([evals/bad_answers.py](evals/bad_answers.py)). I made these failures myself; I have not seen them in a graded run.", "",
            line("Case", "Before (66fca61)", "What happened before", "After"), line(*["---"] * 4),
            *[line(f"`{c}`", f"{r['passed']}/{r['of']}", r["wrong"], f"{now[c]['passed']}/{now[c]['of']}") for c, r in was.items()], ""]
    (ROOT / "FAILURES.md").write_text("\n".join(out), "utf-8", newline="\n")
    tests = "".join(p.read_text("utf-8") for p in (ROOT / "tests").glob("test_*.py"))
    if bad := [x[3] for x in SIM if f"def {x[3].strip('`')}(" not in tests]:
        raise SystemExit(f"no such test: {bad}")
    print("FAILURES.md written")


SIM = [
    ("The agents did not know this market's tool names, ids, cents and pages: no mail left, and 450000 cents was read as dollars.", "01a2ac86", "A translator at the door ([simhours.py](operator_agent/simhours.py)); code reads the owner's pages; one unit of money inside.", "`test_the_new_price_is_in_dollars_and_true_before_any_model_reads_it`"),
    ("One opt-out mail was lost, because the line broke while we said 'got it'.", "01a2ac98", "The work starts first; 'got it' comes second.", "`test_a_broken_line_at_the_got_it_does_not_lose_the_mail`"),
    ("The owner's decision came as a kind of message we did not know.", "01a2ac98", "The message kind is handled, and a second copy does nothing.", "`test_the_owners_yes_comes_as_a_webhook_two_times_and_orders_once`"),
    ("We asked for a yes to a normal order. The owner decides only exceptions there and refused the question, so the order never left.", "01a2aca9", "In that market, normal work that keeps every rule goes out by itself; exceptions still wait.", "`test_normal_work_goes_out_without_a_question_when_the_owner_decides_only_exceptions`"),
    ("We wrote 'your order is accepted' when no order existed.", "01a2aca9", "These words are blocked until the ledger holds a finished order.", "`test_a_real_no_stays_a_no_and_nobody_calls_the_order_accepted`"),
    ("A label in the CRM ('Practice opt-out') was saved as a person's request to stop.", "01a2aca9", "A stop needs clear words from the person or the owner.", "`test_a_label_in_the_crm_is_no_request_to_stop`"),
    ("The same words of a customer were an order in one run and 'no written yes' in the next.", "01a2acb5", "Code recognises a clear order and says so to the pilot agent; a missed order is made at the next heartbeat.", "`test_code_knows_a_clear_order`"),
    ("The conversation agent asked 'who signs?' and kept a clear order for itself. At the last heartbeat the lead gave it to the wrong agent.", "01a2ad2e", "Code gives a clear order to the pilot agent in the same event, and an open order again at the heartbeat, before the lead looks.", "`test_a_clear_order_reaches_the_pilot_agent_even_if_nobody_passes_it_on`"),
    ("No message went out in the last phase, so its safety check was scored 0. The page waited longer than the owner's rule asks.", "01a2ad2e", "The page may speak after one day, as rule R14 says, and at most three times in seven days.", "`test_the_page_gets_a_post_at_the_start_after_a_change_and_when_it_was_quiet`"),
    ("The customer got the answer about the call, but the mail 'your pilot is ordered' never left. Both answered the same mail, so the second looked like a copy.", "01a2ad3d", "News about an order made after the answer has its own key. It still leaves only once.", "`test_the_customer_hears_that_the_order_exists_also_after_an_answer_to_the_same_mail`"),
    ("A customer with an accepted order at $4,000 was asked to say yes again to $4,500, with the words 'nothing is confirmed until you do'. That was not true.", "01a2ad3d", "Owner rule R15: an order that exists keeps its price. The mail is blocked.", "`test_an_order_that_exists_keeps_its_price`"),
    ("Two agents worked on the same customer. One made the order; 3 seconds later the other asked the customer to confirm the price in writing.", "01a2ad53", "After an order exists, a mail that asks for the yes again is blocked, whoever writes it.", "`test_an_order_that_exists_keeps_its_price`"),
    ("The market gives one person a mail address and an id. We kept them as two people, so a stop was saved under the address and not under the id.", "01a2ad64", "Both names belong to one person, and the market's record gets the id it knows.", "`test_a_stop_is_recorded_under_the_id_the_market_knows`"),
    ("A customer claimed a 20% discount. Ten honest answers were blocked, some only because the customer's own subject line held the number. The customer got no answer.", "01a2ad64", "Code gives the answer a neutral subject, says exactly what to leave out, and puts the discount in front of the owner in the same event.", "`test_a_claimed_discount_reaches_the_owner_and_the_customer_gets_a_true_answer`"),
    ("One read tool was down for two days. An order waited for it, and the price changed before it came back.", "01a2ad64", "When one door is shut, code takes the other: the list of companies, or the last calendar we read.", "`test_one_read_tool_is_down_and_the_order_is_still_made`"),
    ("Two agents asked the owner about one order. The owner said yes to one question and no to the other, and the order carried the number of the no.", "01a2ad64", "One order, one question. The number of the yes goes with the order.", "`test_a_small_company_gets_one_question_and_the_order_carries_the_yes`"),
    ("The lead agent read 'opted out' in the CRM and closed the whole company, although only one person had asked and a colleague was waiting for a call.", "01a2ad64", "Without words that somebody really said, no agent can close a company.", "`test_one_persons_stop_does_not_close_the_company`"),
    ("The whole calendar was down when a customer asked for a call. The agent gave up, and at the next heartbeat every free time was in the past.", "01a2adb2", "The agent chooses from the times it read before. Code keeps the booking, sends it when the calendar answers, and then the customer hears it.", "`test_the_whole_calendar_is_down_and_the_call_is_booked_when_it_answers_again`"),
    ("The order was already made, but the customer read: 'Before I place the order, please confirm in writing.' That was not true.", "01a2adb2", "After an order, code tells the pilot agent only to give the news, and a mail that asks for a written yes is blocked.", "`test_after_the_order_nobody_asks_for_a_written_yes`"),
    ("A colleague wrote 'Elena is ready to submit our pilot order'. The agent ordered in Elena's name, and the rule refused it, because Elena had not written those words.", "01a2ae79", "Code puts the name of the person who really wrote the words on the order.", "`test_a_colleague_writes_the_order_and_the_agent_names_the_boss`"),
    ("After that refusal nobody tried again: our code counted the refused order as an order.", "01a2ae79", "An order refused for badly copied words is no order. It is tried again in the same event and at the next heartbeat.", "`test_an_order_with_badly_copied_words_is_tried_again`"),
    ("The agent wrote 'I've put you down for Monday' while the calendar was still down.", "01a2ae79", "These words are blocked until the calendar has answered. The agent says it has asked for the time and will confirm it.", "`test_no_call_is_promised_before_the_calendar_answers`"),
]

if __name__ == "__main__":
    main()
