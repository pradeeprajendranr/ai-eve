"""Tests for the batched GitHub connector and sync CLI, using fakes (no network)."""

import sys
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from connectors import github_connector as gc
from scripts import github_sync

T = datetime(2026, 10, 1, tzinfo=timezone.utc)
T2 = datetime(2026, 10, 5, tzinfo=timezone.utc)


def _user(name):
    return NS(login=name)


def _fake_client():
    """Fake GitHub client: one issue, one merged PR with a review and a passing check."""
    issue = NS(number=1, title="Bug", user=_user("alice"), state="closed",
               created_at=T, closed_at=T2, milestone=None)
    pull = NS(number=2, title="Fix bug", user=_user("alice"), state="closed",
              draft=False, created_at=T, updated_at=T2, merged_at=T2, merged=True,
              additions=30, deletions=10, body="Closes #1", head=NS(sha="abc123"),
              get_reviews=lambda: [NS(id=77, user=_user("bob"),
                                      submitted_at=T2, state="APPROVED")])
    check = NS(id=5, name="tests", status="completed", conclusion="success",
               started_at=T, completed_at=T2)
    repo = NS(
        get_issues=lambda **kw: [issue],
        get_pulls=lambda **kw: [pull],
        get_commit=lambda sha: NS(get_check_runs=lambda: [check]),
    )
    return NS(get_repo=lambda name: repo)


def test_collect_normalizes_issue_pr_review_merge_and_check(monkeypatch):
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: _fake_client())

    tasks, evidence = gc.collect_repo_evidence("o/r", limit=5)

    assert {t["task_id"] for t in tasks} == {"github:o/r#1", "github:o/r#2"}
    kinds = sorted(e.payload["kind"] for e in evidence)
    assert kinds == ["check_run", "issue", "merge_status", "pull_request", "review"]

    pr = next(e for e in evidence if e.payload["kind"] == "pull_request")
    assert pr.payload["changed_lines"] == 40
    assert pr.payload["linked_issue"] is True
    # Privacy: person_id is a hash, never the username
    assert pr.person_id.startswith("gh_") and "alice" not in pr.person_id


def test_deleted_account_becomes_ghost_instead_of_crashing(monkeypatch):
    client = _fake_client()
    issue = NS(number=9, title="Old", user=None, state="open",
               created_at=T, closed_at=None, milestone=None)
    repo = client.get_repo("o/r")
    repo.get_issues = lambda **kw: [issue]
    repo.get_pulls = lambda **kw: []
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client)

    _, evidence = gc.collect_repo_evidence("o/r", limit=5)

    assert evidence[0].person_id == gc.person_id_for_username("ghost")


def test_cli_main_saves_each_batch(monkeypatch, capsys):
    batch = ([{"task_id": "github:o/r#1", "title": "Bug"}], [])
    monkeypatch.setattr(github_sync, "iter_repo_evidence",
                        lambda repo, limit=20: iter([batch, batch]))

    session = MagicMock()
    session_cm = MagicMock()
    session_cm.__enter__.return_value = session
    monkeypatch.setattr(github_sync, "SessionLocal", lambda: session_cm)
    monkeypatch.setattr(github_sync, "check_scheme", lambda session: None)
    monkeypatch.setattr(sys, "argv", ["github_sync.py", "o/r", "--limit", "3"])

    github_sync.main()

    assert session.commit.call_count == 2          # one commit per batch
    assert "Done: 2 tasks" in capsys.readouterr().out



def test_bot_author_is_flagged(monkeypatch):
    client = _fake_client()
    bot = NS(login="dependabot[bot]", type="Bot")
    issue = NS(number=9, title="Bump dep", user=bot, state="open",
               created_at=T, closed_at=None, milestone=None)
    repo = client.get_repo("o/r")
    repo.get_issues = lambda **kw: [issue]
    repo.get_pulls = lambda **kw: []
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client)

    _, evidence = gc.collect_repo_evidence("o/r", limit=5)

    assert evidence[0].payload["author_is_bot"] is True


def _one_issue(monkeypatch, issue):
    client = _fake_client()
    repo = client.get_repo("o/r")
    repo.get_issues = lambda **kw: [issue]
    repo.get_pulls = lambda **kw: []
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client)
    _, evidence = gc.collect_repo_evidence("o/r", limit=5)
    return evidence[0]


def test_issue_without_labels_or_body_has_no_deadline(monkeypatch):
    ev = _one_issue(monkeypatch, NS(number=3, title="x", user=_user("a"), state="open",
                                    created_at=T, closed_at=None, milestone=None))
    assert ev.payload["due_on"] is None and ev.payload["due_source"] is None


def test_deadline_from_issue_text_and_the_text_is_not_stored(monkeypatch):
    issue = NS(number=4, title="x", user=_user("a"), state="open", created_at=T,
               closed_at=None, milestone=None, labels=[],
               body="Secret internal details\nDue: 2026-11-05\nMore secrets")
    ev = _one_issue(monkeypatch, issue)
    assert ev.payload["due_on"] == "2026-11-05T23:59:59+00:00"
    assert ev.payload["due_source"] == "body"
    assert "Secret" not in str(ev.payload)


def test_deadline_from_label_beats_milestone(monkeypatch):
    issue = NS(number=5, title="x", user=_user("a"), state="open", created_at=T,
               closed_at=None, labels=[NS(name="bug"), NS(name="due:2026-11-05")],
               milestone=NS(due_on=datetime(2026, 12, 1, tzinfo=timezone.utc)))
    ev = _one_issue(monkeypatch, issue)
    assert ev.payload["due_source"] == "label"
    assert ev.payload["due_on"] == "2026-11-05T23:59:59+00:00"


def test_deadline_from_milestone_still_works(monkeypatch):
    issue = NS(number=6, title="x", user=_user("a"), state="open", created_at=T, closed_at=None,
               milestone=NS(due_on=datetime(2026, 12, 1, tzinfo=timezone.utc)))
    ev = _one_issue(monkeypatch, issue)
    assert ev.payload["due_source"] == "milestone"
    assert ev.payload["due_on"].startswith("2026-12-01")

def test_pull_request_payload_has_its_opening_time(monkeypatch):
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: _fake_client())
    _, evidence = gc.collect_repo_evidence("o/r", limit=5)
    pr = next(e for e in evidence if e.payload["kind"] == "pull_request")
    assert pr.payload["created_at"] == T.isoformat()