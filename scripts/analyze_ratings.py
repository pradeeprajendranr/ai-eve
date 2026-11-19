"""Run the pre-registered analysis on locked ratings.

Usage (PowerShell, project folder, venv active):
  python scripts/analyze_ratings.py evaluation/sheets/draw-<seed> --db evaluation/snapshots/<name>/ai_eve.db --seed <bootstrap seed>

The draw folder holds key.csv; locked sheets are in <draw>/returned (see check_ratings.py --lock).
Reads files only; writes analysis_result.json into the draw folder (never overwritten; use --out
for another name). Refuses unlocked ratings unless --allow-unlocked, and then labels the output.
Do not run this on real ratings until the protocol is committed and tagged (prereg-v1).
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("draw")
    parser.add_argument("--db", required=True, help="the frozen snapshot database")
    parser.add_argument("--seed", required=True, help="bootstrap seed (record it in the protocol)")
    parser.add_argument("--returned", help="default: <draw>/returned")
    parser.add_argument("--resamples", type=int, default=10000)
    parser.add_argument("--profile", default="developer", help="scoring profile (for baseline B4)")
    parser.add_argument("--allow-unlocked", action="store_true")
    parser.add_argument("--out", help="result file name (default analysis_result.json)")
    args = parser.parse_args(argv)

    draw = Path(args.draw)
    returned = Path(args.returned) if args.returned else draw / "returned"
    db = Path(args.db)
    out = draw / (args.out or "analysis_result.json")
    for label, path in (("draw folder", draw / "key.csv"), ("returned sheets", returned),
                        ("database", db)):
        if not path.exists():
            print(f"STOP: {label} not found: {path}")
            return 1
    if out.exists():
        print(f"STOP: {out.name} already exists; results are never overwritten (use --out).")
        return 1
    # Baseline B4 (unweighted checklist) needs the verifier pipeline, so it is computed here.
    snapshot = rescoring.load_snapshot(db, args.profile)
    b4 = {}
    for task in analysis.load_key(draw)[0].values():
        if task in snapshot.bundle.by_task:
            b4[task] = ablation.score_variant(rescoring.results_for(snapshot, task),
                                              snapshot.profile, "B4_unweighted_checklist")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    try:
        with engine.connect() as conn:
            result = analysis.analyze(draw, returned, conn, args.seed, args.resamples,
                                      require_lock=not args.allow_unlocked,
                                      extra_baselines={"B4_unweighted_checklist": b4})
    except ValueError as err:
        print(f"STOP: {err}")
        return 1
    finally:
        engine.dispose()
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(analysis.summarize(result))
    print(f"\nFull results: {out}")
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    sys.exit(main())