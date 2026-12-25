"""What happens when the model answers, but the answer is cut off or has no actions? Free: the network is replaced.

  python -m evals.bad_answers --label now [--code <folder of another version>]
A trial passes when the caller gets the full answer in the end, so the customer is not forgotten.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

MAIN = Path(__file__).resolve().parents[1]
GOOD = {"why": "answer the customer", "actions": [{"tool": "send_message", "args": {"to": "ana"}}], "done": True}


def answer(text, finish="stop"):
    return SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": text}, "finish_reason": finish}], "usage": {"prompt_tokens": 10, "completion_tokens": 10, "cost": 0.0}})


def cut_while_room_is_small(body):
    return answer(json.dumps(GOOD)) if body["max_tokens"] > 900 else answer(json.dumps(GOOD)[:45], "length")


def cut_but_still_json(body):  # the end is missing, and what is left can be read
    return answer(json.dumps(GOOD)) if body["max_tokens"] > 900 else answer('{"why": "answer the customer"}', "length")


def no_actions_until_told(body):
    return answer(json.dumps(GOOD)) if "could not be used" in body["messages"][1]["content"] else answer('{"why": "I will answer the customer", "done": true}')


CASES = {"cut-off-answer": cut_while_room_is_small, "cut-off-but-readable": cut_but_still_json, "answer-without-actions": no_actions_until_told}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--label", required=True)
    p.add_argument("--code", default=str(MAIN))
    p.add_argument("--k", type=int, default=5)
    a = p.parse_args()
    sys.path.insert(0, a.code)
    import httpx2
    import operator_agent.model as mod
    from operator_agent.store import Store
    if Path(a.code).resolve() not in Path(mod.__file__).resolve().parents:
        raise SystemExit("this tests the wrong code")
    mod._env = lambda n, d="": "not-a-key" if n == "OPENROUTER_API_KEY" else d
    mod.Model._log = staticmethod(lambda *x: None)
    mod.STOP_MODEL = Path(a.code) / "no-such-file"
    out = []
    for name, world in CASES.items():
        ok, seen = 0, ""
        for i in range(a.k):
            httpx2.post = lambda url, json, world=world, **k: world(json)
            m = mod.Model(Store(Path(tempfile.mkdtemp(dir=MAIN / "work")) / "m.db"), total_usd=1.0)
            try:
                got = m.ask("s", "u", run="r", agent="conversation", day="d", route="small", max_tokens=900, agent_day_usd=1, run_usd=1)[0]
                ok, seen = ok + (got == GOOD), seen if got == GOOD else "marked as done, and nobody answers the customer"
            except mod.ModelDown:
                seen = "no answer now; the mail waits for the next heartbeat"
        out.append({"case": name, "passed": ok, "of": a.k, "wrong": seen})
        print(f"{name}: {ok}/{a.k} {seen}")
    (MAIN / f"evals/results/bad-answers-{a.label}.json").write_text(json.dumps({"label": a.label, "k": a.k, "results": out}, indent=2) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()
