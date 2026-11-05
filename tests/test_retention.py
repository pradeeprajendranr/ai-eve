import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from privacy.retention import purge
from scoring import store

NOW = datetime(2026, 11, 1)
CUTOFF = NOW - timedelta(days=365)
OLD, NEW = "2025-06-01 00:00:00", "2026-10-01 00:00:00"


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
        c.exec_driver_sql("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                          "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload JSON, "
                          "verification FLOAT, confidence FLOAT, explanation TEXT)")
        c.exec_driver_sql("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
                          "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
                          "created_at DATETIME)")
        c.exec_driver_sql("CREATE TABLE people (person_id VARCHAR PRIMARY KEY)")
        c.exec_driver_sql("CREATE TABLE person_identity_map (person_id VARCHAR, real_identity VARCHAR)")
        c.exec_driver_sql("CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, "
                          "description TEXT, deadline DATETIME)")
    with sessionmaker(bind=engine)() as s:
        yield s


def seed(session):
    c = session.connection()
    ev = lambda i, task, person, ts: c.exec_driver_sql(
        "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
        (i, person, task, "code", "github", ts, json.dumps({}), None, None, "x"))
    for person in ("gh_old", "gh_both", "gh_new"):
        c.exec_driver_sql("INSERT INTO people VALUES (?)", (person,))
    for task in ("old_task", "mixed_task", "new_task", "undated_task"):
        c.exec_driver_sql("INSERT INTO tasks VALUES (?,?,NULL,NULL)", (task, task))
    ev("e1", "old_task", "gh_old", OLD)                  # fully expired task, only gh_old
    ev("e2", "mixed_task", "gh_both", OLD)               # expired row ...
    ev("e3", "mixed_task", "gh_both", NEW)               # ... but the task still has fresh evidence
    ev("e4", "new_task", "gh_new", NEW)
    ev("e5", "undated_task", "gh_new", None)             # no timestamp: never expires
    c.exec_driver_sql("INSERT INTO person_identity_map VALUES ('gh_old','Old Person')")
    for task, person in (("old_task", "gh_old"), ("mixed_task", "gh_both"), ("new_task", "gh_new")):
        c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
                          "VALUES (?,?,0.8,'x','developer-v0.4','2026-10-02 00:00:00')", (task, person))
    c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
                      "VALUES ('old_task','gh_old',0.5,'override','manager-override','2026-10-03 00:00:00')")
    session.commit()


def rows(session, sql):
    return [r[0] for r in session.connection().exec_driver_sql(sql).fetchall()]


def test_a_dry_run_reports_but_changes_nothing(session):
    seed(session)
    counts = purge(session, CUTOFF, apply=False)
    assert counts["evidence"] == 2 and counts["tasks"] == 1 and counts["scores"] == 2
    assert counts["people"] == 1 and counts["applied"] is False
    assert len(rows(session, "SELECT id FROM evidence")) == 5
    assert rows(session, "SELECT action FROM audit_log") == []


def test_applying_removes_expired_evidence_and_what_depended_on_it(session):
    seed(session)
    counts = purge(session, CUTOFF, apply=True, actor="admin_1")
    assert counts["applied"] is True
    assert sorted(rows(session, "SELECT id FROM evidence")) == ["e3", "e4", "e5"]
    assert sorted(rows(session, "SELECT task_id FROM tasks")) == ["mixed_task", "new_task", "undated_task"]
    assert "old_task" not in rows(session, "SELECT task_id FROM scores")          # computed and override both gone
    assert sorted(rows(session, "SELECT person_id FROM people")) == ["gh_both", "gh_new"]
    assert rows(session, "SELECT person_id FROM person_identity_map") == []


def test_a_person_with_remaining_evidence_is_kept(session):
    seed(session)
    purge(session, CUTOFF, apply=True)
    assert "gh_both" in rows(session, "SELECT person_id FROM people")              # still has e3


def test_the_purge_is_recorded_in_the_audit_log_and_the_log_itself_is_kept(session):
    seed(session)
    session.connection().exec_driver_sql(
        "INSERT INTO audit_log (actor, action, target, timestamp, details) "
        "VALUES ('lead_1','override_score','old_task','2025-06-02 00:00:00','{}')")
    session.commit()
    purge(session, CUTOFF, apply=True, actor="admin_1")
    assert rows(session, "SELECT action FROM audit_log ORDER BY id") == ["override_score", "retention_purge"]


def test_running_it_twice_changes_nothing_the_second_time(session):
    seed(session)
    purge(session, CUTOFF, apply=True)
    second = purge(session, CUTOFF, apply=True)
    assert second["evidence"] == 0 and second["tasks"] == 0 and second["people"] == 0


def test_a_very_recent_cutoff_removes_nothing_recent(session):
    seed(session)
    counts = purge(session, datetime(2020, 1, 1), apply=True)
    assert counts["evidence"] == 0 and len(rows(session, "SELECT id FROM evidence")) == 5


def test_a_person_who_still_has_a_score_on_a_kept_task_is_not_removed(session):
    seed(session)
    session.connection().exec_driver_sql(
        "INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
        "VALUES ('new_task','gh_old',0.4,'x','developer-v0.4','2026-10-02 00:00:00')")
    session.commit()
    purge(session, CUTOFF, apply=True)
    assert "gh_old" in rows(session, "SELECT person_id FROM people")