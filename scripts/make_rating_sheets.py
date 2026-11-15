"""Draw the evaluation sample and write blind rating sheets.

Usage (PowerShell, project folder, venv active):
  python scripts/make_rating_sheets.py --db ai_eve.db --dry-run
  python scripts/make_rating_sheets.py --db ai_eve.db --seed 20261120 --raters A B C --n 100

--dry-run                 only counts eligible PRs per repository; writes nothing
--seed                    required; record it in docs/evaluation_protocol.md
--raters                  short labels such as A B C (not names), at least 2
--exclude-authors         GitHub usernames of the raters. They are turned into salted
                          pseudonyms and never stored or printed.
--force                   overwrite an existing draw (do not use once raters have started)

The database is only read. Prefer a frozen snapshot copy (scripts/freeze_snapshot.py).
Output (default evaluation/sheets/draw-<seed>/): key.csv (researcher only, never give it to
raters), rater_<label>.csv (one per rater) and sampling_info.json.
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from evaluation import sampling


def main(argv=None, guard=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", required=True, help="SQLite database file to read")
    parser.add_argument("--seed", help="random seed (required unless --dry-run)")
    parser.add_argument("--raters", nargs="+", help="rater labels, e.g. A B C")
    parser.add_argument("--n", type=int, default=100, help="PRs to draw (default 100)")
    parser.add_argument("--repeat-fraction", type=float, default=0.1)
    parser.add_argument("--exclude-authors", nargs="*", default=[],
                        help="rater GitHub usernames (never stored)")
    parser.add_argument("--out", help="output folder")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"STOP: database file not found: {db_path}")
        return 1
    if not args.dry_run:
        if not args.seed:
            parser.error("--seed is required")
        if not args.raters:
            parser.error("--raters is required")
        try:
            sampling.check_raters(args.raters)
        except ValueError as err:
            print(f"STOP: {err}")
            return 1

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    exclude_ids = set()
    if args.exclude_authors:
        if guard is None:
            from privacy.scheme import SchemeMismatch, check_scheme

            def guard(session):
                try:
                    check_scheme(session)
                except SchemeMismatch as err:
                    raise SystemExit(f"STOP: {err}")
        with Session(engine) as session:
            guard(session)
        from privacy.pseudonyms import person_id_for_username
        exclude_ids = {person_id_for_username(u) for u in args.exclude_authors}

    with engine.connect() as conn:
        eligible, report = sampling.eligible_prs(conn, exclude_ids)

    totals = report["totals"]
    print(f"{totals.get('pull_requests', 0)} PRs in the database: "
          f"{totals.get('eligible', 0)} eligible, {totals.get('not_merged', 0)} not merged, "
          f"{totals.get('bot_authored', 0)} bot-authored, "
          f"{totals.get('rater_authored', 0)} written by a rater.")
    for repo, counts in report["per_repo"].items():
        print(f"  {repo:<40} eligible {counts.get('eligible', 0):>4} of {counts['pull_requests']}")
    if args.dry_run:
        return 0

    try:
        drawn = sampling.draw(eligible, args.n, args.seed)
        out = args.out or str(PROJECT_ROOT / "evaluation" / "sheets" / f"draw-{args.seed}")
        info = sampling.write_study(out, drawn, args.raters, args.seed, report,
                                    args.repeat_fraction, args.force)
    except (ValueError, FileExistsError) as err:
        print(f"STOP: {err}")
        return 1
    print(f"Drew {info['n']} PRs (+{info['repeated_items']} repeated) for "
          f"{len(info['raters'])} raters. Drawn per repository: {info['drawn_per_repo']}")
    print(f"Written to {out}. Give raters only their own rater_<label>.csv. "
          f"Keep key.csv private.")
    return 0


if __name__ == "__main__":
    sys.exit(main())