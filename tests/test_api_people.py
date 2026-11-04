import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import main
from scoring import store

KEYS = "k_admin:admin:root,k_lead:lead:lead_1,k_alice:employee:gh_alice,k_bob:employee:gh_bob"
RESULT = {"confidence": 0.7, "low_evidence": False, "profile_version": "developer-v0.4",
          "explanation": "Task score 0.80 (evidence confidence 0.70)."}


def H(key):
    return {"X-API-Key": key}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AIEVE_API_KEYS", KEYS)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
                          "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
                          "created_at DATETIME)")
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
        c.exec_driver_sql("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                          "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload JSON, "
                          "verification FLOAT, confidence FLOAT, explanation TEXT)")
        for i in range(3):
            c.exec_driver_sql(
                "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"pr{i}", "gh_alice", f"t{i}", "code", "github", "2026-10-01 00:00:00.000000",
                 json.dumps({"kind": "pull_request", "changed_lines": 200}), None, None, "x"))
            c.exec_driver_sql(
                "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
                (f"rv{i}", "gh_bob", f"t{i}", "collaboration", "github", "2026-10-02 00:00:00.000000",
                 json.dumps({"kind": "review", "state": "APPROVED", "body_words": 30}), None, None, "x"))
    maker = sessionmaker(bind=engine)
    with maker() as s:
        for i in range(3):
            store.save_task_score(s, f"t{i}", "gh_alice", {**RESULT, "score": 0.8})
        s.commit()

    def override_session():
        with maker() as s:
            yield s

    main.app.dependency_overrides[main.get_session] = override_session
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_leads_see_everyone_without_the_breakdowns(client):
    r = client.get("/summary/people", headers=H("k_lead"))
    assert r.status_code == 200 and r.json()["version"] == "people-v0.1"
    people = {p["person_id"]: p for p in r.json()["people"]}
    assert set(people) == {"gh_alice", "gh_bob"}
    assert people["gh_alice"]["work_quality"] == pytest.approx(0.8)
    assert people["gh_bob"]["team_contribution"] is not None
    assert all("breakdown" not in p and "review_breakdown" not in p for p in people.values())


def test_employees_cannot_list_everyone_and_anonymous_is_refused(client):
    assert client.get("/summary/people", headers=H("k_alice")).status_code == 403
    assert client.get("/summary/people").status_code == 401


def test_a_person_sees_their_own_summary_with_the_breakdown(client):
    mine = client.get("/people/gh_alice/summary", headers=H("k_alice")).json()
    assert len(mine["breakdown"]) == 3 and abs(sum(b["weight_share"] for b in mine["breakdown"]) - 1) < 0.01
    bob = client.get("/people/gh_bob/summary", headers=H("k_bob")).json()
    assert len(bob["review_breakdown"]) == 3 and bob["work_quality"] is None


def test_nobody_sees_someone_elses_summary_but_leads_do(client):
    assert client.get("/people/gh_alice/summary", headers=H("k_bob")).status_code == 403
    assert client.get("/people/gh_alice/summary", headers=H("k_lead")).status_code == 200
    assert client.get("/people/gh_nobody/summary", headers=H("k_lead")).status_code == 404