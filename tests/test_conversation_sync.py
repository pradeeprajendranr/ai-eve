from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from privacy import consent
from privacy.pseudonyms import person_id_for_username
from scripts import conversation_sync as sync

CONSENT_SQL = ("CREATE TABLE consent (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "person_id VARCHAR NOT NULL, source VARCHAR NOT NULL, scope VARCHAR NOT NULL, "
               "granted_at DATETIME NOT NULL, revoked_at DATETIME, granted_by VARCHAR NOT NULL)")
AUDIT_SQL = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
             "action VARCHAR, target VARCHAR, timestamp DATETIME, details TEXT)")

T = datetime(2026, 11, 10, 10, 0, 0, tzinfo=timezone.utc)


def user(login):
    return NS(login=login, type="User")


def make_client():
    comments = [NS(id=1, user=user("bob"), body="hello there", created_at=T + timedelta(minutes=5)),
                NS(id=2, user=user("carol"), body="hi", created_at=T + timedelta(minutes=9))]
    issue = NS(number=3, title="Fix", user=user("alice"), created_at=T, pull_request=None,
               get_comments=lambda: comments)
    repo = NS(get_issues=lambda state, sort, direction: iter([issue]))
    return NS(get_repo=lambda name: repo)


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    with engine.begin() as c:
        c.exec_driver_sql(CONSENT_SQL)
        c.exec_driver_sql(AUDIT_SQL)
    return sessionmaker(bind=engine)


def run(factory, saved):
    return sync.main(["o/r", "--limit", "5"], session_factory=factory, client=make_client(),
                     save=lambda tasks, evidence, session: saved.append((tasks, evidence)),
                     guard=lambda session: None)


def test_refuses_to_run_when_nobody_has_consented(factory, capsys):
    saved = []
    assert run(factory, saved) == 1
    assert saved == [] and "No active consent" in capsys.readouterr().out


def test_only_consented_people_are_saved_and_the_summary_counts_the_rest(factory, capsys):
    with factory() as s:
        consent.grant(s, person_id_for_username("bob"), "github_comments", "chat_metadata",
                      "test", now=T - timedelta(days=1))
        s.commit()
    saved = []
    assert run(factory, saved) == 0
    (tasks, evidence), = saved
    assert [e.person_id for e in evidence] == [person_id_for_username("bob")]
    out = capsys.readouterr().out
    assert "1 comment records stored" in out and "1 without consent" in out


def test_consent_granted_after_the_comment_does_not_cover_it(factory, capsys):
    with factory() as s:
        consent.grant(s, person_id_for_username("bob"), "github_comments", "chat_metadata",
                      "test", now=T + timedelta(days=1))      # after bob's comment
        s.commit()
    saved = []
    assert run(factory, saved) == 0
    assert saved == [] and "0 comment records stored" in capsys.readouterr().out