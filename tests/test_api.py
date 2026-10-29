import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import main
from scoring import store

KEYS = "k_admin:admin:root,k_lead:lead:lead_1,k_alice:employee:gh_alice,k_bob:employee:gh_bob"


def result(score):
    return {"score": score, "confidence": 0.7, "low_evidence": False,
            "profile_version": "developer-v0.1", "explanation": "Task score."}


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
        c.exec_driver_sql("CREATE TABLE people (person_id VARCHAR PRIMARY KEY)")
        c.exec_driver_sql(
            "CREATE TABLE person_identity_map (person_id VARCHAR, real_identity VARCHAR)")
        c.exec_driver_sql("INSERT INTO people VALUES ('gh_alice'), ('gh_bob')")
        c.exec_driver_sql("INSERT INTO person_identity_map VALUES ('gh_alice', 'Alice A')")
        c.exec_driver_sql(
            "INSERT INTO evidence VALUES ('e1','gh_alice','t1','code','github',"
            "'2026-10-01 00:00:00.000000','{\"kind\": \"pull_request\"}',NULL,NULL,'x')")
    maker = sessionmaker(bind=engine)
    with maker() as s:
        store.save_task_score(s, "t1", "gh_alice", result(0.8))
        store.save_task_score(s, "t2", "gh_bob", result(0.6))
        s.commit()

    def override_session():
        with maker() as s:
            yield s

    main.app.dependency_overrides[main.get_session] = override_session
    yield maker
    main.app.dependency_overrides.clear()


@pytest.fixture
def client(factory):
    return TestClient(main.app)


def test_missing_or_wrong_key_is_401(client):
    assert client.get("/score", params={"task_id": "t1"}).status_code == 401
    assert client.get("/score", params={"task_id": "t1"}, headers=H("nope")).status_code == 401


def test_employee_sees_own_score_but_not_others(client):
    ok = client.get("/score", params={"task_id": "t1"}, headers=H("k_alice"))
    assert ok.status_code == 200 and ok.json()["score"] == 0.8 and ok.json()["overridden"] is False
    assert client.get("/score", params={"task_id": "t2"}, headers=H("k_alice")).status_code == 403


def test_lead_sees_anyone_and_unknown_task_is_404(client):
    assert client.get("/score", params={"task_id": "t2"}, headers=H("k_lead")).status_code == 200
    assert client.get("/score", params={"task_id": "zzz"}, headers=H("k_lead")).status_code == 404


def test_task_ids_with_hash_and_slash_work_as_query_params(client, factory):
    with factory() as s:
        store.save_task_score(s, "github:pallets/click#3877", "gh_bob", result(0.7))
        s.commit()
    r = client.get("/score", params={"task_id": "github:pallets/click#3877"}, headers=H("k_lead"))
    assert r.status_code == 200 and r.json()["score"] == 0.7


def test_evidence_is_traceable_and_owner_checked(client):
    r = client.get("/evidence", params={"task_id": "t1"}, headers=H("k_alice"))
    assert r.status_code == 200 and r.json()[0]["payload"]["kind"] == "pull_request"
    assert client.get("/evidence", params={"task_id": "t1"}, headers=H("k_bob")).status_code == 403


def test_person_scores_listing_and_access(client):
    r = client.get("/people/gh_alice/scores", headers=H("k_alice"))
    assert r.status_code == 200 and r.json()["task_count"] == 1
    assert client.get("/people/gh_alice/scores", headers=H("k_bob")).status_code == 403


def test_employee_cannot_override(client):
    r = client.post("/override", headers=H("k_alice"),
                    json={"task_id": "t1", "score": 1.0, "reason": "I deserve more"})
    assert r.status_code == 403


def test_override_validation(client):
    body = {"task_id": "t1", "score": 0.5, "reason": "ok"}          # reason too short
    assert client.post("/override", headers=H("k_lead"), json=body).status_code == 422
    body = {"task_id": "t1", "score": 1.5, "reason": "valid reason"}
    assert client.post("/override", headers=H("k_lead"), json=body).status_code == 422
    body = {"task_id": "missing", "score": 0.5, "reason": "valid reason"}
    assert client.post("/override", headers=H("k_lead"), json=body).status_code == 404


