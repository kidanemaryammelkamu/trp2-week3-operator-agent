"""Makes one finished month the submitted one: python reports/keep_month.py runs/<name>
Its trace goes to traces/<name>, its four memory snapshots to memory/, and the pages are written from them."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(folder: Path) -> None:
    src, to = next((folder / "traces").glob("*/steps.jsonl")), ROOT / "traces" / folder.name
    weeks = sorted((folder / "memory").glob("week-*.json"))
    if len(weeks) != 4 or not (folder / "score.json").exists():
        raise SystemExit("this month is not finished")
    to.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, to / "steps.jsonl")
    (ROOT / "memory").mkdir(exist_ok=True)
    for w in weeks:
        shutil.copyfile(w, ROOT / "memory" / w.name)
    shutil.rmtree(folder / "traces")  # one home for the trace and the memory
    shutil.rmtree(folder / "memory")
    for page in ("results", "autonomy"):
        subprocess.run([sys.executable, str(ROOT / "reports" / f"{page}.py"), folder.relative_to(ROOT).as_posix()], cwd=ROOT, check=True)


if __name__ == "__main__":
    main((ROOT / sys.argv[1]).resolve())
