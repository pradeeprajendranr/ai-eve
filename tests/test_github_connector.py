from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from connectors.github_connector import (
    collect_repo_evidence,
    get_github_client,
    person_id_for_username,
    task_id_for_issue,
)
from db.models import Base, EvidenceRecord, Person, Task
from schema.evidence import Evidence, EvidenceType
from scripts.github_sync import save_collection


def test_person_id_is_stable_and_pseudonymous():
    first = person_id_for_username("ExampleUser")
    second = person_id_for_username("exampleuser")
    assert first == second
    assert first.startswith("gh_")
    assert "exampleuser" not in first


def test_task_id_includes_repo_and_issue_number():
    assert task_id_for_issue("owner/repo", 17) == "github:owner/repo#17"


def test_github_client_requires_a_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="GITHUB_TOKEN"):
        get_github_client()


def test_github_client_uses_supplied_token():
    with patch("connectors.github_connector.Github") as github_constructor:
        result = get_github_client("read-only-token")
    assert result is github_constructor.return_value
    github_constructor.assert_called_once()


def test_collect_repo_evidence_normalizes_issues_pr_reviews_merge_and_checks():
    created = datetime(2026, 1, 2, tzinfo=timezone.utc)
    issue = SimpleNamespace(
        number=7,
        title="Add feature",
        user=SimpleNamespace(login="author"),
        created_at=created,
        state="closed",
    )
    review = SimpleNamespace(
        id=81,
        user=SimpleNamespace(login="reviewer"),
        submitted_at=created,
        state="APPROVED",
    )
    pull = SimpleNamespace(
        number=7,
        user=SimpleNamespace(login="author"),
        created_at=created,
        updated_at=created,
        merged_at=created,
        merged=True,
        state="closed",
        draft=False,
        base=SimpleNamespace(ref="main"),
        head=SimpleNamespace(ref="feature", sha="abc123"),
        get_reviews=Mock(return_value=[review]),
    )
    check = SimpleNamespace(
        id=99,
        name="tests",
        status="completed",
        conclusion="success",
        completed_at=created,
        started_at=created,
    )
    repo = Mock()
    repo.get_issues.return_value = [issue]
    repo.get_pulls.return_value = [pull]
    repo.get_commit.return_value.get_check_runs.return_value = [check]
    github_client = Mock()
    github_client.get_repo.return_value = repo

    with patch("connectors.github_connector.get_github_client", return_value=github_client):
        tasks, evidence = collect_repo_evidence("owner/repo", token="read-only")

    assert tasks == [{"task_id": "github:owner/repo#7", "title": "Add feature"}]
    assert len(evidence) == 5
    assert all(item.task_id == "github:owner/repo#7" for item in evidence)
    assert all(item.source == "github" for item in evidence)
    assert all(item.verification is None and item.confidence is None for item in evidence)
    assert {item.payload["kind"] for item in evidence} == {
        "issue", "pull_request", "merge_status", "review", "check_run"
    }
    assert evidence[-1].person_id == person_id_for_username("author")
    assert "author" not in str([item.model_dump() for item in evidence])
    repo.get_commit.assert_called_once_with("abc123")


def test_save_collection_persists_task_person_and_evidence():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    evidence = [
        # A schema Evidence object is the connector-to-database boundary.
        Evidence(
            id="gh:test",
            person_id="gh_pseudonym",
            task_id="github:owner/repo#1",
            evidence_type=EvidenceType.CODE,
            source="github",
            timestamp=datetime(2026, 1, 2, tzinfo=timezone.utc),
            payload={"kind": "pull_request"},
            explanation="PR metadata collected.",
        )
    ]

    with Session(engine) as session:
        count = save_collection(
            [{"task_id": "github:owner/repo#1", "title": "Example"}], evidence, session
        )
        saved_task = session.scalar(select(Task))
        saved_person = session.scalar(select(Person))
        saved_evidence = session.scalar(select(EvidenceRecord))

    assert count == 1
    assert saved_task.title == "Example"
    assert saved_person.person_id == "gh_pseudonym"
    assert saved_evidence.payload == {"kind": "pull_request"}


def test_cli_main_collects_and_saves_one_repo(monkeypatch):
    from scripts import github_sync

    tasks = [{"task_id": "github:owner/repo#1", "title": "Example"}]
    evidence = [object()]
    session_context = MagicMock()
    session = session_context.__enter__.return_value
    monkeypatch.setattr("sys.argv", ["github_sync", "owner/repo"])
    monkeypatch.setattr(github_sync, "collect_repo_evidence", Mock(return_value=(tasks, evidence)))
    monkeypatch.setattr(github_sync, "SessionLocal", Mock(return_value=session_context))
    save = Mock(return_value=1)
    monkeypatch.setattr(github_sync, "save_collection", save)

    github_sync.main()

    github_sync.collect_repo_evidence.assert_called_once_with("owner/repo")
    save.assert_called_once_with(tasks, evidence, session)
