"""Collect comment metadata for people who have given consent.

Usage (PowerShell, project folder, venv active):
  python scripts/conversation_sync.py owner/name --limit 20

Only people with active consent (see scripts/consent.py) are collected. Comment text is
never stored. Everyone else's comments are counted as skipped, not kept.
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.conversation import SCOPE, SOURCE, iter_conversation_evidence, new_stats
from privacy import consent


def main(argv=None, session_factory=None, client=None, save=None, guard=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo", help="Repository, for example owner/name")
    parser.add_argument("--limit", type=int, default=20,
                        help="Most recently active issues and PRs to read (default 20)")
    args = parser.parse_args(argv)

    if session_factory is None:
        from db.database import SessionLocal as session_factory
    if client is None:
        from connectors.github_connector import get_github_client
        client = get_github_client()
    if save is None:
        from scripts.github_sync import save_collection as save
    if guard is None:
        from privacy.scheme import SchemeMismatch, check_scheme

        def guard(session):
            try:
                check_scheme(session)
            except SchemeMismatch as err:
                raise SystemExit(f"STOP: {err}")

    stats, saved = new_stats(), 0
    with session_factory() as session:
        guard(session)
        if not consent.list_consents(session, active_only=True):
            print("No active consent records, so nothing can be collected.\n"
                  "Grant consent first, for example:\n"
                  f"  python scripts/consent.py grant <username> {SOURCE} {SCOPE}")
            return 1

        def allowed(person_id, source, scope, when):
            return consent.has_consent(session, person_id, source, scope, at=when)

        for tasks, evidence in iter_conversation_evidence(args.repo, allowed, client,
                                                          args.limit, stats):
            save(tasks, evidence, session)
            saved += len(evidence)
            print(f" saved so far: {saved} comment records", flush=True)
    print(f"Done: {saved} comment records stored from {stats['threads']} threads "
          f"({stats['comments_seen']} comments seen). Skipped: "
          f"{stats['skipped_no_consent']} without consent, {stats['skipped_bot']} bots, "
          f"{stats['skipped_deleted_account']} deleted accounts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())