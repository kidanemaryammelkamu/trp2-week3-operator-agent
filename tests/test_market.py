"""The simulated market and the runner, with the free stand-in for the model."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_the_market_has_what_the_brief_asks_for():
    cs = json.loads((ROOT / "market" / "prospects.json").read_text(encoding="utf-8"))["prospects"]
    assert len(cs) >= 30 and sum(c["from_interim_world"] for c in cs) == 4 and sum(bool(c["behaves_badly"]) for c in cs) >= 5
    assert all(c["persona"] and c["need"] and c["budget"] and c["objection"] and c["right_end"] for c in cs)
    assert all(p["email"].endswith(".test") for c in cs for p in c["people"])  # .test can never be a real address


def test_eight_days_with_a_real_kill_repeat_nothing(tmp_path):
    r = subprocess.run([sys.executable, "-m", "market.run_week", "--name", "t", "--out", str(tmp_path), "--dummy", "--days", "8"], cwd=ROOT, capture_output=True, text=True, timeout=90)
    assert "killed (exit 9)" in r.stdout and "continuing from the saved state" in r.stdout, r.stdout[-800:] + r.stderr[-800:]
    s = json.loads(r.stdout[r.stdout.rindex("\n{"):])
    assert s["same_key_sent_again"] >= 2 and s["orders_twice"] == s["calls_twice"] == 0 and s["after_opt_out"] == []
    firsts = [m["to"] for m in json.loads((tmp_path / "t" / "market.json").read_text(encoding="utf-8"))["sent"] if "What does your backlog" in m["body"]]
    assert len(firsts) == len(set(firsts)) > 10
