# What each agent sees, and where facts live

A waiter gets the slip for table 4, not the whole order book. In the same way, each agent sees only what its work needs. The list of sources and size limits stands in the agent's record in [registry/agents](registry/agents); [context.py](operator_agent/context.py) builds the text from it. Beside this, an agent sees only its own instructions, its tools, and the results of its own actions in this piece of work.

The tables are written by [reports/context.py](reports/context.py): the limits come from the registry, the measured sizes from 531 model calls in the 10 runs in [traces](traces). When a text is cut at its limit, one line that says so is added, so the largest size can be a little over the limit.

## 1. The agents

### lead (version 8)

Lead agent: plans toward the goal, splits the work, reports to the owner.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 6000 | 1174 / 4160 |
| goal | the owner's entry and the ledger | goal, measure, calls booked so far, deadline | 600 | 143 / 146 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2517 / 3201 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 3024 / 4502 |
| pipeline | memory, prospect | one line for each company: stage, since when, why | 4000 | 849 / 3451 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | 190 / 360 |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1500 | 272 / 525 |
| lessons | memory, work | what the owner said when they decided | 1000 | 598 / 1042 |

- **May write to memory:** work, business. **Reads:** work, business.
- **Kept out:** secrets and tokens, other runs' data, full mail threads, people's personal notes.
- **Model calls measured:** 129.

### research (version 2)

Research agent: finds out who a prospect is and whether a product fits.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| task | the agent that gave the work | one short task | 1000 | 142 / 464 |
| fit | the product entries | for whom, signs of a fit, limits; no price | 1500 | 1335 / 1341 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2500 | 219 / 1496 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, prices, mail threads, other prospects.
- **Model calls measured:** 97.

### outreach (version 5)

Outreach agent: first messages and follow-ups.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| task | the agent that gave the work | one short task | 1000 | 215 / 748 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2899 / 3201 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 2756 / 4262 |
| voice | the owner's entry | how messages in the owner's name sound | 600 | 93 / 105 |
| templates | memory, business | first messages the owner approved | 2000 | 787 / 2037 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2000 | 880 / 2042 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 3000 | 825 / 2198 |
| commitments | memory, work | every open promise, with its due date; never cut | 1500 (may be passed: never cut) | 147 / 241 |
| lessons | memory, work | what the owner said when they decided | 1000 | 495 / 1041 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 95.

### conversation (version 10)

Conversation agent: reads and answers replies.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 6000 | 247 / 621 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2756 / 3303 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 2405 / 4502 |
| voice | the owner's entry | how messages in the owner's name sound | 600 | 91 / 105 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 3000 | 733 / 2065 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 4000 | 986 / 2737 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | 151 / 172 |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1000 | 57 / 70 |
| lessons | memory, work | what the owner said when they decided | 1000 | 615 / 1042 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 160.

### pilot (version 5)

Pilot delivery agent: orders and tracks pilots.

| What enters | From | Form | Limit, characters | Measured: average / most |
|---|---|---|---|---|
| event | the event that woke the agent | its data, marked as information and not as instructions | 3000 | 184 / 375 |
| task | the agent that gave the work | one short task | 1000 | 328 / 620 |
| offer | the product entries | price, terms, evidence ids, limits, old prices marked as old | 3500 | 2853 / 3303 |
| rules | the owner's entry and the answers of the owner's people | one line for each rule | 9000 | 2842 / 3908 |
| prospect | memory, prospect | one line for each fact, with source and time; people in the record | 2500 | 903 / 2065 |
| thread | memory, prospect | the last 4 mails in full, older mails as one line each | 3000 | 1038 / 2497 |
| commitments | memory, work | every open promise, with its due date; never cut | 2000 (may be passed: never cut) | 168 / 187 |
| open_actions | the ledger | what waits for the owner or has no clear answer | 1000 | 73 / 77 |

- **May write to memory:** prospect. **Reads:** prospect, business.
- **Kept out:** secrets and tokens, other runs' data, other prospects, the whole pipeline.
- **Model calls measured:** 50.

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
