from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from privacy import consent

CONSENT_SQL = ("CREATE TABLE consent (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "person_id VARCHAR NOT NULL, source VARCHAR NOT NULL, scope VARCHAR NOT NULL, "
               "granted_at DATETIME NOT NULL, revoked_at DATETIME, granted_by VARCHAR NOT NULL)")
AUDIT_SQL = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
             "action VARCHAR, target VARCHAR, timestamp DATETIME, details TEXT)")
EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, "
                "task_id VARCHAR, evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, "
                "payload TEXT, verification FLOAT, confidence FLOAT, explanation TEXT)")

T0 = datetime(2026, 11, 1, 12, 0, 0)


@pytest.fixture()
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    with engine.begin() as c:
        for sql in (CONSENT_SQL, AUDIT_SQL, EVIDENCE_SQL):
            c.exec_driver_sql(sql)
    with sessionmaker(bind=engine)() as s:
        yield s


def actions(session):
    return [r[0] for r in session.connection().exec_driver_sql(
        "SELECT action FROM audit_log ORDER BY id")]


def add_evidence(session, eid, person, source):
    session.connection().exec_driver_sql(
        "INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
        (eid, person, "t1", "collaboration", source, "2026-11-02 00:00:00", "{}",
         None, None, "x"))


def test_no_consent_by_default(session):
    assert not consent.has_consent(session, "gh_a", "github_comments", "chat_metadata")


def test_grant_then_has_consent_and_audited(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    session.commit()
    assert consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                               at=T0 + timedelta(days=1))
    assert actions(session) == ["consent.grant"]


def test_grant_is_idempotent(session):
    a = consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    b = consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    assert a == b
    assert len(consent.list_consents(session)) == 1
    assert actions(session) == ["consent.grant"]


def test_consent_does_not_reach_back_before_it_was_granted(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    assert not consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                                   at=T0 - timedelta(seconds=1))


def test_consent_is_per_source_scope_and_person(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    later = T0 + timedelta(days=1)
    assert not consent.has_consent(session, "gh_a", "meeting_import", "chat_metadata", at=later)
    assert not consent.has_consent(session, "gh_a", "github_comments", "action_items", at=later)
    assert not consent.has_consent(session, "gh_b", "github_comments", "chat_metadata", at=later)


def test_revoke_stops_consent_from_that_moment(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    n = consent.revoke(session, "gh_a", "github_comments", actor="gh_a",
                       now=T0 + timedelta(days=2))
    assert n == 1
    assert consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                               at=T0 + timedelta(days=1))          # while it was active
    assert not consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                                   at=T0 + timedelta(days=3))      # after withdrawal
    assert actions(session) == ["consent.grant", "consent.revoke"]


def test_revoke_one_scope_keeps_the_other(session):
    consent.grant(session, "gh_a", "meeting_import", "meeting_attendance", "admin", now=T0)
    consent.grant(session, "gh_a", "meeting_import", "action_items", "admin", now=T0)
    consent.revoke(session, "gh_a", "meeting_import", scope="action_items",
                   now=T0 + timedelta(days=1))
    later = T0 + timedelta(days=2)
    assert consent.has_consent(session, "gh_a", "meeting_import", "meeting_attendance", at=later)
    assert not consent.has_consent(session, "gh_a", "meeting_import", "action_items", at=later)


def test_revoke_without_active_consent_changes_nothing(session):
    assert consent.revoke(session, "gh_a", "github_comments") == 0
    assert actions(session) == []


def test_regrant_after_revoke_creates_a_new_record(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    consent.revoke(session, "gh_a", "github_comments", now=T0 + timedelta(days=1))
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin",
                  now=T0 + timedelta(days=5))
    assert len(consent.list_consents(session)) == 2
    assert not consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                                   at=T0 + timedelta(days=3))      # the gap stays uncovered
    assert consent.has_consent(session, "gh_a", "github_comments", "chat_metadata",
                               at=T0 + timedelta(days=6))


def test_unknown_source_or_scope_is_rejected(session):
    with pytest.raises(ValueError):
        consent.grant(session, "gh_a", "whatsapp", "chat_metadata", "admin")
    with pytest.raises(ValueError):
        consent.grant(session, "gh_a", "github_comments", "private_messages", "admin")
    with pytest.raises(ValueError):
        consent.has_consent(session, "gh_a", "nope", "chat_metadata")


def test_empty_person_id_is_rejected(session):
    with pytest.raises(ValueError):
        consent.grant(session, "", "github_comments", "chat_metadata", "admin")


def test_timezone_aware_times_are_converted_to_naive_utc(session):
    aware = datetime(2026, 11, 1, 17, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=aware)
    row = consent.list_consents(session)[0]
    assert row["granted_at"] == datetime(2026, 11, 1, 12, 0)


def test_list_filters(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    consent.grant(session, "gh_b", "github_comments", "chat_metadata", "admin", now=T0)
    consent.revoke(session, "gh_b", "github_comments", now=T0 + timedelta(days=1))
    assert len(consent.list_consents(session)) == 2
    assert len(consent.list_consents(session, "gh_a")) == 1
    assert [r["person_id"] for r in consent.list_consents(session, active_only=True)] == ["gh_a"]


def test_delete_refuses_while_consent_is_active(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    add_evidence(session, "e1", "gh_a", "github_comments")
    with pytest.raises(ValueError):
        consent.delete_collected(session, "gh_a", "github_comments", apply=True)
    assert len(session.connection().exec_driver_sql("SELECT id FROM evidence").all()) == 1


def test_delete_dry_run_then_apply_only_removes_that_person_and_source(session):
    consent.grant(session, "gh_a", "github_comments", "chat_metadata", "admin", now=T0)
    consent.revoke(session, "gh_a", "github_comments", now=T0 + timedelta(days=1))
    add_evidence(session, "e1", "gh_a", "github_comments")
    add_evidence(session, "e2", "gh_a", "github")             # code evidence: untouched
    add_evidence(session, "e3", "gh_b", "github_comments")    # another person: untouched
    dry = consent.delete_collected(session, "gh_a", "github_comments")
    assert dry == {"person_id": "gh_a", "source": "github_comments", "evidence": 1,
                   "applied": False}
    assert len(session.connection().exec_driver_sql("SELECT id FROM evidence").all()) == 3
    done = consent.delete_collected(session, "gh_a", "github_comments", apply=True)
    session.commit()
    assert done["evidence"] == 1 and done["applied"] is True
    left = {r[0] for r in session.connection().exec_driver_sql("SELECT id FROM evidence")}
    assert left == {"e2", "e3"}
    assert "consent.delete_collected" in actions(session)


def test_delete_with_nothing_to_delete_writes_no_audit_row(session):
    consent.delete_collected(session, "gh_a", "github_comments", apply=True)
    assert actions(session) == []