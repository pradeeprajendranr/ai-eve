import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from privacy import consent
from scoring import engagement as eng

CFG = eng.settings()
T0 = datetime(2026, 10, 1)


def comment(words=30, question=False, minutes=10, to_other=True):
    return {"kind": "comment", "words": words, "has_question": question,
            "response_minutes": minutes, "to_other": to_other}


def test_defaults_can_be_overridden_but_unknown_keys_are_ignored():
    cfg = eng.settings({"discussion_scale": 4.0, "min_tasks": 9, "nonsense": 1})
    assert cfg["discussion_scale"] == 4.0 and "min_tasks" not in cfg and "nonsense" not in cfg


def test_comment_weight_rules():
    assert eng.comment_weight(comment(words=2), CFG) == 0.0                 # too short
    assert eng.comment_weight(comment(words=3), CFG) < 0.4                  # barely counts
    assert eng.comment_weight(comment(words=25), CFG) == pytest.approx(1.0)
    assert eng.comment_weight(comment(words=100), CFG) == pytest.approx(1.0)  # no extra for length
    assert eng.comment_weight(comment(question=True), CFG) == pytest.approx(0.7)
    assert eng.comment_weight(comment(minutes=3000), CFG) == pytest.approx(0.8)
    assert eng.comment_weight(comment(minutes=None), CFG) == pytest.approx(1.0)


def test_own_thread_comments_earn_nothing():
    rows = [(f"t{i}", comment(to_other=False)) for i in range(5)]
    d = eng.discussion(rows, CFG)
    assert d["discussion_points"] == 0 and d["threads_helped"] == 0


def test_many_comments_in_one_thread_cannot_dominate():
    spam = [("t1", comment()) for _ in range(30)]
    single = [("t1", comment())]
    assert eng.discussion(spam, CFG)["discussion_points"] == pytest.approx(1.4)   # 1 + 0.2 * 2
    assert eng.discussion(single, CFG)["discussion_points"] == pytest.approx(1.0)


def test_index_needs_enough_threads_then_levels_off():
    few = eng.discussion([(f"t{i}", comment()) for i in range(2)], CFG)
    assert few["discussion_index"] is None and "2 of 3" in few["discussion_status"]
    some = eng.discussion([(f"t{i}", comment()) for i in range(3)], CFG)
    lots = eng.discussion([(f"t{i}", comment()) for i in range(300)], CFG)
    assert 0 < some["discussion_index"] < lots["discussion_index"] <= 1.0
    assert lots["discussion_index"] == pytest.approx(1.0, abs=1e-3)


def test_attendance_rate_and_minimum():
    rows = [{"rate": 1.0}, {"rate": 0.5}]
    assert eng.attendance(rows, CFG)["attendance_rate"] is None
    rows.append({"rate": 0.0})
    a = eng.attendance(rows, CFG)
    assert a["attendance_rate"] == 0.5 and a["meetings_counted"] == 3


def test_action_items_credit_rules():
    rows = [
        {"action_id": "m:a1", "done": True, "on_time": True},     # self reported: 0.6
        {"action_id": "m:a2", "done": True, "on_time": True},     # verified: 1.0
        {"action_id": "m:a3", "done": True, "on_time": False},    # verified but late: 0.7
        {"action_id": "m:a4", "done": False, "on_time": None},    # not done: 0
    ]
    a = eng.action_items(rows, {"m:a2", "m:a3"}, CFG)
    assert a["action_items"] == 4 and a["action_items_done"] == 3
    assert a["action_items_verified"] == 2
    assert a["action_item_rate"] == pytest.approx((0.6 + 1.0 + 0.7) / 4, abs=1e-3)


def test_action_items_below_minimum_show_no_rate():
    a = eng.action_items([{"action_id": "x", "done": True}], set(), CFG)
    assert a["action_item_rate"] is None and "1 of 3" in a["action_status"]


# ----------------------------------------------------------------------- attach (database)

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
CONSENT_SQL = ("CREATE TABLE consent (id INTEGER PRIMARY KEY AUTOINCREMENT, person_id VARCHAR NOT NULL, "
               "source VARCHAR NOT NULL, scope VARCHAR NOT NULL, granted_at DATETIME NOT NULL, "
               "revoked_at DATETIME, granted_by VARCHAR NOT NULL)")
AUDIT_SQL = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, action VARCHAR, "
             "target VARCHAR, timestamp DATETIME, details TEXT)")


@pytest.fixture()
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    with engine.begin() as c:
        for sql in (EVIDENCE_SQL, CONSENT_SQL, AUDIT_SQL):
            c.exec_driver_sql(sql)
    with sessionmaker(bind=engine)() as s:
        yield s


_counter = [0]


def put(session, person, task, source, payload):
    _counter[0] += 1
    session.connection().exec_driver_sql(
        "INSERT INTO evidence (id, person_id, task_id, evidence_type, source, timestamp, payload) "
        "VALUES (?,?,?,?,?,?,?)",
        (f"e{_counter[0]}", person, task, "collaboration", source, "2026-10-05", json.dumps(payload)))


def grant(session, person, source, scope):
    consent.grant(session, person, source, scope, "test", now=T0)


def three_comment_threads(session, person):
    for i in range(3):
        put(session, person, f"github:o/r#{i}", "github_comments", comment())


