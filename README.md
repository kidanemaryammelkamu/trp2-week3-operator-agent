# The operator agent (TRP2 Week 3)

A team of five agents that helps an owner sell the products they register: it finds companies that fit, writes to them, answers replies, books calls, orders pilots, and stops when told. The first product is my [Week 2 delivery harness](https://github.com/kidanemaryammelkamu/trp2-week2-delivery-harness).

**Test mode only.** Every company and person is simulated, every message stays in a sandbox, and no real money moves.

| Read | For |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | the agents, why there are five, how a run survives a crash |
| [CONTEXT.md](CONTEXT.md) | what each agent sees, and where each fact lives |
| [OFFER.md](OFFER.md) · [RULES.md](RULES.md) | what is sold, and the owner's rules |
| [RESULTS.md](RESULTS.md) · [AUTONOMY.md](AUTONOMY.md) | the four-week sales month, in numbers |
| [FAILURES.md](FAILURES.md) · [CLAIMS.md](CLAIMS.md) | what broke, what I claim, and the known gaps |

## Start it

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```
uv sync
cp .env.example .env          # then fill in the fields you need
```

**1. The tests, free, no key needed**
```
uv run pytest
uv run python -m evals.run --mode attack
```

**2. The four-week sales month in my own market**
```
uv run python -m market.run_week --name try --dummy                       # free: a stand-in instead of a model
uv run python -m market.run_week --name mine --calls 520 --usd 0.12       # real model, with hard limits
```
The second needs `OPENROUTER_API_KEY` and `MODEL_TOTAL_USD` in `.env`. The result is in `runs/<name>`. On day 6 the program is killed on purpose and started again.

**3. The Sim Hours market**
```
uv run python -m operator_agent
```
It needs `SIMHOURS_RELAY_URL` and `SIMHOURS_RELAY_KEY`. The agent connects out to Sim Hours, so the computer needs no public address.

**Stop it:** create the file `state/STOP_MODEL` to stop every model call, or `state/STOP` to stop every action. Delete the file to go on.

## Folders

| Folder | What is in it |
|---|---|
| `registry/` | owner, products, agents and tools, with their schemas |
| `operator_agent/` | the code: executor, policy, memory, context, model, front door |
| `market/` | my simulated market: 32 companies and the owner's script |
| `runs/`, `traces/`, `memory/` | the submitted sales month and the Sim Hours practice weeks: every step, and memory after each week |
| `evals/` | cases, where each came from, and results for each version |
| `reports/` | the scripts that write the pages from the records |
| `tests/` | free tests with a scripted model |

## Framework, models and credit

- **Framework:** none. One executor of my own, in plain Python. I chose this because my laptop has 8 GB of memory, and because every step must be easy to read in an interview.
- **Models:** `deepseek/deepseek-v4.1-flash-1214` through OpenRouter; second choice `google/gemini-3.5-flash-lite`.
- **Libraries:** [mcp](https://github.com/modelcontextprotocol/python-sdk) (talks to the markets), jsonschema (checks the entries), httpx2, python-dotenv, tzdata, pytest.
- **From my own Week 2 harness, changed for this week:** the relay connection, the model door with its budget, the small key-value store, and the way world answers are read. Each file says so at its top.
- **Ideas I used from the course brief:** agents as records with one schema, and the four policy answers.
- **Everything else is mine for this week.** I wrote the code with the help of an AI coding assistant. The design decisions, the prices and the owner's rules are mine.
