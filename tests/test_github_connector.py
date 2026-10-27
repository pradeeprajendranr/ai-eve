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