def test_attach_returns_the_same_list_when_there_is_no_engagement_data(session):
    summaries = [{"person_id": "gh_a"}]
    put(session, "gh_a", "github:o/r#1", "github", {"kind": "pull_request"})  # ordinary evidence
    assert eng.attach(session, summaries) is summaries


def test_attach_ignores_everything_without_consent(session):
    three_comment_threads(session, "gh_a")
    summaries = [{"person_id": "gh_a"}]
    assert eng.attach(session, summaries) is summaries


def test_attach_without_a_consent_table_fails_closed():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    with engine.begin() as c:
        c.exec_driver_sql(EVIDENCE_SQL)
    with sessionmaker(bind=engine)() as s:
        put(s, "gh_a", "github:o/r#1", "github_comments", comment())
        summaries = [{"person_id": "gh_a"}]
        assert eng.attach(s, summaries) is summaries


def test_attach_adds_engagement_for_consented_people_and_leaves_inputs_unmodified(session):
    three_comment_threads(session, "gh_a")
    grant(session, "gh_a", "github_comments", "chat_metadata")
    original = {"person_id": "gh_a", "team_contribution": 0.4}
    out = eng.attach(session, [original])
    assert "engagement" not in original                       # not mutated
    e = out[0]["engagement"]
    assert out[0]["team_contribution"] == 0.4                 # existing numbers untouched
    assert e["threads_helped"] == 3 and e["discussion_index"] is not None
    assert e["version"] == "engagement-v0.1" and "weak" in e["note"]


def test_revoked_consent_removes_the_person_from_the_report_even_before_deletion(session):
    three_comment_threads(session, "gh_a")
    grant(session, "gh_a", "github_comments", "chat_metadata")
    consent.revoke(session, "gh_a", "github_comments", now=T0 + timedelta(days=1))
    summaries = [{"person_id": "gh_a"}]
    assert eng.attach(session, summaries) is summaries


def test_consent_is_needed_per_scope(session):
    for m in range(3):
        put(session, "gh_a", f"meeting:m{m}", "meeting_import",
            {"kind": "meeting_attendance", "rate": 1.0})
        put(session, "gh_a", f"meeting:m{m}", "meeting_import",
            {"kind": "action_item", "action_id": f"m{m}:a", "done": True, "on_time": True,
             "linked_task": None})
    grant(session, "gh_a", "meeting_import", "meeting_attendance")      # no action_items scope
    e = eng.attach(session, [{"person_id": "gh_a"}])[0]["engagement"]
    assert e["meetings_counted"] == 3 and e["attendance_rate"] == 1.0
    assert e["action_items"] == 0


def test_person_with_only_engagement_data_gets_a_blank_summary(session):
    three_comment_threads(session, "gh_new")
    grant(session, "gh_new", "github_comments", "chat_metadata")
    out = eng.attach(session, [{"person_id": "gh_other"}], {"min_tasks": 3, "min_reviewed_prs": 3})
    assert [s["person_id"] for s in out] == ["gh_other", "gh_new"]
    blank = out[1]
    assert blank["work_quality"] is None and "0 of 3" in blank["work_status"]
    assert blank["engagement"]["threads_helped"] == 3
    assert "engagement" in out[0]                              # consistent shape for everyone


def test_action_item_is_verified_only_by_a_closed_task_the_person_took_part_in(session):
    for i in range(3):
        put(session, "gh_a", f"meeting:m{i}", "meeting_import",
            {"kind": "action_item", "action_id": f"m{i}:a", "done": True, "on_time": True,
             "linked_task": f"github:o/r#{i}"})
    grant(session, "gh_a", "meeting_import", "action_items")
    # #0 closed and gh_a took part -> verified. #1 closed but gh_a absent -> not verified.
    # #2 open -> not verified.
    put(session, "gh_a", "github:o/r#0", "github", {"kind": "pull_request"})
    put(session, "gh_b", "github:o/r#0", "github", {"kind": "issue", "state": "closed"})
    put(session, "gh_b", "github:o/r#1", "github", {"kind": "issue", "state": "closed"})
    put(session, "gh_a", "github:o/r#2", "github", {"kind": "issue", "state": "open"})
    e = eng.attach(session, [{"person_id": "gh_a"}])[0]["engagement"]
    assert e["action_items"] == 3 and e["action_items_verified"] == 1
    assert e["action_item_rate"] == pytest.approx((1.0 + 0.6 + 0.6) / 3, abs=1e-3)


def test_merged_pull_request_also_verifies(session):
    for i in range(3):
        put(session, "gh_a", f"meeting:m{i}", "meeting_import",
            {"kind": "action_item", "action_id": f"m{i}:a", "done": True, "on_time": None,
             "linked_task": "github:o/r#9"})
    grant(session, "gh_a", "meeting_import", "action_items")
    put(session, "gh_a", "github:o/r#9", "github", {"kind": "pull_request"})
    put(session, "gh_a", "github:o/r#9", "github", {"kind": "merge_status", "merged": True})
    e = eng.attach(session, [{"person_id": "gh_a"}])[0]["engagement"]
    assert e["action_items_verified"] == 3


def test_attach_leaves_summaries_alone_when_the_evidence_table_has_no_source_column():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE evidence (id VARCHAR, person_id VARCHAR, task_id VARCHAR, "
                          "payload TEXT)")
    with sessionmaker(bind=engine)() as s:
        summaries = [{"person_id": "gh_a"}]
        assert eng.attach(s, summaries) is summaries