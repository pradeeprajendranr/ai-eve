"""Collect and normalize public GitHub repository evidence without scoring it."""

import hashlib
import os
import re
import sys
from datetime import datetime
from itertools import islice
from pathlib import Path

from dotenv import load_dotenv
from github import Auth, Github

# Include the project root when this connector file is run directly.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from schema.evidence import Evidence, EvidenceType

load_dotenv(PROJECT_ROOT / ".env")

# "closes #12", "fixes #7", "resolved #3" in a PR description = linked to a task
_LINK_RE = re.compile(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#\d+", re.IGNORECASE)


def person_id_for_username(username: str) -> str:
    """Return a stable pseudonymous identifier without storing the username."""
    normalized = username.casefold().encode("utf-8")
    return "gh_" + hashlib.sha256(normalized).hexdigest()


def task_id_for_issue(repo_name: str, issue_number: int) -> str:
    """Build the stable task identifier used for a repository issue or PR."""
    return f"github:{repo_name}#{issue_number}"


def get_github_client(token: str | None = None) -> Github:
    """Create an authenticated PyGithub client from the read-only .env token."""
    access_token = token or os.getenv("GITHUB_TOKEN")
    if not access_token:
        raise ValueError("Set GITHUB_TOKEN in the project .env file.")
    return Github(auth=Auth.Token(access_token))


def _login(user) -> str:
    """GitHub returns no user for deleted accounts; treat them as one 'ghost'."""
    return user.login if user is not None else "ghost"


def _iso(value) -> str | None:
    return value.isoformat() if value else None

def _is_bot(user) -> bool:
    """Dependabot, pre-commit-ci, etc. are not people and must not get person scores."""
    if user is None:
        return False
    return getattr(user, "type", None) == "Bot" or str(user.login).endswith("[bot]")

def _make_evidence(
    *,
    evidence_id: str,
    username: str,
    task_id: str,
    evidence_type: EvidenceType,
    timestamp: datetime,
    payload: dict,
    explanation: str,
) -> Evidence:
    """Create a normalized evidence object from GitHub metadata."""
    return Evidence(
        id=evidence_id,
        person_id=person_id_for_username(username),
        task_id=task_id,
        evidence_type=evidence_type,
        source="github",
        timestamp=timestamp,
        payload=payload,
        explanation=explanation,
    )


def iter_repo_evidence(repo_name: str, token: str | None = None, limit: int = 20):
    """Yield (tasks, evidence) in small batches: one per issue, then one per PR.

    Only the `limit` most recent issues and PRs are read, so a first run is quick.
    Payloads hold status metadata only, never issue text or source code.
    """
    g = get_github_client(token)
    repo = g.get_repo(repo_name)

    issues = repo.get_issues(state="all", sort="created", direction="desc")
    for issue in islice(issues, limit):
        task_id = task_id_for_issue(repo_name, issue.number)
        task = {"task_id": task_id, "title": issue.title}
        milestone = getattr(issue, "milestone", None)
        ev = _make_evidence(
            evidence_id=f"github:issue:{repo_name}#{issue.number}",
            username=_login(issue.user),
            task_id=task_id,
            evidence_type=EvidenceType.COLLABORATION,
            timestamp=issue.created_at,
            payload={
                "kind": "issue",
                "number": issue.number,
                "state": issue.state,
                "created_at": _iso(issue.created_at),
                "closed_at": _iso(issue.closed_at),
                "due_on": _iso(milestone.due_on) if milestone else None,
                "author_is_bot": _is_bot(issue.user),
            },
            explanation="GitHub issue metadata collected.",
        )
        yield [task], [ev]

    pulls = repo.get_pulls(state="all", sort="created", direction="desc")
    for pull in islice(pulls, limit):
        task_id = task_id_for_issue(repo_name, pull.number)
        task = {"task_id": task_id, "title": pull.title}
        author = _login(pull.user)
        batch: list[Evidence] = []

        batch.append(
            _make_evidence(
                evidence_id=f"github:pull:{repo_name}#{pull.number}",
                username=author,
                task_id=task_id,
                evidence_type=EvidenceType.CODE,
                timestamp=pull.created_at,
                payload={
                    "kind": "pull_request",
                    "number": pull.number,
                    "state": pull.state,
                    "draft": pull.draft,
                    "head_sha": pull.head.sha,
                    "changed_lines": (pull.additions or 0) + (pull.deletions or 0),
                    "linked_issue": bool(_LINK_RE.search(pull.body or "")), 
                    "author_is_bot": _is_bot(pull.user), # flag only, text not stored
                },
                explanation="GitHub pull request metadata collected.",
            )
        )
        batch.append(
            _make_evidence(
                evidence_id=f"github:merge:{repo_name}#{pull.number}",
                username=author,
                task_id=task_id,
                evidence_type=EvidenceType.CODE,
                timestamp=pull.merged_at or pull.updated_at,
                payload={
                    "kind": "merge_status",
                    "number": pull.number,
                    "merged": pull.merged,
                    "merged_at": _iso(pull.merged_at),
                },
                explanation="GitHub pull request merge status collected.",
            )
        )

        for review in pull.get_reviews():
            batch.append(
                _make_evidence(
                    evidence_id=f"github:review:{repo_name}#{pull.number}:{review.id}",
                    username=_login(review.user),
                    task_id=task_id,
                    evidence_type=EvidenceType.COLLABORATION,
                    timestamp=review.submitted_at or pull.updated_at,
                    payload={
                        "kind": "review",
                        "number": pull.number,
                        "review_id": review.id,
                        "state": review.state,
                    },
                    explanation="GitHub pull request review metadata collected.",
                )
            )

        for check in repo.get_commit(pull.head.sha).get_check_runs():
            batch.append(
                _make_evidence(
                    evidence_id=f"github:check:{repo_name}#{pull.number}:{check.id}",
                    username=author,
                    task_id=task_id,
                    evidence_type=EvidenceType.CODE,
                    timestamp=check.completed_at or check.started_at or pull.updated_at,
                    payload={
                        "kind": "check_run",
                        "number": pull.number,
                        "check_id": check.id,
                        "name": check.name,
                        "status": check.status,
                        "conclusion": check.conclusion,
                        "head_sha": pull.head.sha,
                    },
                    explanation="GitHub CI check result collected for the pull request.",
                )
            )

        yield [task], batch


def collect_repo_evidence(repo_name: str, token: str | None = None, limit: int = 20):
    """Return (tasks, evidence) lists for one repo (kept for existing callers and tests)."""
    tasks: dict[str, dict] = {}
    evidence: list[Evidence] = []
    for batch_tasks, batch_evidence in iter_repo_evidence(repo_name, token, limit):
        for t in batch_tasks:
            tasks[t["task_id"]] = t
        evidence.extend(batch_evidence)
    return list(tasks.values()), evidence