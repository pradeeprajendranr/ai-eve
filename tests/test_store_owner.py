import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from scoring import store

RESULT = {"score": 0.8, "confidence": 0.7, "low_evidence": False,
          "profile_version": "developer-v0.4", "explanation": "Task score 0.80."}


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
                          "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
                          "created_at DATETIME)")
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
    with sessionmaker(bind=engine)() as s:
        yield s


def test_an_override_follows_the_task_when_the_owners_id_changes(session):
    store.save_task_score(session, "t1", "gh_old_id", RESULT)
    session.commit()
    store.override_score(session, "t1", 0.4, "checked by hand", "lead_1")
    assert store.get_effective_score(session, "t1")["person_id"] == "gh_old_id"
    store.save_task_score(session, "t1", "gh_new_id", {**RESULT, "score": 0.9})     # re-scored after a rebuild
    session.commit()
    effective = store.get_effective_score(session, "t1")
    assert effective["score"] == 0.4 and effective["person_id"] == "gh_new_id"      # still the manager's score


def test_other_tasks_overrides_are_untouched(session):
    for task in ("t1", "t2"):
        store.save_task_score(session, task, "gh_a", RESULT)
    session.commit()
    store.override_score(session, "t2", 0.3, "reason here", "lead_1")
    store.save_task_score(session, "t1", "gh_b", RESULT)
    session.commit()
    assert store.get_effective_score(session, "t2")["person_id"] == "gh_a"