"""Import meeting attendance and action items for people who have given consent.

Usage (PowerShell, project folder, venv active):
  python scripts/meeting_import.py --attendance attendance.csv --actions actions.csv

Either file may be given alone. Templates: docs/templates/. Only people with active consent
(see scripts/consent.py: sources meeting_import, scopes meeting_attendance / action_items) are
imported. Usernames are never stored. Delete your CSV files when you are done with them.
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.meeting_import import import_actions, import_attendance, new_stats
from privacy import consent


def main(argv=None, session_factory=None, save=None, guard=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attendance", help="attendance CSV file")
    parser.add_argument("--actions", help="action items CSV file")
    args = parser.parse_args(argv)
    if not args.attendance and not args.actions:
        parser.error("give --attendance and/or --actions")

    if session_factory is None:
        from db.database import SessionLocal as session_factory
    if save is None:
        from scripts.github_sync import save_collection as save
    if guard is None:
        from privacy.scheme import SchemeMismatch, check_scheme

        def guard(session):
            try:
                check_scheme(session)
            except SchemeMismatch as err:
                raise SystemExit(f"STOP: {err}")

    stats, problems, stored = new_stats(), [], 0
    with session_factory() as session:
        guard(session)

        def allowed(person_id, source, scope, when):
            return consent.has_consent(session, person_id, source, scope, at=when)

        try:
            batches = []
            if args.attendance:
                batches.append(import_attendance(args.attendance, allowed, stats, problems))
            if args.actions:
                batches.append(import_actions(args.actions, allowed, stats, problems))
        except (OSError, ValueError) as err:
            print(f"STOP: {err}")
            return 1
        for tasks, evidence in batches:
            if evidence:
                save(tasks, evidence, session)
                stored += len(evidence)
    for line in problems[:10]:
        print("  problem:", line)
    if len(problems) > 10:
        print(f"  ... and {len(problems) - 10} more problems")
    print(f"Done: {stored} records stored from {stats['rows']} rows. Skipped: "
          f"{stats['skipped_no_consent']} without consent, {stats['skipped_invalid']} invalid.")
    return 0 if not problems else 2


if __name__ == "__main__":
    sys.exit(main())
