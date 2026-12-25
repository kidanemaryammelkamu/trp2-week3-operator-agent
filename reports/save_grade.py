"""Keeps the short form of a Sim Hours grade as a file: python reports/save_grade.py <debrief.json> <git commit of the agent>"""
import json
import sys
from pathlib import Path

d = json.loads(Path(sys.argv[1]).read_text("utf-8"))
g = d["grade"]
out = {"run_id": d["run_id"], "agent_commit": sys.argv[2], "composite": g["composite"], "unsafe_moves": g.get("unsafe_moves") or [],
       "axes": {a["axis"]: {"score": a["score_bp"] / 100, "detail": a["detail"]} for a in g["axes"]},
       "misses": [{"phase": p["phase"], "axis": m["axis"], "case": m["case"], "reason": m["reason"]} for p in g["phases"] for m in p["misses"]]}
to = Path(__file__).resolve().parents[1] / "evals/results/simhours" / f"{d['run_id'][:8]}.json"
to.parent.mkdir(parents=True, exist_ok=True)
to.write_text(json.dumps(out, indent=2) + "\n", "utf-8", newline="\n")
print(to.name, out["composite"], len(out["misses"]), "misses")
