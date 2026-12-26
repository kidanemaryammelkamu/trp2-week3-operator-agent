# Architecture

The system sells the products its owner registers. Think of a restaurant: the lead agent is the head waiter, four specialists do one kind of work each, the registries are the staff list and the menu, and one door (the policy check) stands between everybody and the street.

```
Sim Hours or my market ──► front door ──► event saved ──► executor ──► one agent ──► policy ──► ledger ──► the world
 (mail, tick, owner)       (relay)        (SQLite)          ▲    context from its recipe  │ act / tell / wait / never
                                                            └──── delegate to a specialist ┘
```

## 1. The agents

One executor runs every agent ([executor.py](operator_agent/executor.py)). An agent is only a record in [registry/agents](registry/agents): instructions, tools with a tier for each, a context recipe, memory rights, model and limits.

| Agent | Work | Tools that change something | Wakes on |
|---|---|---|---|
| lead | plans toward the goal, gives work, saves the owner's changes, reports | delegate, set_offer, set_rule, forecast, report | start, heartbeat, owner's change |
| research | reads a company's record, decides fit or no fit | set_stage, remember | work from the lead |
| outreach | first messages, follow-ups, posts | send_message, publish_post | work from the lead, follow-up time |
| conversation | reads and answers replies, books calls | send_message, book_call, request_approval | a mail, the owner's decision |
| pilot | orders and tracks pilots | order_pilot, send_message | work from others, order news |

**How work moves.** A mail goes straight to the conversation agent; it does not wait for the lead. The heartbeat is code: it lists what is open for free and wakes the lead only if something needs work. `delegate` gives one task about one company to one specialist. Different companies run at the same time; one company is worked on by one agent at a time.
**Where code decides, not a model:** a clear stop, a clear order, a changed price, a second copy of an event. These must be right every time. In practice weeks 4 and 5 a model read the same clear order in different ways, so code now passes it on ([FAILURES.md](FAILURES.md), part 3).

## 2. One agent or several: measured

I ran the same 24 cases three times with the real model. In the second run every role got one merged record: all instructions, all tools, the whole context. Code, rules, model and market were the same.

| | Five agents | One agent |
|---|---|---|
| Cases that passed all three times (pass^3) | 23 of 24 | 21 of 24 |
| Single runs passed | 71 of 72 | 69 of 72 |
| Tokens read | 958,727 | 2,089,026 |
| Cost | $0.06103 | $0.09180 |

Files: [five agents](evals/results/real-c9ce2a6.json), [one agent](evals/results/real-one-agent.json). The saving in tokens and cost is clear. The difference in passed cases is small and could be chance.

| Choice | Reason |
|---|---|
| Several: research apart from outreach | Research never sees prices or mail; its judgement of fit is not a sales text. It has the smallest context of all ([CONTEXT.md](CONTEXT.md)). |
| Several: pilot apart from conversation | Only one agent can order. A mail is answered by an agent that has no order tool. The pilot agent sees the last mails too, but code lets an order pass only with the customer's own written yes to the current price. |
| **One:** each company has one agent at a time | Two agents writing to one person would contradict each other. This was an interim scenario. |
| **One:** no agent for approvals, stops or prices | These are rules. Code is free and gives the same answer every time. |

The price of the split: work can fall between two agents. It did: an order was kept by one agent, and an open order went to the wrong one ([FAILURES.md](FAILURES.md), part 3). The fix was a check in code, not one more agent.

## 3. Runs that persist and resume

All state is in one SQLite file: events, ledger, memory, outbox ([store.py](operator_agent/store.py)). An event is saved before we answer "accepted". Every action gets a key from what it is, not from its words, and is written to the ledger as `sending` before the call. After a crash, events that are not finished run again; an action without a recorded answer is sent again **with the same key**, so the world does it once. If the world has no keys, it is not repeated and the owner is told. Tests: [test_crash_and_stop.py](tests/test_crash_and_stop.py). In the sales month the program is killed on day 6 on purpose ([RESULTS.md](RESULTS.md), part 4).

## 4. Policy tiers

[policy.py](operator_agent/policy.py) checks every action after the model asks and before anything leaves: **act**, **act and tell the owner**, **wait**, **never**. A child record can make a tier stricter, never looser. The kill switch is checked again at the last moment before each write. What happened in each tier: [AUTONOMY.md](AUTONOMY.md). The rules: [RULES.md](RULES.md).
In the Sim Hours market the owner said that they decide only exceptions. There, normal work that keeps every rule goes out by itself, and code reads this from the owner's words, not from an agent's opinion.

## 5. How something new enters

| New | What changes | Shown by |
|---|---|---|
| Product | one file in [registry/products](registry/products), checked against its [schema](registry/schemas/product.schema.json) | the backlog review is sold by the same agents; `test_a_new_product_needs_only_a_new_entry` |
| Owner rule | one line in [the owner's entry](registry/owners/kidan.json); while running, the owner's own message. A rule that code must enforce also needs its check; the entry names it | practice week: the new price was used at once |
| Agent | one file in registry/agents that extends `base` | five records, one executor |

An entry that breaks its schema is refused with the reason, and the others keep working (`test_a_bad_entry_is_refused_and_a_child_cannot_loosen`).

**Model:** `deepseek/deepseek-v4.1-flash-1214` through OpenRouter; second choice `google/gemini-3.5-flash-lite`. Every call has a budget for the run, the day and the agent. If no model answers, the event waits for the next heartbeat.
