import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from scoring import store

RESULT = {"score": 0.80, "confidence": 0.7, "low_evidence": False,
          "profile_version": "developer-v0.1", "explanation": "Task score 0.80."}


@pytest.fixture(params=["JSON", "TEXT"])
def session(request):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:                      # exec_driver_sql lives on the connection
        conn.exec_driver_sql(
            "CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
            "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
            "created_at DATETIME)")
        conn.exec_driver_sql(
            "CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
            f"action VARCHAR, target VARCHAR, timestamp DATETIME, details {request.param})")
    with sessionmaker(bind=engine)() as s:
        yield s

def _rows(session, name):
    scores, audit = store._tables(session)
    table = scores if name == "scores" else audit
    return session.execute(select(table)).mappings().all()


def _commit_save(session, result=RESULT, task="t1"):
    saved = store.save_task_score(session, task, "gh_x", result)
    session.commit()
    return saved


def test_save_then_resave_replaces_not_duplicates(session):
    assert _commit_save(session)
    _commit_save(session, {**RESULT, "score": 0.9})
    rows = _rows(session, "scores")
    assert len(rows) == 1 and rows[0]["score"] == 0.9


def test_no_score_is_not_saved(session):
    assert _commit_save(session, {**RESULT, "score": None}) is False
    assert _rows(session, "scores") == []


def test_low_evidence_is_flagged_in_explanation(session):
    _commit_save(session, {**RESULT, "low_evidence": True})
    assert _rows(session, "scores")[0]["explanation"].startswith("[LOW EVIDENCE]")


def test_override_requires_reason_actor_valid_score_and_computed_row(session):
    _commit_save(session)
    with pytest.raises(ValueError):
        store.override_score(session, "t1", 0.5, "  ", "mgr")
    with pytest.raises(ValueError):
        store.override_score(session, "t1", 0.5, "why", "")
    with pytest.raises(ValueError):
        store.override_score(session, "t1", 1.5, "why", "mgr")
    with pytest.raises(ValueError):
        store.override_score(session, "missing", 0.5, "why", "mgr")


def test_override_keeps_computed_row_and_writes_audit(session):
    _commit_save(session)
    store.override_score(session, "t1", 0.4, "Hard task, blocked by vendor", "mgr_1")

    assert len(_rows(session, "scores")) == 2           # computed + override
    assert store.get_effective_score(session, "t1")["score"] == 0.4

    audit = _rows(session, "audit_log")
    assert len(audit) == 1 and audit[0]["actor"] == "mgr_1"
    d = audit[0]["details"]
    d = d if isinstance(d, dict) else json.loads(d)
    assert d["old_score"] == 0.8 and d["new_score"] == 0.4
    assert d["reason"] == "Hard task, blocked by vendor"


def test_recomputing_does_not_erase_an_override(session):
    _commit_save(session)
    store.override_score(session, "t1", 0.4, "reason", "mgr_1")
    _commit_save(session, {**RESULT, "score": 0.95})    # engine re-runs later
    assert store.get_effective_score(session, "t1")["score"] == 0.4


def test_second_override_logs_the_previous_override_as_old_score(session):
    _commit_save(session)
    store.override_score(session, "t1", 0.4, "first", "mgr_1")
    store.override_score(session, "t1", 0.6, "second", "mgr_1")
    d = _rows(session, "audit_log")[1]["details"]
    d = d if isinstance(d, dict) else json.loads(d)
    assert d["old_score"] == 0.4 and d["new_score"] == 0.6