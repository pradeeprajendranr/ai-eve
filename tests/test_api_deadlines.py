import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import main
from scoring import store

KEYS = "k_admin:admin:root,k_lead:lead:lead_1,k_alice:employee:gh_alice,k_bob:employee:gh_bob"


def H(key):
    return {"X-API-Key": key}


@pytest.fixture
def factory(monkeypatch):
    monkeypatch.setenv("AIEVE_API_KEYS", KEYS)
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    with engine.begin() as c:
        c.exec_driver_sql(
            "CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
            "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
            "created_at DATETIME)")
        c.exec_driver_sql(
            "CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
            "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
        c.exec_driver_sql(
            "CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
            "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload JSON, "
            "verification FLOAT, confidence FLOAT, explanation TEXT)")
        c.exec_driver_sql(
            "CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, "
            "description TEXT, deadline DATETIME)")
        c.exec_driver_sql("INSERT INTO tasks VALUES ('t1','Login page',NULL,NULL),"
                          "('t2','Report',NULL,NULL)")
        c.exec_driver_sql(
            "INSERT INTO evidence VALUES ('e1','gh_alice','t1','code','github',"
            "'2026-10-01 00:00:00.000000','{\"kind\": \"issue\"}',NULL,NULL,'x')")
    maker = sessionmaker(bind=engine)

    def override_session():
        with maker() as s:
            yield s

    main.app.dependency_overrides[main.get_session] = override_session
    yield maker
    main.app.dependency_overrides.clear()


@pytest.fixture
def client(factory):
    return TestClient(main.app)


def _audit_rows(factory):
    with factory() as s:
        _, audit = store._tables(s)
        return s.execute(select(audit)).mappings().all()


def test_lead_sets_deadline_and_it_is_audited(client, factory):
    r = client.post("/deadline", headers=H("k_lead"), json={
        "task_id": "t1", "due_at": "2026-11-05T23:59:59+05:30", "reason": "Sprint plan"})
    assert r.status_code == 200 and r.json()["due_at"] == "2026-11-05T18:29:59+00:00"
    got = client.get("/deadline", params={"task_id": "t1"}, headers=H("k_lead"))
    assert got.json()["due_at"] == "2026-11-05T18:29:59+00:00"
    rows = _audit_rows(factory)
    assert len(rows) == 1 and rows[0]["actor"] == "lead_1" and rows[0]["action"] == "set_deadline"
    assert rows[0]["details"]["old"] is None and rows[0]["details"]["reason"] == "Sprint plan"


def test_moving_a_deadline_records_the_old_value(client, factory):
    for due, why in (("2026-11-05T00:00:00Z", "first"), ("2026-11-12T00:00:00Z", "client delay")):
        assert client.post("/deadline", headers=H("k_lead"),
                           json={"task_id": "t1", "due_at": due, "reason": why}).status_code == 200
    second = _audit_rows(factory)[1]["details"]
    assert second["old"] == "2026-11-05T00:00:00+00:00" and second["new"] == "2026-11-12T00:00:00+00:00"


def test_naive_time_is_treated_as_utc(client):
    r = client.post("/deadline", headers=H("k_admin"), json={
        "task_id": "t1", "due_at": "2026-11-05T10:00:00", "reason": "naive time"})
    assert r.json()["due_at"] == "2026-11-05T10:00:00+00:00"


def test_employee_cannot_set_deadlines_or_list_tasks(client):
    body = {"task_id": "t1", "due_at": "2026-11-05T00:00:00Z", "reason": "me"}
    assert client.post("/deadline", headers=H("k_alice"), json=body).status_code == 403
    assert client.get("/tasks", headers=H("k_alice")).status_code == 403
    assert client.post("/deadline", json=body).status_code == 401


def test_validation_and_unknown_task(client):
    short = {"task_id": "t1", "due_at": "2026-11-05T00:00:00Z", "reason": "x"}
    assert client.post("/deadline", headers=H("k_lead"), json=short).status_code == 422
    bad_date = {"task_id": "t1", "due_at": "not-a-date", "reason": "valid reason"}
    assert client.post("/deadline", headers=H("k_lead"), json=bad_date).status_code == 422
    unknown = {"task_id": "nope", "due_at": "2026-11-05T00:00:00Z", "reason": "valid reason"}
    assert client.post("/deadline", headers=H("k_lead"), json=unknown).status_code == 404
    assert client.get("/deadline", params={"task_id": "nope"}, headers=H("k_lead")).status_code == 404


def test_employee_reads_deadline_only_for_tasks_they_worked_on(client):
    client.post("/deadline", headers=H("k_lead"), json={
        "task_id": "t1", "due_at": "2026-11-05T00:00:00Z", "reason": "plan"})
    mine = client.get("/deadline", params={"task_id": "t1"}, headers=H("k_alice"))
    assert mine.status_code == 200 and mine.json()["due_at"].startswith("2026-11-05")
    assert client.get("/deadline", params={"task_id": "t1"}, headers=H("k_bob")).status_code == 403


def test_task_list_shows_titles_and_deadlines(client):
    client.post("/deadline", headers=H("k_lead"), json={
        "task_id": "t2", "due_at": "2026-11-09T00:00:00Z", "reason": "plan"})
    rows = {t["task_id"]: t for t in client.get("/tasks", headers=H("k_lead")).json()["tasks"]}
    assert rows["t1"]["title"] == "Login page" and rows["t1"]["due_at"] is None
    assert rows["t2"]["due_at"].startswith("2026-11-09")