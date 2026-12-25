# What each agent sees, and where facts live

A waiter gets the slip for table 4, not the whole order book. In the same way, each agent sees only what its work needs. The list of sources and size limits stands in the agent's record in [registry/agents](registry/agents); [context.py](operator_agent/context.py) builds the text from it. Beside this, an agent sees only its own instructions, its tools, and the results of its own actions in this piece of work.

The tables are written by [reports/context.py](reports/context.py): the limits come from the registry, the measured sizes from 108 model calls in the 4 runs in [traces](traces).

## 1. The agents

### lead (version 7)

Lead agent: plans toward the goal, splits the work, reports to the owner.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 6000 | 1339 / 4160 |
| goal | the owner's entry and the ledger | goal, measure, calls booked so far, deadline | 600 | 141 / 146 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 1929 / 2774 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 2797 / 4013 |
| pipeline | memory, prospect | one line for each company: stage, since when, why | 4000 | 217 / 348 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | 178 / 241 |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1500 | 287 / 287 |
| lessons | memory, work | what the owner said when they decided | 1000 | 439 / 439 |

- **May write to memory:** work, business. **Reads:** work, business.
- **Kept out:** secrets and tokens, other runs' data, full mail threads, people's personal notes.
- **Model calls measured:** 47.

### research (version 2)

Research agent: finds out who a prospect is and whether a product fits.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| task | the agent that gave the work | one short task | 1000 | 127 / 171 |
| fit | the product entries | for whom, signs of a fit, limits; no price | 1500 | 1274 / 1274 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2500 | 114 / 229 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, prices, mail threads, other prospects.
- **Model calls measured:** 5.

### outreach (version 5)

Outreach agent: first messages and follow-ups.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| task | the agent that gave the work | one short task | 1000 | 323 / 499 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2712 / 2774 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 3687 / 4013 |
| voice | the owner's entry | how messages in the owner's name sound | 600 | 105 / 105 |
| templates | memory, business | first messages the owner approved | 2000 | 70 / 70 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2000 | 346 / 956 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 3000 | 829 / 1355 |
| commitments | memory, work | every open promise, with its due date; never cut | 1500 (may be passed: never cut) | 199 / 241 |
| lessons | memory, work | what the owner said when they decided | 1000 | 439 / 439 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 13.

### conversation (version 7)

Conversation agent: reads and answers replies.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 6000 | 190 / 271 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 1796 / 2615 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 2606 / 3908 |
| voice | the owner's entry | how messages in the owner's name sound | 600 | 105 / 105 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 3000 | 177 / 357 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 4000 | 157 / 809 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | 115 / 115 |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1000 | not used in these runs |
| lessons | memory, work | what the owner said when they decided | 1000 | 274 / 439 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 31.

### pilot (version 5)

Pilot delivery agent: orders and tracks pilots.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 3000 | 197 / 197 |
| task | the agent that gave the work | one short task | 1000 | 302 / 328 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2401 / 2615 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 3468 / 3908 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2500 | 218 / 258 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 3000 | 411 / 485 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | not used in these runs |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1000 | 69 / 69 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 12.

## 2. One home for every shared fact

| Fact | Its one home | Who may change it |
|---|---|---|
| Price, terms, evidence, limits | the product entry; during a run, the `offer` note in business memory | the owner's own text only (policy `_owner_only`), saved by code or by the lead |
| Owner's rules | the owner's entry; during a run, the `owner` note in business memory | the owner's own text only |
| Do not contact | `opt_out` note of the person or company | code when the mail is clear, an agent when it is polite; nobody can delete it |
| Stage of a company | `stage` note of the company | code after a real action, or an agent through the policy check |
| What was sent, booked, ordered | the ledger (`actions` table) | the executor only |
| Promises | `promise` notes in work memory | an agent, or code when a mail contains a promise |
| Facts about a company | the market's own record, read again before a mail when it is old | the market; our notes follow it |

Agents do not tell each other these facts. A task says what to do; the facts are read from their home. So two agents cannot hold two different prices.

## 3. Memory: written, replaced, forgotten

Memory is not the chat history. It is a table of notes, each with a scope (prospect, work or business), a source and a time ([memory.py](operator_agent/memory.py)).

- **Replaced:** a new note with the same key takes the place of the old one. The old one stays in the table, marked, and no agent sees it.
- **Forgotten:** when a person asks for it, the text of every note about them is erased, also in old versions. One thing stays: that they must not be contacted. Without it we could write to them again.
- **Checked by tests:** `test_memory_replaces_and_forgets`, `test_a_person_can_be_forgotten_and_stays_uncontacted`.

## 4. Shortening without losing a promise

Long mail threads are shortened: the last 4 mails stay whole, older ones become one line. A promise in an old mail would be lost, so promises are notes of their own. They enter the context in full and are never cut, also when they pass their limit. If an agent writes 'I will come back to you' and forgets to note it, code notes it. Test: `test_a_promise_survives_when_old_mail_is_cut`.

## 5. What this costs

In the second simulated month (381 model calls, 3264 input tokens for each call on average) the text sent to the model was: offer 21.0%, rules 14.9%, facts about the prospect 6.1%, mail thread 5.9%, commitments 1.5% ([file](evals/months/real2-memory-cost.json)).

The trade: every agent that writes to customers carries the whole offer and all rules in every call. Together that was 35.9% of the text. I kept it, because a wrong price or a broken rule costs more than the tokens.
