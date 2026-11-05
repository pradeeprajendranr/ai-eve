"""One-time rebuild after switching to (or changing) the secret pseudonym salt.

Removes the evidence, computed scores and people made under the OLD scheme, so a fresh sync can
re-create them under the current salt. Kept: tasks and their manager deadlines, manager
overrides, and the audit log. A backup copy of the SQLite database is made first.

Usage:  python scripts/rebuild_pseudonyms.py --yes
Then:   python scripts/run_pipeline.py owner/repo --limit 50
"""

import argparse
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from privacy.pseudonyms import get_salt
from privacy.scheme import rebuild


def backup_sqlite() -> str:
    """Copy the SQLite database file next to itself. Returns the backup path ('' if not SQLite)."""
    url = os.getenv("DATABASE_URL", "sqlite:///ai_eve.db")
    if not url.startswith("sqlite:///"):
        return ""
    source = Path(url.removeprefix("sqlite:///"))
    if not source.is_absolute():
        source = Path.cwd() / source
    if not source.exists():
        return ""
    target = source.with_name(f"{source.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(source, target)
    return str(target)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="confirm that you want to rebuild")
    args = parser.parse_args(argv)
    if not args.yes:
        print("This removes all evidence, computed scores and people so they can be re-collected "
              "under the current salt.\nRun again with --yes to continue.")
        return 1
    try:
        salt = get_salt()                               # refuse a missing or weak salt before touching anything
    except ValueError as err:
        print(f"STOP: {err}")
        return 1
    if salt is None:
        print("STOP: Set AIEVE_PSEUDONYM_SALT in .env first (a rebuild without a salt changes nothing).\n"
              "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
        return 1
    try:
        with SessionLocal() as session:
            backup = backup_sqlite()
            if backup:
                print(f"Backup written to {backup}")
            counts = rebuild(session)
    except ValueError as err:
        print(f"STOP: {err}")
        return 1
    print("Removed:", ", ".join(f"{k}={v}" for k, v in counts.items()))
    print("Next: python scripts/run_pipeline.py <owner/repo> --limit 50")
    print("Then update each employee key's identity with: python scripts/pseudonym.py <github-username>")
    return 0


if __name__ == "__main__":
    sys.exit(main())