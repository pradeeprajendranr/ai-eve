"""Run the ablation (RQ3) and the confidence-layer comparison (RQ4) on locked ratings.

Usage (PowerShell, project folder, venv active):
  python scripts/run_ablation.py evaluation/sheets/draw-<seed> --db evaluation/snapshots/<name>/ai_eve.db --seed <bootstrap seed>

Same inputs and locking rules as analyze_ratings.py. EXPLORATORY results: for each evidence type it
re-scores every task without it and reports the drop in agreement with the human consensus, with a
paired bootstrap CI. Also reports how many stored scores the re-scoring reproduced exactly (a check
that the snapshot, profile and code still match). Writes ablation_result.json (never overwritten).
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine

from evaluation import ablation, analysis, rescoring


def main(argv=None, loader=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("draw")
    parser.add_argument("--db", required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--returned")
    parser.add_argument("--resamples", type=int, default=10000)
    parser.add_argument("--profile", default="developer")
    parser.add_argument("--allow-unlocked", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args(argv)

    draw = Path(args.draw)
    returned = Path(args.returned) if args.returned else draw / "returned"
    db = Path(args.db)
    out = draw / (args.out or "ablation_result.json")
    for label, path in (("draw folder", draw / "key.csv"), ("returned sheets", returned), ("database", db)):
        if not path.exists():
            print(f"STOP: {label} not found: {path}")
            return 1
    if out.exists():
        print(f"STOP: {out.name} already exists; results are never overwritten (use --out).")
        return 1
    problems = analysis.verify_lock(returned)
    if problems and not args.allow_unlocked:
        print("STOP: " + "; ".join(problems))
        return 1

    main_items, _ = analysis.load_key(draw)
    consensus = analysis.consensus(analysis.load_ratings(returned), main_items)
    snapshot = (loader or rescoring.load_snapshot)(db, args.profile)
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    try:
        with engine.connect() as conn:
            stored = analysis.ai_eve_scores(conn)
    finally:
        engine.dispose()

    items, reproduced, compared = [], 0, 0
    for item, task in main_items.items():
        if item not in consensus or task not in snapshot.bundle.by_task:
            continue
        results = rescoring.results_for(snapshot, task)
        items.append({"task": task, "consensus": consensus[item], "results": results})
        full = ablation.score_variant(results, snapshot.profile, "full")
        if task in stored and stored[task]["score"] is not None:
            compared += 1
            reproduced += full is not None and abs(full - stored[task]["score"]) < 0.001
    report = ablation.run_ablation(items, snapshot.profile, args.resamples, args.seed)
    report["pre_registered_run"] = not problems
    report["stored_scores_reproduced"] = {"matching": reproduced, "compared": compared}
    print(ablation.summarize(report))
    print(f"Re-scoring reproduced {reproduced} of {compared} stored scores.")
    if problems:
        print("*** NOT A PRE-REGISTERED RUN: ratings are not locked. ***")
    if "error" in report:
        return 1
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nFull results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())