def test_lead_override_changes_score_and_audits_the_key_owner(client, factory):
    r = client.post("/override", headers=H("k_lead"),
                    json={"task_id": "t1", "score": 0.4, "reason": "Blocked by vendor"})
    assert r.status_code == 200 and r.json()["score"] == 0.4 and r.json()["overridden"] is True
    # the employee now sees the overridden score
    seen = client.get("/score", params={"task_id": "t1"}, headers=H("k_alice")).json()
    assert seen["score"] == 0.4
    with factory() as s:
        _, audit = store._tables(s)
        rows = s.execute(select(audit)).mappings().all()
    assert len(rows) == 1 and rows[0]["actor"] == "lead_1"       # from the key, not the request
    assert rows[0]["details"]["new_score"] == 0.4


def test_export_own_data_only_and_it_is_audited(client, factory):
    r = client.get("/people/gh_alice/export", headers=H("k_alice"))
    assert r.status_code == 200
    assert len(r.json()["scores"]) == 1 and len(r.json()["evidence"]) == 1
    assert client.get("/people/gh_alice/export", headers=H("k_bob")).status_code == 403
    with factory() as s:
        _, audit = store._tables(s)
        assert s.execute(select(audit)).mappings().all()[0]["action"] == "export_person"


def test_delete_is_admin_only_and_removes_everything(client, factory):
    assert client.delete("/people/gh_alice", headers=H("k_lead")).status_code == 403
    assert client.delete("/people/gh_alice", headers=H("k_alice")).status_code == 403
    r = client.delete("/people/gh_alice", headers=H("k_admin"))
    assert r.status_code == 200
    assert r.json()["deleted"] == {"evidence": 1, "scores": 1, "person_identity_map": 1, "people": 1}
    assert client.get("/score", params={"task_id": "t1"}, headers=H("k_lead")).status_code == 404
    assert client.delete("/people/gh_alice", headers=H("k_admin")).status_code == 404
    with factory() as s:
        _, audit = store._tables(s)
        assert [r["action"] for r in s.execute(select(audit)).mappings()] == ["delete_person"]


def test_me_reports_role_and_identity(client):
    assert client.get("/me", headers=H("k_lead")).json() == {"role": "lead", "identity": "lead_1"}
    assert client.get("/me", headers=H("k_alice")).json()["identity"] == "gh_alice"
    assert client.get("/me").status_code == 401


def test_scores_list_is_scoped_by_role(client):
    mine = client.get("/scores", headers=H("k_alice")).json()
    assert mine["count"] == 1 and mine["tasks"][0]["task_id"] == "t1"
    everyone = client.get("/scores", headers=H("k_lead")).json()
    assert everyone["count"] == 2


def test_scores_list_shows_override_and_low_evidence_flags(client, factory):
    with factory() as s:
        store.save_task_score(s, "t3", "gh_bob", {**result(0.5), "low_evidence": True})
        s.commit()
    client.post("/override", headers=H("k_lead"),
                json={"task_id": "t1", "score": 0.4, "reason": "Blocked by vendor"})
    rows = {t["task_id"]: t for t in client.get("/scores", headers=H("k_lead")).json()["tasks"]}
    assert rows["t1"]["overridden"] is True and rows["t1"]["score"] == 0.4
    assert rows["t3"]["low_evidence"] is True and rows["t2"]["low_evidence"] is False


def test_task_that_becomes_a_gap_loses_its_stale_score_but_keeps_override(client, factory):
    client.post("/override", headers=H("k_lead"),
                json={"task_id": "t1", "score": 0.4, "reason": "Blocked by vendor"})
    with factory() as s:
        store.save_task_score(s, "t1", "gh_alice", {**result(None)})   # now a gap
        store.save_task_score(s, "t2", "gh_bob", {**result(None)})
        s.commit()
    assert client.get("/score", params={"task_id": "t2"}, headers=H("k_lead")).status_code == 404
    kept = client.get("/score", params={"task_id": "t1"}, headers=H("k_lead")).json()
    assert kept["score"] == 0.4 and kept["overridden"] is True