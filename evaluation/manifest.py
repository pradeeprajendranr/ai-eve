"""Build the reproducibility manifest for a frozen snapshot.

The manifest records what the evaluation ran on: repositories, counts, time range, the scoring
profile (version and SHA-256 of its YAML), the git commit and whether the working tree was dirty,
the pseudonym-salt FINGERPRINT (never the salt), and the Python and package versions.

It contains no salt, no person ids, no usernames and no absolute paths (they can contain your
own name). Repository names are public.
"""

import hashlib
import json
import platform
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from sqlalchemy import MetaData, Table, func, select

from evaluation import sampling

MANIFEST_VERSION = "snapshot-manifest-v1"
PACKAGES = ("SQLAlchemy", "alembic", "pydantic", "fastapi", "uvicorn", "PyGithub", "PyYAML",
            "streamlit", "pytest")
_TASK_RE = re.compile(r"^github:(?P<repo>[^#\s]+)#\d+$")


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def profile_info(root, name: str = "developer") -> dict:
    import yaml
    path = Path(root) / "scoring" / "profiles" / f"{name}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Scoring profile not found: scoring/profiles/{name}.yaml")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {"name": name, "version": data.get("version"), "sha256": file_sha256(path)}


def git_info(root, runner=subprocess.run) -> dict:
    """Commit and dirty flag. Never raises: a missing git is recorded, not fatal."""
    def run(*args):
        return runner(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
    try:
        head = run("rev-parse", "HEAD")
        if head.returncode != 0:
            return {"commit": None, "dirty": None, "error": "not a git repository"}
        status = run("status", "--porcelain")
        return {"commit": head.stdout.strip(),
                "dirty": bool(status.stdout.strip()) if status.returncode == 0 else None}
    except (OSError, subprocess.SubprocessError) as err:
        return {"commit": None, "dirty": None, "error": type(err).__name__}


def package_versions(names=PACKAGES) -> dict:
    found = {}
    for name in names:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


def database_summary(conn) -> dict:
    evidence = Table("evidence", MetaData(), autoload_with=conn)
    rows = conn.execute(select(evidence.c.task_id, evidence.c.person_id)).all()
    tasks = {t for t, _ in rows}
    per_repo = Counter()
    for task in tasks:
        match = _TASK_RE.match(task or "")
        if match:
            per_repo[match["repo"]] += 1
    eligible, report = sampling.eligible_prs(conn)
    eligible_per_repo = Counter(e["repo"] for e in eligible)
    repositories = {
        repo: {"tasks": per_repo[repo],
               "pull_requests": report["per_repo"].get(repo, {}).get("pull_requests", 0),
               "eligible_merged_human_prs": eligible_per_repo.get(repo, 0)}
        for repo in sorted(per_repo)}
    low, high = conn.execute(select(func.min(evidence.c.timestamp),
                                    func.max(evidence.c.timestamp))).one()
    by_type = {}
    if "evidence_type" in evidence.c:
        by_type = dict(sorted(conn.execute(
            select(evidence.c.evidence_type, func.count()).group_by(evidence.c.evidence_type)).all()))
    return {"tasks": len(tasks), "evidence_rows": len(rows), "evidence_by_type": by_type,
            "people_count": len({p for _, p in rows}),
            "first_evidence": str(low) if low else None, "last_evidence": str(high) if high else None,
            "repositories": repositories, "eligible_prs_total": report["totals"].get("eligible", 0)}


def build_manifest(conn, db_file: Path, root, scheme: dict, profile_name: str = "developer",
                   git=None, now: datetime = None) -> dict:
    """`scheme` is {"salted": bool, "fingerprint": str or None}; the salt itself is never passed in."""
    when = now or datetime.now(timezone.utc)
    return {
        "manifest_version": MANIFEST_VERSION,
        "created_at": when.isoformat(timespec="seconds"),
        "database": {"file": Path(db_file).name, "bytes": Path(db_file).stat().st_size,
                     "sha256": file_sha256(db_file), **database_summary(conn)},
        "profile": profile_info(root, profile_name),
        "pseudonyms": {"salted": bool(scheme.get("salted")),
                       "salt_fingerprint": scheme.get("fingerprint")},
        "git": git if git is not None else git_info(root),
        "environment": {"python": platform.python_version(), "platform": platform.system(),
                        "packages": package_versions()},
    }


def dumps(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, sort_keys=False)