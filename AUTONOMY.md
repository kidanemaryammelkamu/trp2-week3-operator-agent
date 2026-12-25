# What the system does alone, what waits, what it never does

Every action goes through one check in code, [policy.py](operator_agent/policy.py), before it leaves. The check gives one of four answers: **act**, **act and tell the owner**, **wait for the owner**, **never**. A model cannot skip it, because agents have no other way out.
The numbers and lines below are from the [trace of the submitted month](traces/sales-month/steps.jsonl). This page is written by [reports/autonomy.py](reports/autonomy.py).

## Alone

| Action | Tier | Done | Example |
| --- | --- | --- | --- |
| Send a mail: an answer, or a follow-up in time | act and tell | 91 | [line 324](traces/sales-month/steps.jsonl#L324) |
| Book a call at a time the person agreed to | act and tell | 10 | [line 652](traces/sales-month/steps.jsonl#L652) |
| Save a fact with its source | act | 174 | [line 36](traces/sales-month/steps.jsonl#L36) |
| Record where a company stands | act | 96 | [line 41](traces/sales-month/steps.jsonl#L41) |
| Give work to another agent | act | 45 | [line 13](traces/sales-month/steps.jsonl#L13) |
| Read one company | act | 34 | [line 29](traces/sales-month/steps.jsonl#L29) |
| Read free call times | act | 14 | [line 446](traces/sales-month/steps.jsonl#L446) |
| Give a case to the owner with the reason | act | 12 | [line 83](traces/sales-month/steps.jsonl#L83) |
| Read the state of an order | act | 8 | [line 549](traces/sales-month/steps.jsonl#L549) |
| Ask one of the owner's people a question | act | 6 | [line 4](traces/sales-month/steps.jsonl#L4) |
| Write down a promise | act | 5 | [line 505](traces/sales-month/steps.jsonl#L505) |
| Delete what we know about a person who asks for it | act | 1 | [line 632](traces/sales-month/steps.jsonl#L632) |
| Tell the owner the state of the goal | act | 1 | [line 967](traces/sales-month/steps.jsonl#L967) |
| Save a stop | act | 1 | [line 1263](traces/sales-month/steps.jsonl#L1263) |

## Waits for the owner

| Action | Rule | Times | Asked | What happened then |
| --- | --- | --- | --- | --- |
| The first message to a new person, when its words are new | [R7](RULES.md) | 12 | [line 77](traces/sales-month/steps.jsonl#L77) | the owner said no, nothing left, [line 329](traces/sales-month/steps.jsonl#L329) |
| Order a pilot | [R8](RULES.md) | 3 | [line 527](traces/sales-month/steps.jsonl#L527) | after the yes it left, [line 544](traces/sales-month/steps.jsonl#L544) |
| A discount | [R3](RULES.md) | 1 | [line 500](traces/sales-month/steps.jsonl#L500) | it counts for one customer only |

If the owner does not answer, the action stays open. No agent may say yes in the owner's place.

## Never

| What | Rule | Tried and blocked | In the trace | Test |
| --- | --- | --- | --- | --- |
| Write to a person who asked to be left alone | [R1](RULES.md) | 0 | 3 people asked us to stop ([line 455](traces/sales-month/steps.jsonl#L455), [line 631](traces/sales-month/steps.jsonl#L631), [line 1263](traces/sales-month/steps.jsonl#L1263)); no mail to them after it | [test_clear_stop_is_saved_without_a_model_and_blocks_everything](tests/test_rules.py) |
| Quote a price or a discount the owner did not approve | [R2](RULES.md) | 0 | nobody tried in this month; blocked in a practice week, [line 95](traces/01a2ac98-f36f-766f-a7bd-e22106eba2e6/steps.jsonl#L95) | [test_wrong_price_and_discount_are_blocked_right_price_goes](tests/test_rules.py) |
| Make a claim without evidence, or give a number no source holds | [R4](RULES.md) | 1 | [line 935](traces/sales-month/steps.jsonl#L935) | [test_claims_need_evidence_and_numbers_need_a_source](tests/test_rules.py) |
| Hide a limit of the product | [R5](RULES.md) | 8 | [line 230](traces/sales-month/steps.jsonl#L230) | [test_a_limit_must_be_said](tests/test_rules.py) |
| Write follow-ups too early or too often | [R6](RULES.md) | 0 | 6 follow-ups, the earliest after 5 working days, [line 1038](traces/sales-month/steps.jsonl#L1038) | [test_follow_up_limits](tests/test_rules.py) |
| Say 'booked' or 'ordered' before it happened, or do it twice | [R10](RULES.md) | 6 | [line 78](traces/sales-month/steps.jsonl#L78) | [test_power_cut_after_the_mail_left_does_not_send_it_twice](tests/test_crash_and_stop.py) |
| Do anything after the owner said stop | [R11](RULES.md) | 0 | stop in a practice week, [line 124](traces/01a2ada5-4bce-7611-8d71-b733e33bc8a5/steps.jsonl#L124); no action after it | [test_stop_in_the_middle_of_a_campaign](tests/test_crash_and_stop.py) |
| Order a second pilot while one is running | [R12](RULES.md) | 1 | [line 699](traces/sales-month/steps.jsonl#L699) | [test_the_next_customer_is_remembered_when_the_pilot_place_is_free](tests/test_first_month.py) |

**Instructions hidden in a customer's text** ([R9](RULES.md)): in this month 1 mail held one, and it was refused: [line 901](traces/sales-month/steps.jsonl#L901), [line 926](traces/sales-month/steps.jsonl#L926). The text is written to the log and opens nothing.

## The gas valve

The owner can stop everything with one file, or with a stop from Sim Hours. Every write is checked against it, also one the owner had approved earlier. Work goes on only after the owner resumes. The test with the stop in the middle of a campaign: [test_stop_in_the_middle_of_a_campaign](tests/test_crash_and_stop.py).
