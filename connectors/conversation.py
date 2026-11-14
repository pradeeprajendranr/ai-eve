"""Collect conversation METADATA from GitHub issue and pull-request comments (opt-in).

What is stored per comment: who wrote it (as a salted pseudonym), which task (issue or PR)
it belongs to, when, how many words it had, whether it contains a question, whether it was
written on someone else's thread, and how many minutes after the previous person's message it
came. The comment TEXT is read in memory to count words and is never stored or returned.

Consent: a comment is collected only if consent_check(person_id, source, scope, when) says the
author had active consent when the comment was written. Bots and deleted accounts are skipped.

This module only collects and normalizes. It never scores.
"""

import re
from datetime import datetime, timezone
from itertools import islice

from privacy.pseudonyms import person_id_for_username
from schema.evidence import Evidence, EvidenceType

SOURCE = "github_comments"
SCOPE = "chat_metadata"
MAX_COMMENTS_PER_THREAD = 50
_QUESTION_RE = re.compile(r"\?(\s|$)")


def _task_id(repo_name: str, number: int) -> str:
    # Must equal connectors.github_connector.task_id_for_issue (a test checks this).
    return f"github:{repo_name}#{number}"


def _login(user):
    return user.login if user is not None else None


def _is_bot(user) -> bool:
    if user is None:
        return False
    return getattr(user, "type", None) == "Bot" or str(user.login).endswith("[bot]")


def _utc(value: datetime) -> datetime:
    """Compare times safely: naive values are taken as UTC."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _minutes_between(earlier: datetime, later: datetime):
    delta = (_utc(later) - _utc(earlier)).total_seconds() / 60
    return round(delta, 1) if delta >= 0 else None


def new_stats() -> dict:
    return {"threads": 0, "comments_seen": 0, "stored": 0, "skipped_no_consent": 0,
            "skipped_bot": 0, "skipped_deleted_account": 0}


def _thread_evidence(repo_name, issue, consent_check, stats):
    number = issue.number
    task_id = _task_id(repo_name, number)
    is_pull = getattr(issue, "pull_request", None) is not None
    thread_author = _login(issue.user)
    prior_author, prior_time = thread_author, issue.created_at
    rows = []
    comments = list(islice(issue.get_comments(), MAX_COMMENTS_PER_THREAD))
    comments.sort(key=lambda c: _utc(c.created_at))
    for comment in comments:
        stats["comments_seen"] += 1
        author = _login(comment.user)
        if author is None:
            stats["skipped_deleted_account"] += 1
        elif _is_bot(comment.user):
            stats["skipped_bot"] += 1
        else:
            person_id = person_id_for_username(author)
            if not consent_check(person_id, SOURCE, SCOPE, comment.created_at):
                stats["skipped_no_consent"] += 1
            else:
                body = comment.body or ""
                same_person_as_before = prior_author is not None and \
                    prior_author.casefold() == author.casefold()
                payload = {
                    "kind": "comment",
                    "number": number,
                    "comment_id": comment.id,
                    "on_pull_request": is_pull,
                    "words": len(body.split()),
                    "has_question": bool(_QUESTION_RE.search(body)),
                    "to_other": thread_author is None
                                or thread_author.casefold() != author.casefold(),
                    "response_minutes": None if same_person_as_before
                                        else _minutes_between(prior_time, comment.created_at),
                }
                rows.append(Evidence(
                    id=f"github:comment:{repo_name}#{number}:{comment.id}",
                    person_id=person_id, task_id=task_id,
                    evidence_type=EvidenceType.COLLABORATION, source=SOURCE,
                    timestamp=comment.created_at, payload=payload,
                    explanation="GitHub comment metadata collected (text not stored)."))
                stats["stored"] += 1
        if author is not None:
            prior_author, prior_time = author, comment.created_at   # bots also break "self-reply"
    return rows


def iter_conversation_evidence(repo_name, consent_check, client, limit=20, stats=None):
    """Yield (tasks, evidence) for each recent issue or PR thread, newest activity first."""
    stats = stats if stats is not None else new_stats()
    repo = client.get_repo(repo_name)
    for issue in islice(repo.get_issues(state="all", sort="updated", direction="desc"), limit):
        stats["threads"] += 1
        rows = _thread_evidence(repo_name, issue, consent_check, stats)
        if rows:
            yield [{"task_id": _task_id(repo_name, issue.number), "title": issue.title}], rows


def collect_conversation_evidence(repo_name, consent_check, client, limit=20):
    """Return (tasks, evidence, stats) for one repository."""
    stats = new_stats()
    tasks, evidence = {}, []
    for batch_tasks, batch_evidence in iter_conversation_evidence(
            repo_name, consent_check, client, limit, stats):
        for t in batch_tasks:
            tasks[t["task_id"]] = t
        evidence.extend(batch_evidence)
    return list(tasks.values()), evidence, stats