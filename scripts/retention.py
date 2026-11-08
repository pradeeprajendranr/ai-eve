"""Remove evidence (and what depends on it) older than the retention period.

Usage:  python scripts/retention.py              (dry run: only reports)
        python scripts/retention.py --apply      (really deletes)
        python scripts/retention.py --days 180   (override the profile's retention_days)
        python scripts/retention.py --audit      (the audit log instead, with its own longer period)
Run it on a schedule, for example weekly. Without --audit the audit log is never touched.
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from privacy.retention import purge, purge_audit
from scoring.engine import load_profile


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, help="keep this many days (default: profile privacy.retention_days)")
    parser.add_argument("--apply", action="store_true", help="really delete (default is a dry run)")
    parser.add_argument("--audit", action="store_true", help="purge the audit log instead of the evidence")
    args = parser.parse_args(argv)

    privacy = load_profile("developer").get("privacy", {})
    key = "audit_retention_days" if args.audit else "retention_days"
    days = args.days or privacy.get(key, 1095 if args.audit else 365)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    with SessionLocal() as session:
        counts = (purge_audit if args.audit else purge)(session, cutoff, apply=args.apply)
    verb = "Deleted" if args.apply else "Would delete (dry run)"
    print(f"Retention: keeping {days} days, cutoff {counts['cutoff']}")
    if args.audit:
        print(f"{verb}: {counts['audit_rows']} audit rows (the latest pseudonym-scheme record is always kept)")
        if not args.apply:
            print("Nothing was changed. Add --apply to delete.")
        return 0
    print(f"{verb}: {counts['evidence']} evidence rows, {counts['tasks']} tasks, "
          f"{counts['scores']} scores, {counts['people']} people")
    if not args.apply:
        print("Nothing was changed. Add --apply to delete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())