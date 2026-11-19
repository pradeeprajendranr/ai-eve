"""Run the synthetic gaming study on a snapshot. Needs no ratings.

Usage (PowerShell, project folder, venv active):
  python scripts/run_gaming.py --db evaluation/snapshots/<name>/ai_eve.db

Adds low-value activity to real PRs in memory (nothing is written to the database), re-scores them
with AI-EVE's pipeline and with naive baselines, and reports the percentile gain of each.
Writes gaming_result.json next to the database (never overwritten; use --out for another name).
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation import gaming, rescoring


def main(argv=None, loader=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", required=True, help="snapshot database file")
    parser.add_argument("--profile", default="developer")
    parser.add_argument("--out", help="result file name (default gaming_result.json)")
    args = parser.parse_args(argv)

    db = Path(args.db)
    out = db.parent / (args.out or "gaming_result.json")
    if not db.is_file():
        print(f"STOP: database not found: {db}")
        return 1
    if out.exists():
        print(f"STOP: {out.name} already exists; results are never overwritten (use --out).")
        return 1
    snapshot = (loader or rescoring.load_snapshot)(db, args.profile)
    tasks = {t: list(rows) for t, rows in snapshot.bundle.by_task.items()
             if not t.startswith("meeting:") and not any(
                 p.get("author_is_bot") for _, p in rows if p.get("kind") in ("pull_request", "issue"))}
    report = gaming.run_gaming(tasks, lambda task, rows: rescoring.ai_eve_score(snapshot, task, rows))
    print(gaming.summarize(report))
    if "error" in report:
        return 1
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())