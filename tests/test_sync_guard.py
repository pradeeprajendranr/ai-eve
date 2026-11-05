"""The sync refuses to run when the pseudonym scheme does not match the database."""
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from privacy.pseudonyms import SALT_ENV
from scripts import github_sync

SALT = "a-long-random-secret-value-123"


@pytest.fixture
def maker(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
        c.exec_driver_sql("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                          "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload JSON, "
                          "verification FLOAT, confidence FLOAT, explanation TEXT)")
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(github_sync, "SessionLocal", maker)
    monkeypatch.setattr(sys, "argv", ["github_sync.py", "o/r"])
    return maker


def test_a_changed_salt_stops_the_sync_before_anything_is_collected(maker, monkeypatch):
    monkeypatch.setattr(github_sync, "iter_repo_evidence", lambda *a, **k: iter([]))
    github_sync.main()                                         # first run records "no salt"
    called = []
    monkeypatch.setattr(github_sync, "iter_repo_evidence", lambda *a, **k: called.append(1) or iter([]))
    monkeypatch.setenv(SALT_ENV, SALT)
    with pytest.raises(SystemExit) as stop:
        github_sync.main()
    assert "STOP" in str(stop.value) and called == []


def test_running_without_a_salt_warns_but_still_works(maker, monkeypatch, capsys):
    monkeypatch.setattr(github_sync, "iter_repo_evidence", lambda *a, **k: iter([]))
    github_sync.main()
    out = capsys.readouterr().out
    assert "WARNING" in out and "Done: 0 tasks" in out


def test_running_with_a_salt_does_not_warn(maker, monkeypatch, capsys):
    monkeypatch.setenv(SALT_ENV, SALT)
    monkeypatch.setattr(github_sync, "iter_repo_evidence", lambda *a, **k: iter([]))
    github_sync.main()
    assert "WARNING" not in capsys.readouterr().out