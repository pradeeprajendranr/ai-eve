"""Check progress and problems in the rating sheets raters send back.

Usage (PowerShell, project folder, venv active):
  python scripts/check_ratings.py evaluation/sheets/draw-<seed>
  python scripts/check_ratings.py evaluation/sheets/draw-<seed> --lock

The draw folder holds the original rater_<label>.csv templates. Put each rater's returned file
in <draw folder>/returned/ (same file name), or give another folder with --returned.
--lock records the SHA-256 of every returned sheet in returned/ratings_locked.json, but only when
every rater is finished and there are no problems. Do this before any analysis that compares
ratings with AI-EVE scores. It never overwrites an earlier lock.
Exit code: 0 all fine, 2 problems found, 3 nothing returned yet.
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation import ratings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("draw", help="the draw folder (contains rater_<label>.csv templates)")
    parser.add_argument("--returned", help="folder with returned sheets (default: <draw>/returned)")
    parser.add_argument("--lock", action="store_true", help="record SHA-256 of finished sheets")
    args = parser.parse_args(argv)

    draw = Path(args.draw)
    templates = ratings.find_sheets(draw)
    if not templates:
        print(f"STOP: no rater_<label>.csv templates found in {draw}")
        return 1
    returned_dir = Path(args.returned) if args.returned else draw / "returned"
    returned = ratings.find_sheets(returned_dir) if returned_dir.is_dir() else {}

    any_problem, all_done, any_returned = False, True, False
    for label in sorted(templates):
        expected, _, _ = ratings.read_sheet(templates[label])
        if label not in returned:
            print(f"Rater {label}: not returned yet ({len(expected)} items)")
            all_done = False
            continue
        any_returned = True
        rows, notes, fields = ratings.read_sheet(returned[label])
        result = ratings.check_sheet(expected, rows, fields)
        done = result["rated"] + result["cannot_rate"]
        pct = round(100 * done / result["total"]) if result["total"] else 0
        print(f"Rater {label}: {done} of {result['total']} done ({pct}%): {result['rated']} rated, "
              f"{result['cannot_rate']} cannot rate, {result['left']} left"
              + (f", {result['missing']} missing" if result["missing"] else "")
              + (f", median {result['median_minutes']:g} min" if result["median_minutes"] else ""))
        for note in notes:
            print("  note:", note)
        for problem in result["problems"][:15]:
            print("  PROBLEM:", problem)
        if len(result["problems"]) > 15:
            print(f"  ... and {len(result['problems']) - 15} more problems")
        for warning in result["warnings"][:5]:
            print("  warning:", warning)
        if result["problems"]:
            any_problem = True
        if result["problems"] or result["left"] or result["missing"]:
            all_done = False

    if args.lock:
        if all_done and not any_problem:
            try:
                record = ratings.lock(returned_dir, sorted(templates))
            except FileExistsError as err:
                print(f"STOP: {err}")
                return 1
            print(f"Locked at {record['locked_at']}. Record these hashes in the protocol log:")
            for name, digest in record["files"].items():
                print(f"  {name}  {digest}")
        else:
            print("Not locked: every rater must be finished with no problems first.")
    if any_problem:
        return 2
    return 0 if any_returned else 3


if __name__ == "__main__":
    sys.exit(main())