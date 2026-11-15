"""Freeze a snapshot of the database for the evaluation.

Usage (PowerShell, project folder, venv active):
  python scripts/freeze_snapshot.py snap-2026-11-20 --db ai_eve.db

Creates evaluation/snapshots/<name>/ with ai_eve.db (a consistent, read-only copy) and
manifest.json (repositories, counts, profile version and hash, git commit, salt fingerprint,
package versions). Never overwrites an existing snapshot. The manifest holds no salt and no
names; the snapshot folder is private (it contains the database) and is ignored by git.

Commit your work first: the snapshot records the git commit, and a dirty tree is refused
unless you pass --allow-dirty (then the manifest says so).
"""

import argparse
import os
import re
import shutil
import sqlite3
import stat
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from evaluation import manifest as mf

NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _make_writable(folder: Path) -> None:
    for path in folder.rglob("*"):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)


def _copy_database(src: Path, dst: Path) -> None:
    source = sqlite3.connect(str(src))
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)                       # consistent even if the app is running
        result = target.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        target.close()
        source.close()
    if result != "ok":
        raise RuntimeError(f"The copied database failed its integrity check: {result}")


def main(argv=None, guard=None, scheme=None, git=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="snapshot name, e.g. snap-2026-11-20")
    parser.add_argument("--db", default="ai_eve.db", help="SQLite database file")
    parser.add_argument("--profile", default="developer", help="scoring profile name")
    parser.add_argument("--out-root", default=str(PROJECT_ROOT / "evaluation" / "snapshots"))
    parser.add_argument("--allow-dirty", action="store_true",
                        help="freeze even with uncommitted changes (recorded in the manifest)")
    args = parser.parse_args(argv)

    if not NAME_RE.match(args.name):
        print("STOP: name must be 1-64 letters, digits, dot, dash or underscore.")
        return 1
    db = Path(args.db)
    if not db.is_file():
        print(f"STOP: database file not found: {db}")
        return 1
    target = Path(args.out_root) / args.name
    if target.exists():
        print(f"STOP: snapshot {args.name!r} already exists. Snapshots are never overwritten; "
              "choose a new name.")
        return 1

    engine = create_engine(f"sqlite:///{db.as_posix()}")
    try:
        if guard is None:
            from privacy.scheme import SchemeMismatch, check_scheme

            def guard(session):
                try:
                    check_scheme(session)
                except SchemeMismatch as err:
                    raise SystemExit(f"STOP: {err}")
        with Session(engine) as session:
            guard(session)
        if scheme is None:
            from privacy.scheme import current_scheme
            scheme = current_scheme()
        git = git if git is not None else mf.git_info(PROJECT_ROOT)
    finally:
        engine.dispose()
    if git.get("dirty") and not args.allow_dirty:
        print("STOP: you have uncommitted changes, so the snapshot would not match a git commit.\n"
              "Commit first (git add . ; git commit -m \"...\"), or use --allow-dirty.")
        return 1

    target.mkdir(parents=True)
    try:
        snapshot_db = target / "ai_eve.db"
        _copy_database(db, snapshot_db)
        copy_engine = create_engine(f"sqlite:///{snapshot_db.as_posix()}")
        try:
            with copy_engine.connect() as conn:
                manifest = mf.build_manifest(conn, snapshot_db, PROJECT_ROOT, scheme,
                                             args.profile, git)
        finally:
            copy_engine.dispose()
        (target / "manifest.json").write_text(mf.dumps(manifest), encoding="utf-8")
    except Exception as err:
        _make_writable(target)
        shutil.rmtree(target, ignore_errors=True)
        print(f"STOP: snapshot failed and was removed ({type(err).__name__}: {err})")
        return 1
    for path in (snapshot_db, target / "manifest.json"):
        os.chmod(path, stat.S_IREAD)

    d = manifest["database"]
    print(f"Snapshot {args.name} frozen: {d['tasks']} tasks, {d['evidence_rows']} evidence rows, "
          f"{len(d['repositories'])} repositories, {d['eligible_prs_total']} eligible PRs.")
    print(f"Profile {manifest['profile']['version']} (sha256 {manifest['profile']['sha256'][:12]}...), "
          f"git {str(manifest['git'].get('commit'))[:10]}"
          + (" (DIRTY)" if manifest["git"].get("dirty") else "") + ".")
    print(f"Private folder: {target}\nRecord the snapshot name, commit and profile hash in "
          f"docs/evaluation_protocol.md, then draw the sample from this snapshot:\n"
          f"  python scripts/make_rating_sheets.py --db \"{snapshot_db}\" --dry-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())