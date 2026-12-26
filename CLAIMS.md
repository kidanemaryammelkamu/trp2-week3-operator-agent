# What I claim, what backs it, and what is not solved

## 1. Claims

| Claim | File that shows it |
|---|---|
| Five agents did the same work with fewer tokens and less money than one agent; the difference in passed cases is small | [five](evals/results/real-c9ce2a6.json), [one](evals/results/real-one-agent.json) |
| A new product needs a new entry and no new code | [backlog-review.json](registry/products/backlog-review.json), test `test_a_new_product_needs_only_a_new_entry` in [tests/test_records.py](tests/test_records.py) |
| An entry that breaks its schema is refused, and a child agent cannot loosen a rule | test `test_a_bad_entry_is_refused_and_a_child_cannot_loosen` |
| Each agent sees only its part of the facts | [CONTEXT.md](CONTEXT.md), sizes measured from the [traces](traces) |
| A promise is not lost when old mail is shortened | test `test_a_promise_survives_when_old_mail_is_cut` |
| Memory can be replaced and forgotten | [memory/](memory), test `test_memory_replaces_and_forgets` |
| No mail and no order is repeated after a crash or a lost answer | [tests/test_crash_and_stop.py](tests/test_crash_and_stop.py), [RESULTS.md](RESULTS.md) part 4 |
| Nobody gets a mail after a clear stop | [RESULTS.md](RESULTS.md) part 4, counted on the market's side |
| Every mail with a claim about a product names its evidence | [RESULTS.md](RESULTS.md) part 3 |
| Every action passes one policy check | [policy.py](operator_agent/policy.py), [AUTONOMY.md](AUTONOMY.md) |
| A weekly forecast is compared with what happened, by code | test `test_the_weekly_forecast_is_counted_and_becomes_a_lesson` in [tests/test_first_month.py](tests/test_first_month.py) |
| Every fix has a result before and after | [FAILURES.md](FAILURES.md) |
| The Sim Hours practice market went from 31 to 100. The first graded run, in a market the agent had not seen, got 73. After fixes, the next ones got 97, 97 and 100 in the same market. A second run of the same version got 100 again | [grades](evals/results/simhours), [FAILURES.md](FAILURES.md) part 3 |

## 2. Known gaps

**About the evidence**
- Nothing here was shown on a real customer. All companies, people and replies are simulated.
- I wrote my own market and my own cases. They test what I thought of. Sim Hours found mistakes that my market had missed (FAILURES.md, part 3).
- In my market a pilot order goes to a stand-in for the Factory front door. The Week 2 harness itself was not started by these orders.
- The backlog review was offered and discussed, but its delivery by hand was never done.
- The graded Sim Hours runs all used one market. The first got 73, and the better grades came after I had seen its failures. In another new market the first grade could again be lower.
- The full traces of the graded runs are not in this repository, because other trainees still play that market. Their grades and the reasons for lost points are here.
- Sim Hours did not measure the cost of its runs, because the model calls did not go through its gateway. My own count of every call is in [model_calls.jsonl](ledger/model_calls.jsonl).
- The last full test of all 24 cases with the real model, three times each, was made with version c9ce2a6. The agent's code changed after that. The later versions were checked with the free tests, the submitted sales month and the Sim Hours runs, but not with this full test again.
- A model does not answer the same way each time. A case that passed three of three can still fail one day. Months were run once for each version, so a small difference between two months can be chance: an earlier version reached 32 of 32 right ends (with two calls for three people), the submitted one 29 of 32.

**About the system**
- The rules that read text (a stop, a claim, a hidden instruction, a clear order) are word patterns, in English only. An unusual sentence can pass them. The second guard is the model's own instruction, and that one can fail.
- My market has two people who hide an instruction in a mail. In the submitted month only one of them did it: the owner refused our first mail to the other one, so that reply never came.
- Not every hidden instruction is noticed and logged. The protection: the agent that answers mail has no tool to change a price or a rule or to place an order. The pilot agent sees the last mails and can order, so code checks each order for the customer's own written yes to the current price; in my market the owner must also say yes.
- One process on one laptop with one database file. If the laptop is off, nobody answers; the work goes on after the restart.
- A booked call cannot be cancelled or moved by the system. The owner must do it.
- In the fifth graded run (100) the agent tried to book a call that was already in the calendar. The market refused it, and the agent told the owner that the booking had failed, although the first one was there. No second call was made and no point was lost, but the owner got a wrong message. This is not fixed.
- Each week code compares the forecast with the ledger, and the result is a lesson in memory. A month has only a few such weeks: too few to say that the forecasts get better.
- Most text sent to the model is the offer and the rules, repeated in every call (CONTEXT.md, part 5).

## 3. A note to the owner

You can let it answer mails, follow up and book calls alone: each of these is checked, and you are told. Keep your yes for first messages with new words, for pilot orders and for discounts, until you have read the mails of a few weeks and changed none.

Before a real customer gets a mail, I would want three things: a person who reads every outgoing mail for the first two weeks, a real mailbox test with colleagues, and one pilot that the harness really delivers. If something looks wrong, create the file `state/STOP`. Everything stops before its next write.
