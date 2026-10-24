"""Collect and normalize public GitHub repository evidence without scoring it."""

import hashlib
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from github import Auth, Github

# Include the project root when this connector file is run directly.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from schema.evidence import Evidence, EvidenceType


load_dotenv(PROJECT_ROOT / ".env")

print("START: connector file is running")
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


def collect_repo_evidence(repo_name: str, token: str | None = None) -> tuple[list[dict], list[Evidence]]:
    """Fetch issues, PRs, reviews, merge state, and check runs for one repo.

    The task dictionaries contain only database task metadata. Evidence payloads
    contain identifiers and status metadata, never issue bodies or source code.
    """
    g = get_github_client(token)
    print("DEBUG repo name:", repr(repo_name))
    repo = g.get_repo(repo_name)  # use whatever variable is inside get_repo(...)

    tasks: list[dict] = []
    evidence: list[Evidence] = []

    # GitHub's issue endpoint also returns PR-shaped issues; both are tasks.
    for issue in repo.get_issues(state="all"):
        task_id = task_id_for_issue(repo_name, issue.number)
        username = issue.user.login
        tasks.append({"task_id": task_id, "title": issue.title})
        evidence.append(
            _make_evidence(
                evidence_id=f"github:issue:{repo_name}#{issue.number}",
                username=username,
                task_id=task_id,
                evidence_type=EvidenceType.COLLABORATION,
                timestamp=issue.created_at,
                payload={"kind": "issue", "number": issue.number, "state": issue.state},
                explanation="GitHub issue metadata collected.",
            )
        )

    for pull in repo.get_pulls(state="all"):
        task_id = task_id_for_issue(repo_name, pull.number)
        author = pull.user.login
        evidence.append(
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
                },
                explanation="GitHub pull request metadata collected.",
            )
        )
        evidence.append(
            _make_evidence(
                evidence_id=f"github:merge:{repo_name}#{pull.number}",
                username=author,
                task_id=task_id,
                evidence_type=EvidenceType.CODE,
                timestamp=pull.merged_at or pull.updated_at,
                payload={"kind": "merge_status", "number": pull.number, "merged": pull.merged, "merged_at": pull.merged_at.isoformat() if pull.merged_at else None},
                explanation="GitHub pull request merge status collected.",
            )
        )

        for review in pull.get_reviews():
            reviewer = review.user.login
            evidence.append(
                _make_evidence(
                    evidence_id=f"github:review:{repo_name}#{pull.number}:{review.id}",
                    username=reviewer,
                    task_id=task_id,
                    evidence_type=EvidenceType.COLLABORATION,
                    timestamp=review.submitted_at or pull.updated_at,
                    payload={"kind": "review", "number": pull.number, "review_id": review.id, "state": review.state},
                    explanation="GitHub pull request review metadata collected.",
                )
            )

        check_runs = repo.get_commit(pull.head.sha).get_check_runs()
        for check in check_runs:
            timestamp = check.completed_at or check.started_at or pull.updated_at
            evidence.append(
                _make_evidence(
                    evidence_id=f"github:check:{repo_name}#{pull.number}:{check.id}",
                    username=author,
                    task_id=task_id,
                    evidence_type=EvidenceType.CODE,
                    timestamp=timestamp,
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

    return tasks, evidence
