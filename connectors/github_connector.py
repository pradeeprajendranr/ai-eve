"""Collect and normalize public GitHub repository evidence without scoring it."""

import hashlib
import os
import re
import sys
from datetime import datetime
from itertools import islice
from pathlib import Path

from dotenv import load_dotenv
from github import Auth, Github, GithubException

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.deadlines import extract_due_date
from connectors.images import extract_image_urls, fetch_image
from schema.evidence import Evidence, EvidenceType
from textkit.features import build_features, task_features
from textkit.imagekit import screenshot_features
from textkit.ocr import read_text

load_dotenv(PROJECT_ROOT / ".env")

# "closes #12", "fixes #7", "resolved #3" in a PR description = linked to a task
_LINK_RE = re.compile(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#\d+", re.IGNORECASE)

DOC_EXTENSIONS = (".md", ".markdown", ".txt", ".rst")
MAX_DOCS_PER_PR = 5
MAX_DOC_BYTES = 200_000

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
MAX_SHOTS_PER_TASK = 5
MAX_IMAGE_FILE_BYTES = 1_000_000      # the contents API only returns files up to about 1 MB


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


def _make_evidence(*, evidence_id, username, task_id, evidence_type, timestamp, payload, explanation):
    """Create a normalized evidence object from GitHub metadata."""
    return Evidence(id=evidence_id, person_id=person_id_for_username(username),
                    task_id=task_id, evidence_type=evidence_type, source="github",
                    timestamp=timestamp, payload=payload, explanation=explanation)


def _pr_files(pull) -> list:
    """The files a PR changed (fetched once and shared). A GitHub error means no files."""
    get_files = getattr(pull, "get_files", None)
    if get_files is None:
        return []
    try:
        return list(get_files())
    except GithubException:
        return []


def _document_evidence(repo, repo_name, pull, task_id, author, all_files):
    """One evidence row per documentation file the PR added or changed.

    The text is read in memory, turned into features (statistics, a content hash, a copy
    sketch and a topic vector) and discarded: no document text is ever stored.
    """
    files = [f for f in all_files
             if f.status != "removed" and f.filename.lower().endswith(DOC_EXTENSIONS)]
    task_part = task_features(f"{pull.title or ''}\n{pull.body or ''}")
    rows = []
    for f in files[:MAX_DOCS_PER_PR]:
        try:
            content = repo.get_contents(f.filename, ref=pull.head.sha)
            if content.size > MAX_DOC_BYTES:
                continue
            text = content.decoded_content.decode("utf-8", errors="replace")
        except GithubException:
            continue                        # unreadable file: skip it, never stop the sync
        path_id = hashlib.sha1(f.filename.encode("utf-8")).hexdigest()[:12]
        rows.append(_make_evidence(
            evidence_id=f"github:doc:{repo_name}#{pull.number}:{path_id}",
            username=author, task_id=task_id, evidence_type=EvidenceType.DOCUMENT,
            timestamp=pull.created_at,
            payload={"kind": "document", "number": pull.number, "path": f.filename,
                     "status": f.status, "additions": f.additions, "deletions": f.deletions,
                     **build_features(text), **task_part},
            explanation="Documentation file features collected (text not stored)."))
    return rows


def _screenshot_evidence(repo, repo_name, *, number, task_id, author, timestamp,
                         title, body, files=(), ref=None):
    """One evidence row per screenshot attached to a task: images linked in its description
    (GitHub-hosted only) and image files committed in the PR.

    The image and any text read from it (OCR) are turned into features and discarded.
    """
    task_text = f"{title or ''}\n{body or ''}"
    candidates = []                                   # (source, path, image bytes)
    for url in extract_image_urls(body)[:MAX_SHOTS_PER_TASK]:
        data = fetch_image(url)
        if data:
            candidates.append(("description", None, data))
    for f in files:
        if len(candidates) >= MAX_SHOTS_PER_TASK:
            break
        if f.status == "removed" or not f.filename.lower().endswith(IMAGE_EXTENSIONS):
            continue
        try:
            content = repo.get_contents(f.filename, ref=ref)
            if content.size > MAX_IMAGE_FILE_BYTES:
                continue
            candidates.append(("file", f.filename, content.decoded_content))
        except (GithubException, AssertionError, ValueError):
            continue                                  # unreadable image: skip it, never stop the sync
    rows, seen = [], set()
    for source, path, data in candidates:
        features = screenshot_features(data, task_text, read_text)
        if features is None or features["sha256"] in seen:
            continue                                  # not an image, too small, or a duplicate
        seen.add(features["sha256"])
        rows.append(_make_evidence(
            evidence_id=f"github:shot:{repo_name}#{number}:{features['sha256'][:12]}",
            username=author, task_id=task_id, evidence_type=EvidenceType.SCREENSHOT,
            timestamp=timestamp,
            payload={"kind": "screenshot", "number": number, "source": source, "path": path,
                     **features},
            explanation="Screenshot features collected (image and text not stored)."))
    return rows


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
        # The deadline can come from a label, the issue text, or the milestone.
        # Only the extracted date is stored, never the text itself.
        labels = [label.name for label in (getattr(issue, "labels", None) or [])]
        due_at, due_source = extract_due_date(
            getattr(issue, "body", None), labels, milestone.due_on if milestone else None)
        ev = _make_evidence(
            evidence_id=f"github:issue:{repo_name}#{issue.number}",
            username=_login(issue.user), task_id=task_id,
            evidence_type=EvidenceType.COLLABORATION, timestamp=issue.created_at,
            payload={
                "kind": "issue",
                "number": issue.number,
                "state": issue.state,
                "created_at": _iso(issue.created_at),
                "closed_at": _iso(issue.closed_at),
                "due_on": due_at,
                "due_source": due_source,
                "author_is_bot": _is_bot(issue.user),
            },
            explanation="GitHub issue metadata collected.",
        )
        batch = [ev]
        if not getattr(issue, "pull_request", None):      # a PR's screenshots are read from the PR
            batch.extend(_screenshot_evidence(
                repo, repo_name, number=issue.number, task_id=task_id, author=_login(issue.user),
                timestamp=issue.created_at, title=issue.title, body=getattr(issue, "body", None)))
        yield [task], batch

    pulls = repo.get_pulls(state="all", sort="created", direction="desc")
    for pull in islice(pulls, limit):
        task_id = task_id_for_issue(repo_name, pull.number)
        task = {"task_id": task_id, "title": pull.title}
        author = _login(pull.user)
        batch = []
        batch.append(_make_evidence(
            evidence_id=f"github:pull:{repo_name}#{pull.number}", username=author,
            task_id=task_id, evidence_type=EvidenceType.CODE, timestamp=pull.created_at,
            payload={
                "kind": "pull_request", "number": pull.number, "state": pull.state,
                "draft": pull.draft, "head_sha": pull.head.sha, "created_at": _iso(pull.created_at),
                "changed_lines": (pull.additions or 0) + (pull.deletions or 0),
                "linked_issue": bool(_LINK_RE.search(pull.body or "")),  # flag only, text not stored
                "author_is_bot": _is_bot(pull.user),
            },
            explanation="GitHub pull request metadata collected."))
        batch.append(_make_evidence(
            evidence_id=f"github:merge:{repo_name}#{pull.number}", username=author,
            task_id=task_id, evidence_type=EvidenceType.CODE,
            timestamp=pull.merged_at or pull.updated_at,
            payload={"kind": "merge_status", "number": pull.number,
                     "merged": pull.merged, "merged_at": _iso(pull.merged_at)},
            explanation="GitHub pull request merge status collected."))
        for review in pull.get_reviews():
            batch.append(_make_evidence(
                evidence_id=f"github:review:{repo_name}#{pull.number}:{review.id}",
                username=_login(review.user), task_id=task_id,
                evidence_type=EvidenceType.COLLABORATION,
                timestamp=review.submitted_at or pull.updated_at,
                payload={"kind": "review", "number": pull.number,
                                                 "review_id": review.id, "state": review.state, "body_words": len((getattr(review, "body", None) or "").split()), "reviewer_is_bot": _is_bot(review.user)},
                explanation="GitHub pull request review metadata collected."))
        for check in repo.get_commit(pull.head.sha).get_check_runs():
            batch.append(_make_evidence(
                evidence_id=f"github:check:{repo_name}#{pull.number}:{check.id}",
                username=author, task_id=task_id, evidence_type=EvidenceType.CODE,
                timestamp=check.completed_at or check.started_at or pull.updated_at,
                payload={"kind": "check_run", "number": pull.number, "check_id": check.id,
                         "name": check.name, "status": check.status,
                         "conclusion": check.conclusion, "head_sha": pull.head.sha},
                explanation="GitHub CI check result collected for the pull request."))
        files = _pr_files(pull)
        batch.extend(_document_evidence(repo, repo_name, pull, task_id, author, files))
        batch.extend(_screenshot_evidence(
            repo, repo_name, number=pull.number, task_id=task_id, author=author,
            timestamp=pull.created_at, title=pull.title, body=pull.body, files=files,
            ref=pull.head.sha))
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