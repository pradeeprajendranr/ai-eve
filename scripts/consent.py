"""Manage consent for conversation and meeting data.

Usage (PowerShell, from the project folder, venv active):
  python scripts/consent.py grant  alice github_comments chat_metadata
  python scripts/consent.py grant  alice meeting_import action_items --since 2026-10-01
  python scripts/consent.py revoke alice github_comments
  python scripts/consent.py delete alice github_comments            (dry run)
  python scripts/consent.py delete alice github_comments --apply
  python scripts/consent.py list [alice]

The first argument after the command is a GitHub USERNAME. It is converted to the salted
pseudonym straight away; the username is never written to the database.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from privacy import consent
from privacy.pseudonyms import person_id_for_username

ACTOR = "cli:consent"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    grant = sub.add_parser("grant")
    grant.add_argument("username")
    grant.add_argument("source", choices=consent.SOURCES)
    grant.add_argument("scope", choices=consent.SCOPES)
    grant.add_argument("--since", type=lambda v: datetime.strptime(v, "%Y-%m-%d"),
                       help="YYYY-MM-DD. Consent also covers activity from this date, "
                            "only when the person has agreed to that. Default: from now.")
    revoke = sub.add_parser("revoke")
    revoke.add_argument("username")
    revoke.add_argument("source", choices=consent.SOURCES)
    revoke.add_argument("--scope", choices=consent.SCOPES, default=None)
    delete = sub.add_parser("delete")
    delete.add_argument("username")
    delete.add_argument("source", choices=consent.SOURCES)
    delete.add_argument("--apply", action="store_true")
    listing = sub.add_parser("list")
    listing.add_argument("username", nargs="?")
    return parser


def main(argv=None, session_factory=None) -> int:
    args = build_parser().parse_args(argv)
    factory = session_factory or SessionLocal
    with factory() as session:
        if args.command == "list":
            pid = person_id_for_username(args.username) if args.username else None
            rows = consent.list_consents(session, pid)
            for r in rows:
                state = "ACTIVE" if r["revoked_at"] is None else f"revoked {r['revoked_at']}"
                print(f"{r['person_id'][:14]}  {r['source']:<18} {r['scope']:<20} "
                      f"granted {r['granted_at']}  {state}")
            print(f"{len(rows)} record(s).")
            return 0
        pid = person_id_for_username(args.username)
        if args.command == "grant":
            cid = consent.grant(session, pid, args.source, args.scope, ACTOR, now=args.since)
            session.commit()
            print(f"Consent recorded (id {cid}) for {pid[:14]}...: {args.source} / {args.scope}"
                  + (f", covering activity from {args.since.date()}" if args.since else ""))
        elif args.command == "revoke":
            n = consent.revoke(session, pid, args.source, args.scope, ACTOR)
            session.commit()
            print(f"Revoked {n} consent record(s). Collection for this source has stopped. "
                  f"To delete data already collected, run the 'delete' command.")
        elif args.command == "delete":
            try:
                result = consent.delete_collected(session, pid, args.source,
                                                  apply=args.apply, actor=ACTOR)
            except ValueError as err:
                print(f"STOP: {err}")
                return 1
            session.commit()
            verb = "Deleted" if args.apply else "Would delete"
            print(f"{verb} {result['evidence']} evidence record(s). "
                  + ("" if args.apply else "Run again with --apply to delete."))
    return 0


if __name__ == "__main__":
    sys.exit(main())