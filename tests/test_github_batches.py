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