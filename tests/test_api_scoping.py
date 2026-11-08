import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import main, teams
from privacy.pseudonyms import person_id_for_username
from scoring import store

ALICE, BOB = person_id_for_username("alice"), person_id_for_username("bob")
KEYS = (f"k_admin:admin:root,k_lead1:lead:lead_1,k_lead2:lead:lead_2,k_lead3:lead:lead_3,"
        f"k_alice:employee:{ALICE}")
RESULT = {"score": 0.8, "confidence": 0.7, "low_evidence": False, "profile_version": "developer-v0.4",
          "explanation": "Task score 0.80 (evidence confidence 0.70)."}


def H(key):
    return {"X-API-Key": key}


def evidence(c, row_id, task, person, payload):
    c.exec_driver_sql("INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (row_id, person, task, "code", "github", "2026-10-01 00:00:00.000000",
                       json.dumps(payload), None, None, "x"))


@pytest.fixture
def setup(monkeypatch, tmp_path):
    yaml_file = tmp_path / "teams.yaml"
    yaml_file.write_text("teams:\n  backend:\n    leads: [lead_1]\n    members: [alice]\n"
                         "  frontend:\n    leads: [lead_2]\n    members: [bob]\n", encoding="utf-8")
    monkeypatch.setenv(teams.TEAMS_FILE_ENV, str(yaml_file))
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
        c.exec_driver_sql("CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, "
                          "description TEXT, deadline DATETIME)")
        for task, person, number in (("t1", ALICE, 1), ("t2", BOB, 2), ("t3", ALICE, 3)):
            c.exec_driver_sql("INSERT INTO tasks VALUES (?,?,NULL,NULL)", (task, f"title {task}"))
            evidence(c, f"github:pull:o/r#{number}", task, person, {"kind": "pull_request", "changed_lines": 100})
        c.exec_driver_sql("INSERT INTO tasks VALUES ('orphan','no owner',NULL,NULL)")      # no evidence at all
    maker = sessionmaker(bind=engine)
    with maker() as s:
        store.save_task_score(s, "t1", ALICE, RESULT)
        store.save_task_score(s, "t2", BOB, RESULT)                  # t3 is unscored (still open)
        s.commit()

    def override_session():
        with maker() as s:
            yield s

    main.app.dependency_overrides[main.get_session] = override_session
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def ids(response, key="tasks", field="task_id"):
    return {row[field] for row in response.json()[key]}


def test_score_lists_are_scoped_to_the_leads_team(setup):
    c = setup
    assert ids(c.get("/scores", headers=H("k_lead1"))) == {"t1"}
    assert ids(c.get("/scores", headers=H("k_lead2"))) == {"t2"}
    assert ids(c.get("/scores", headers=H("k_lead3"))) == set()           # listed nowhere: sees nobody
    assert ids(c.get("/scores", headers=H("k_admin"))) == {"t1", "t2"}


def test_the_people_summary_is_scoped(setup):
    c = setup
    assert ids(c.get("/summary/people", headers=H("k_lead1")), "people", "person_id") == {ALICE}
    assert ids(c.get("/summary/people", headers=H("k_lead2")), "people", "person_id") == {BOB}
    assert ids(c.get("/summary/people", headers=H("k_admin")), "people", "person_id") == {ALICE, BOB}


def test_the_task_list_is_scoped_by_task_owner_and_hides_ownerless_tasks_from_leads(setup):
    c = setup
    assert ids(c.get("/tasks", headers=H("k_lead1"))) == {"t1", "t3"}
    assert ids(c.get("/tasks", headers=H("k_lead2"))) == {"t2"}
    assert ids(c.get("/tasks", headers=H("k_lead3"))) == set()
    assert ids(c.get("/tasks", headers=H("k_admin"))) == {"t1", "t2", "t3", "orphan"}


def test_single_scores_and_evidence_of_another_team_are_refused(setup):
    c = setup
    assert c.get("/score", params={"task_id": "t1"}, headers=H("k_lead1")).status_code == 200
    assert c.get("/score", params={"task_id": "t2"}, headers=H("k_lead1")).status_code == 403
    assert c.get("/evidence", params={"task_id": "t1"}, headers=H("k_lead1")).status_code == 200
    assert c.get("/evidence", params={"task_id": "t2"}, headers=H("k_lead1")).status_code == 403
    assert c.get("/score", params={"task_id": "t2"}, headers=H("k_admin")).status_code == 200


def test_evidence_of_an_unscored_task_follows_its_owner(setup):
    c = setup
    assert c.get("/evidence", params={"task_id": "t3"}, headers=H("k_lead1")).status_code == 200
    assert c.get("/evidence", params={"task_id": "t3"}, headers=H("k_lead2")).status_code == 403


def test_overrides_only_inside_your_team(setup):
    c = setup
    body = lambda task: {"task_id": task, "score": 0.5, "reason": "checked by hand"}
    assert c.post("/override", headers=H("k_lead1"), json=body("t2")).status_code == 403
    assert c.post("/override", headers=H("k_lead1"), json=body("t1")).status_code == 200
    assert c.post("/override", headers=H("k_admin"), json=body("t2")).status_code == 200


def test_deadlines_only_inside_your_team_and_ownerless_tasks_are_refused_to_leads(setup):
    c = setup
    body = lambda task: {"task_id": task, "due_at": "2026-11-05T00:00:00Z", "reason": "sprint plan"}
    assert c.post("/deadline", headers=H("k_lead1"), json=body("t3")).status_code == 200      # open task, owner known
    assert c.post("/deadline", headers=H("k_lead1"), json=body("t2")).status_code == 403
    assert c.post("/deadline", headers=H("k_lead1"), json=body("orphan")).status_code == 403
    assert c.post("/deadline", headers=H("k_admin"), json=body("orphan")).status_code == 200
    assert c.get("/deadline", params={"task_id": "t3"}, headers=H("k_lead1")).status_code == 200
    assert c.get("/deadline", params={"task_id": "t2"}, headers=H("k_lead1")).status_code == 403


def test_other_teams_people_pages_are_refused(setup):
    c = setup
    for path in (f"/people/{BOB}/scores", f"/people/{BOB}/export", f"/people/{BOB}/summary"):
        assert c.get(path, headers=H("k_lead1")).status_code == 403
    assert c.get(f"/people/{ALICE}/scores", headers=H("k_lead1")).status_code == 200
    assert c.get(f"/people/{BOB}/scores", headers=H("k_admin")).status_code == 200


def test_employees_are_unaffected_and_still_see_only_themselves(setup):
    c = setup
    assert ids(c.get("/scores", headers=H("k_alice"))) == {"t1"}
    assert c.get(f"/people/{BOB}/scores", headers=H("k_alice")).status_code == 403


def test_without_a_teams_file_every_lead_sees_everyone_as_before(setup, monkeypatch):
    monkeypatch.setenv(teams.TEAMS_FILE_ENV, "")
    assert ids(setup.get("/scores", headers=H("k_lead3"))) == {"t1", "t2"}
    assert setup.post("/override", headers=H("k_lead3"),
                      json={"task_id": "t2", "score": 0.5, "reason": "checked by hand"}).status_code == 200