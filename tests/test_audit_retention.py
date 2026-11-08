import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from privacy.retention import purge_audit

CUTOFF = datetime(2026, 11, 1) - timedelta(days=1095)          # three years back
OLD, NEW = "2022-01-01 00:00:00", "2026-10-01 00:00:00"


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
                          "action VARCHAR, target VARCHAR, timestamp DATETIME, details JSON)")
    with sessionmaker(bind=engine)() as s:
        yield s


def add(session, action, ts):
    session.connection().exec_driver_sql(
        "INSERT INTO audit_log (actor, action, target, timestamp, details) VALUES ('x',?,?,?,?)",
        (action, "t", ts, json.dumps({})))


def actions(session):
    return [r[0] for r in session.connection().exec_driver_sql("SELECT action FROM audit_log ORDER BY id")]


def seed(session):
    add(session, "pseudonym_scheme", OLD)          # an old scheme record is still the LATEST one
    add(session, "override_score", OLD)
    add(session, "set_deadline", OLD)
    add(session, "override_score", NEW)
    session.commit()


def test_a_dry_run_counts_but_deletes_nothing(session):
    seed(session)
    counts = purge_audit(session, CUTOFF, apply=False)
    assert counts["audit_rows"] == 2 and counts["applied"] is False
    assert len(actions(session)) == 4


def test_old_rows_go_but_the_latest_scheme_record_and_recent_rows_stay(session):
    seed(session)
    purge_audit(session, CUTOFF, apply=True, actor="admin_1")
    assert actions(session) == ["pseudonym_scheme", "override_score", "audit_purge"]


def test_only_the_latest_scheme_record_is_protected(session):
    add(session, "pseudonym_scheme", OLD)
    add(session, "pseudonym_scheme", OLD)
    session.commit()
    purge_audit(session, CUTOFF, apply=True)
    assert actions(session).count("pseudonym_scheme") == 1


def test_the_purge_is_itself_logged_and_a_second_run_does_nothing(session):
    seed(session)
    purge_audit(session, CUTOFF, apply=True)
    again = purge_audit(session, CUTOFF, apply=True)
    assert again["audit_rows"] == 0 and actions(session).count("audit_purge") == 1


def test_a_recent_cutoff_removes_nothing(session):
    seed(session)
    assert purge_audit(session, datetime(2020, 1, 1), apply=True)["audit_rows"] == 0