import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from evaluation import analysis
from scoring import store
from scoring.confidence import LOW_PREFIX, is_low_evidence, read_confidence

OLD = ("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, person_id VARCHAR, "
       "score FLOAT, explanation TEXT, profile_version VARCHAR, created_at DATETIME)")
NEW = OLD.replace("created_at DATETIME)", "created_at DATETIME, confidence FLOAT, low_evidence BOOLEAN)")
AUDIT = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, action VARCHAR, "
         "target VARCHAR, timestamp DATETIME, details TEXT)")
RESULT = {"score": 0.7, "confidence": 0.639, "low_evidence": False, "explanation": "Task score 0.70",
          "profile_version": "developer-v0.4"}


def make_session(schema):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.exec_driver_sql(schema)
        conn.exec_driver_sql(AUDIT)
    return Session(engine)


def parse_text(explanation, overridden):
    """A stand-in for scoring.people.parse_confidence (1.0 if overridden, 0.5 if unreadable)."""
    if overridden:
        return 1.0
    return 0.64 if explanation and "0.64" in explanation else 0.5


# ------------------------------------------------------------------------- the helpers

def test_a_stored_low_evidence_flag_wins_over_the_text():
    assert is_low_evidence({"low_evidence": True, "explanation": "Task score 0.7"}) is True
    assert is_low_evidence({"low_evidence": False, "explanation": LOW_PREFIX + " x"}) is False
    assert is_low_evidence({"low_evidence": 1, "explanation": None}) is True       # SQLite integers


def test_without_a_stored_flag_the_text_prefix_decides_as_before():
    assert is_low_evidence({"low_evidence": None, "explanation": LOW_PREFIX + " x"}) is True
    assert is_low_evidence({"explanation": "Task score 0.7"}) is False             # old schema: no key at all
    assert is_low_evidence({"explanation": None}) is False


def test_stored_confidence_wins_else_the_text_is_parsed_and_overrides_count_fully():
    assert read_confidence({"confidence": 0.321, "explanation": "0.64"}, False, parse_text) == 0.321
    assert read_confidence({"confidence": None, "explanation": "evidence confidence 0.64"}, False, parse_text) == 0.64
    assert read_confidence({"explanation": "nothing readable"}, False, parse_text) == 0.5
    assert read_confidence({"confidence": 0.1, "explanation": "x"}, True, parse_text) == 1.0


def test_rows_from_sqlalchemy_work_as_well_as_dicts():
    session = make_session(NEW)
    store.save_task_score(session, "t", "gh_a", dict(RESULT, low_evidence=True, confidence=0.12))
    session.commit()
    row = store.get_effective_score(session, "t")
    assert is_low_evidence(row) and read_confidence(row, False, parse_text) == pytest.approx(0.12)


# --------------------------------------------------------------------------- the store

def stored(session):
    return {r[0]: r[1:] for r in session.connection().exec_driver_sql(
        "SELECT task_id, score, explanation, confidence, low_evidence FROM scores")}


def test_new_scores_store_the_real_values_and_keep_the_text_prefix():
    session = make_session(NEW)
    store.save_task_score(session, "t1", "gh_a", RESULT)
    store.save_task_score(session, "t2", "gh_a", dict(RESULT, score=0.2, confidence=0.1, low_evidence=True,
                                                      explanation="Task score 0.20"))
    session.commit()
    rows = stored(session)
    assert rows["t1"] == (0.7, "Task score 0.70", 0.639, 0)
    assert rows["t2"][1].startswith("[LOW EVIDENCE] ") and rows["t2"][2:] == (0.1, 1)


def test_an_unmigrated_database_still_works_exactly_as_before():
    session = make_session(OLD)
    assert store.save_task_score(session, "t1", "gh_a", RESULT) is True
    store.save_task_score(session, "t2", "gh_a", dict(RESULT, low_evidence=True))
    session.commit()
    rows = session.connection().exec_driver_sql("SELECT task_id, explanation FROM scores").all()
    assert dict(rows) == {"t1": "Task score 0.70", "t2": "[LOW EVIDENCE] Task score 0.70"}


