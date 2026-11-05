"""Remove evidence (and what depends on it) older than the retention period.

Usage:  python scripts/retention.py              (dry run: only reports)
        python scripts/retention.py --apply      (really deletes)
        python scripts/retention.py --days 180   (override the profile's retention_days)
Run it on a schedule, for example weekly. The audit log is never purged by this script.
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from privacy.retention import purge
from scoring.engine import load_profile


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, help="keep this many days (default: profile privacy.retention_days)")
    parser.add_argument("--apply", action="store_true", help="really delete (default is a dry run)")
    args = parser.parse_args(argv)

    days = args.days or load_profile("developer").get("privacy", {}).get("retention_days", 365)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    with SessionLocal() as session:
        counts = purge(session, cutoff, apply=args.apply)
    verb = "Deleted" if args.apply else "Would delete (dry run)"
    print(f"Retention: keeping {days} days, cutoff {counts['cutoff']}")
    print(f"{verb}: {counts['evidence']} evidence rows, {counts['tasks']} tasks, "
          f"{counts['scores']} scores, {counts['people']} people")
    if not args.apply:
        print("Nothing was changed. Add --apply to delete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())