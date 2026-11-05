import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from privacy.pseudonyms import SALT_ENV
from privacy.scheme import SchemeMismatch, check_scheme, rebuild
from scoring import store

SALT = "a-long-random-secret-value-123"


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


def audit_actions(session):
    _, audit = store._tables(session)
    return [r["action"] for r in session.execute(select(audit).order_by(audit.c.id)).mappings()]


def add_evidence(session):
    session.connection().exec_driver_sql(
        "INSERT INTO evidence VALUES ('e1','gh_old','t1','code','github','2026-10-01 00:00:00',"
        "'{}',NULL,NULL,'x')")
    session.commit()


def test_first_run_records_the_scheme_and_later_runs_pass(session):
    assert check_scheme(session) == "initialized"
    assert check_scheme(session) == "ok"
    assert audit_actions(session) == ["pseudonym_scheme"]


def test_adding_a_salt_to_a_database_built_without_one_is_stopped(session, monkeypatch):
    check_scheme(session)
    monkeypatch.setenv(SALT_ENV, SALT)
    with pytest.raises(SchemeMismatch, match="does not match"):
        check_scheme(session)


def test_changing_or_removing_the_salt_is_stopped_and_the_message_never_shows_the_salt(session, monkeypatch):
    monkeypatch.setenv(SALT_ENV, SALT)
    check_scheme(session)
    monkeypatch.setenv(SALT_ENV, SALT + "-other")
    with pytest.raises(SchemeMismatch) as err:
        check_scheme(session)
    assert SALT not in str(err.value) and "rebuild_pseudonyms" in str(err.value)
    monkeypatch.setenv(SALT_ENV, "")
    with pytest.raises(SchemeMismatch):
        check_scheme(session)


def test_old_unsalted_data_with_no_record_is_caught_when_a_salt_appears(session, monkeypatch):
    add_evidence(session)                                   # collected before any scheme was recorded
    monkeypatch.setenv(SALT_ENV, SALT)
    with pytest.raises(SchemeMismatch, match="WITHOUT a secret salt"):
        check_scheme(session)
    monkeypatch.setenv(SALT_ENV, "")
    assert check_scheme(session) == "initialized"           # staying unsalted is consistent


def test_rebuild_needs_a_salt(session):
    with pytest.raises(ValueError, match="Set AIEVE_PSEUDONYM_SALT"):
        rebuild(session)


def test_rebuild_removes_derived_data_but_keeps_tasks_deadlines_overrides_and_audit(session, monkeypatch):
    run = lambda sql: session.connection().exec_driver_sql(sql)     # fresh connection each time
    add_evidence(session)
    run("INSERT INTO people VALUES ('gh_old')")
    run("INSERT INTO person_identity_map VALUES ('gh_old', 'Alice A')")
    run("INSERT INTO tasks VALUES ('t1','Login',NULL,'2026-11-05 00:00:00')")
    run("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
        "VALUES ('t1','gh_old',0.8,'x','developer-v0.4','2026-10-02 00:00:00'),"
        "('t1','gh_old',0.5,'override','manager-override','2026-10-03 00:00:00')")
    session.commit()
    monkeypatch.setenv(SALT_ENV, SALT)

    counts = rebuild(session, actor="admin_1")

    assert counts == {"evidence": 1, "scores": 1, "people": 1, "person_identity_map": 1}
    q = lambda sql: session.connection().exec_driver_sql(sql).fetchall()   # fresh connection: rebuild committed
    assert q("SELECT * FROM evidence") == [] and q("SELECT * FROM people") == []
    assert q("SELECT * FROM person_identity_map") == []
    assert [r[0] for r in q("SELECT profile_version FROM scores")] == ["manager-override"]
    assert q("SELECT deadline FROM tasks")[0][0] is not None
    assert audit_actions(session) == ["rebuild_pseudonyms", "pseudonym_scheme"]
    assert check_scheme(session) == "ok"                    # new syncs now pass under the new salt


def test_the_audit_record_stores_a_fingerprint_not_the_salt(session, monkeypatch):
    monkeypatch.setenv(SALT_ENV, SALT)
    check_scheme(session)
    _, audit = store._tables(session)
    details = session.execute(select(audit.c.details)).scalar()
    details = json.loads(details) if isinstance(details, str) else details
    assert details["salted"] is True and SALT not in json.dumps(details) and len(details["fingerprint"]) == 12