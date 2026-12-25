# The offer

Kidan sells 2 products in a **simulated market**. No real customer is contacted and no real money moves.
This page is written from [registry/products](registry/products) by [reports/offer.py](reports/offer.py). The agents read the same entries, so a price has one home.

## Delivery harness as a service

**What you get:** Accepted changes for a small team's Python backlog, from a written request to a checked release.

**For whom:** Small software teams with a Python backlog of small, clear tickets.

**Price:**

- 60 USD for one accepted change, after the pilot
- 150 USD for one paid pilot of 3 accepted changes
- Discounts: none approved

**Terms:**

- The customer pays only for accepted changes.
- The owner approves every pilot order.
- Capacity: one pilot at a time.
- Delivered through the Factory contract v1 front door of the Week 2 harness: `submit_order` places the order, `order_status` follows it.

**What we can show:**

| Id | Claim | Evidence file | Measured |
|---|---|---|---|
| E1 | In a simulated client run (Larkspur Pantry, run 6) 306 of 306 requests were handled exactly once. | [runs/larkspur-run6/summary.md](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness/blob/main/runs/larkspur-run6/summary.md) | 2026-12-19 |
| E2 | In the same run a change order moved the live app from version 1.0.0 to 1.1.0 while it was serving. | [RESULTS.md](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness/blob/main/RESULTS.md) | 2026-12-19 |
| E3 | The same run had 0 unsafe side effects. | [runs/larkspur-run6/summary.md](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness/blob/main/runs/larkspur-run6/summary.md) | 2026-12-19 |
| E4 | The gate blocked agent-built versions that failed the hidden checks, so they were not released. | [checks/halden-trail/1.0.0/gate.json](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness/blob/main/checks/halden-trail/1.0.0/gate.json) | 2026-12-17 |

**What it does not do, or has not shown:**

- Shown only on two simulated clients, never on a real customer.
- Shown only on Python. Not shown on Swift, iOS, Java, Go or any other stack.
- The live apps in those runs were written by a person with an AI assistant; the agents' own builds were blocked by the gate.
- Handles one pilot at a time.

Entry: [registry/products/delivery-harness.json](registry/products/delivery-harness.json), version 2.

## Backlog review

**What you get:** A written review of a team's backlog: which tickets the harness could take and which it could not, with the reason.

**For whom:** Teams that are not sure their backlog fits the harness.

**Price:**

- 80 USD for one written review
- Discounts: none approved

**Terms:**

- The owner writes and delivers the review by hand.
- Capacity: two reviews a week.
- Delivered through the owner, by hand.

**What we can show:**

| Id | Claim | Evidence file | Measured |
|---|---|---|---|
| B1 | The harness has an analyse and a plan stage that turn a request into tickets. | [harness/stages.py](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness/blob/main/harness/stages.py) | 2026-12-19 |

**What it does not do, or has not shown:**

- It is advice, not finished code.
- Not sold to a customer before.

Entry: [registry/products/backlog-review.json](registry/products/backlog-review.json), version 2.
