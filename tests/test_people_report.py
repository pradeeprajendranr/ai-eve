import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from scoring import store
from scoring.people_report import build_report

RESULT = {"confidence": 0.7, "low_evidence": False, "profile_version": "developer-v0.4",
          "explanation": "Task score 0.80 (evidence confidence 0.70)."}


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
                          "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
                          "created_at DATETIME)")
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
        c.exec_driver_sql("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                          "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload JSON, "
                          "verification FLOAT, confidence FLOAT, explanation TEXT)")
    with sessionmaker(bind=engine)() as s:
        yield s


def add_evidence(session, eid, task, person, payload):
    session.connection().exec_driver_sql(
        "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
        (eid, person, task, "code", "github", "2026-10-01 00:00:00.000000",
         json.dumps(payload), None, None, "x"))


def add_task(session, task, owner, score, lines=100, reviews=(), low=False, bot=False):
    store.save_task_score(session, task, owner, {**RESULT, "score": score, "low_evidence": low})
    add_evidence(session, f"{task}-pr", task, owner,
                 {"kind": "pull_request", "changed_lines": lines, "author_is_bot": bot})
    for i, (reviewer, state, words, is_bot) in enumerate(reviews):
        add_evidence(session, f"{task}-r{i}", task, reviewer,
                     {"kind": "review", "state": state, "body_words": words, "reviewer_is_bot": is_bot})


def person(report, pid):
    return next(p for p in report if p["person_id"] == pid)


def test_report_combines_scores_difficulty_and_reviews(session):
    for i in range(3):
        add_task(session, f"a{i}", "gh_alice", 0.8, reviews=[("gh_bob", "APPROVED", 30, False)])
    session.commit()
    report = build_report(session, {})
    alice, bob = person(report, "gh_alice"), person(report, "gh_bob")
    assert alice["work_quality"] == pytest.approx(0.8) and alice["tasks_counted"] == 3
    assert bob["prs_reviewed"] == 3 and bob["team_contribution"] is not None and bob["work_quality"] is None


def test_low_evidence_tasks_are_excluded_but_manager_overrides_are_counted(session):
    for i in range(3):
        add_task(session, f"a{i}", "gh_alice", 0.8)
    add_task(session, "thin", "gh_alice", 0.1, low=True)
    add_task(session, "confirmed", "gh_alice", 0.2, low=True)
    session.commit()
    assert person(build_report(session, {}), "gh_alice")["tasks_counted"] == 3
    store.override_score(session, "confirmed", 0.9, "checked by hand", "lead_1")
    alice = person(build_report(session, {}), "gh_alice")
    assert alice["tasks_counted"] == 4 and alice["tasks_total"] == 5


def test_bot_authored_prs_bot_reviewers_and_self_reviews_do_not_count(session):
    add_task(session, "t1", "gh_alice", 0.8, reviews=[("gh_alice", "APPROVED", 40, False),
                                                      ("gh_codecov", "COMMENTED", 40, True)])
    add_task(session, "t2", "gh_dependabot", 0.8, bot=True, reviews=[("gh_bob", "APPROVED", 40, False)])
    session.commit()
    report = build_report(session, {})
    ids = {p["person_id"] for p in report}
    assert "gh_codecov" not in ids and "gh_bob" not in ids      # bot reviewer; review of a bot's PR
    assert person(report, "gh_alice")["prs_reviewed"] == 0      # a self-review earns nothing


def test_reviews_on_unscored_open_prs_still_count(session):
    add_evidence(session, "open-pr", "open1", "gh_alice", {"kind": "pull_request", "changed_lines": 200})
    add_evidence(session, "open-r", "open1", "gh_bob", {"kind": "review", "state": "CHANGES_REQUESTED", "body_words": 50})
    session.commit()
    bob = person(build_report(session, {}), "gh_bob")
    assert bob["prs_reviewed"] == 1 and bob["review_points"] > 1.0


def test_the_default_comes_from_the_developer_profile(session):
    for i in range(3):
        add_task(session, f"a{i}", "gh_alice", 0.8)
    session.commit()
    assert person(build_report(session), "gh_alice")["work_quality"] is not None


def test_old_evidence_without_review_fields_is_tolerated(session):
    add_task(session, "t1", "gh_alice", 0.8)
    add_evidence(session, "t1-old", "t1", "gh_bob", {"kind": "review", "state": "APPROVED"})
    session.commit()
    assert person(build_report(session, {}), "gh_bob")["review_points"] > 0