def test_a_missing_confidence_in_the_result_is_stored_as_null_not_an_error():
    session = make_session(NEW)
    result = {k: v for k, v in RESULT.items() if k != "confidence"}
    store.save_task_score(session, "t1", "gh_a", result)
    session.commit()
    assert stored(session)["t1"][2:] == (None, 0)


def test_resaving_replaces_the_computed_row_and_an_override_keeps_null_columns():
    session = make_session(NEW)
    store.save_task_score(session, "t1", "gh_a", RESULT)
    session.commit()
    store.override_score(session, "t1", 0.9, "checked by hand", "lead_1")
    store.save_task_score(session, "t1", "gh_a", dict(RESULT, confidence=0.5))
    session.commit()
    rows = session.connection().exec_driver_sql(
        "SELECT profile_version, score, confidence, low_evidence FROM scores ORDER BY id").all()
    assert sorted(rows, key=lambda r: r[0]) == [("developer-v0.4", 0.7, 0.5, 0),
                                                ("manager-override", 0.9, None, None)]
    assert store.get_effective_score(session, "t1")["score"] == 0.9


# ------------------------------------------------------------- the evaluation reader

def scores_conn(schema, rows):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(schema)
        for r in rows:
            conn.exec_driver_sql(r)
    return engine.connect()


def test_the_analysis_prefers_the_stored_confidence_and_falls_back_to_the_text():
    conn = scores_conn(NEW, [
        "INSERT INTO scores (task_id, person_id, score, explanation, profile_version, confidence) "
        "VALUES ('a', 'p', 0.5, 'Task score 0.50 (evidence confidence 0.40).', 'developer-v0.4', 0.777)",
        "INSERT INTO scores (task_id, person_id, score, explanation, profile_version, confidence) "
        "VALUES ('b', 'p', 0.5, 'Task score 0.50 (evidence confidence 0.40).', 'developer-v0.4', NULL)",
        "INSERT INTO scores (task_id, person_id, score, explanation, profile_version, confidence) "
        "VALUES ('c', 'p', 0.9, 'Manager override', 'manager-override', NULL)"])
    out = analysis.ai_eve_scores(conn)
    assert out["a"] == {"score": 0.5, "confidence": 0.777}
    assert out["b"] == {"score": 0.5, "confidence": 0.4}
    assert "c" not in out                                  # overrides are still ignored


def test_the_analysis_still_reads_an_unmigrated_database():
    conn = scores_conn(OLD, [
        "INSERT INTO scores (task_id, person_id, score, explanation, profile_version) "
        "VALUES ('a', 'p', 0.5, 'Task score 0.50 (evidence confidence 0.40).', 'developer-v0.4')"])
    assert analysis.ai_eve_scores(conn) == {"a": {"score": 0.5, "confidence": 0.4}}


# -------------------------------------------------- the real person report (your repo)

EVIDENCE = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
            "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT)")


def report_for(low_flag):
    pytest.importorskip("scoring.people")                  # present in your project
    from scoring.people_report import build_report
    session = make_session(NEW)
    session.connection().exec_driver_sql(EVIDENCE)
    for i in range(4):
        store.save_task_score(session, f"t{i}", "gh_a", dict(RESULT, low_evidence=False))
    session.connection().exec_driver_sql("UPDATE scores SET low_evidence = " + low_flag)
    session.commit()
    return {p["person_id"]: p for p in build_report(session, {})}["gh_a"]


def test_the_report_counts_a_task_as_low_evidence_when_the_stored_flag_says_so():
    assert report_for("1")["tasks_counted"] < report_for("NULL")["tasks_counted"]
    assert report_for("NULL")["tasks_counted"] == 4