import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from privacy import consent
from privacy.pseudonyms import person_id_for_username
from scripts import consent as cli

CONSENT_SQL = ("CREATE TABLE consent (id INTEGER PRIMARY KEY AUTOINCREMENT, "
               "person_id VARCHAR NOT NULL, source VARCHAR NOT NULL, scope VARCHAR NOT NULL, "
               "granted_at DATETIME NOT NULL, revoked_at DATETIME, granted_by VARCHAR NOT NULL)")
AUDIT_SQL = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, "
             "action VARCHAR, target VARCHAR, timestamp DATETIME, details TEXT)")
EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, "
                "task_id VARCHAR, evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, "
                "payload TEXT, verification FLOAT, confidence FLOAT, explanation TEXT)")


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    with engine.begin() as c:
        for sql in (CONSENT_SQL, AUDIT_SQL, EVIDENCE_SQL):
            c.exec_driver_sql(sql)
    return sessionmaker(bind=engine)


def test_cli_grant_list_revoke_delete_flow(factory, capsys):
    assert cli.main(["grant", "Alice", "github_comments", "chat_metadata"], factory) == 0
    pid = person_id_for_username("Alice")
    with factory() as s:
        assert consent.has_consent(s, pid, "github_comments", "chat_metadata")
        stored = s.connection().exec_driver_sql("SELECT person_id FROM consent").all()
        assert stored == [(pid,)]                       # a pseudonym, never the username
        s.connection().exec_driver_sql(
            "INSERT INTO evidence VALUES ('e1',?,'t1','collaboration','github_comments',"
            "'2026-11-02','{}',NULL,NULL,'x')", (pid,))
        s.commit()
    assert cli.main(["delete", "Alice", "github_comments", "--apply"], factory) == 1
    assert "STOP" in capsys.readouterr().out            # still consented: refused
    assert cli.main(["revoke", "Alice", "github_comments"], factory) == 0
    assert cli.main(["delete", "Alice", "github_comments"], factory) == 0
    assert "Would delete 1" in capsys.readouterr().out
    assert cli.main(["delete", "Alice", "github_comments", "--apply"], factory) == 0
    assert "Deleted 1" in capsys.readouterr().out
    assert cli.main(["list"], factory) == 0
    assert "1 record(s)." in capsys.readouterr().out
    with factory() as s:
        assert "alice" not in str(s.connection().exec_driver_sql(
            "SELECT * FROM audit_log").all()).lower()


def test_cli_rejects_unknown_source(factory):
    with pytest.raises(SystemExit):
        cli.main(["grant", "Alice", "whatsapp", "chat_metadata"], factory)


def test_cli_grant_since_covers_past_activity_and_is_audited(factory, capsys):
    from datetime import datetime
    assert cli.main(["grant", "Alice", "meeting_import", "action_items",
                     "--since", "2026-10-01"], factory) == 0
    assert "covering activity from 2026-10-01" in capsys.readouterr().out
    pid = person_id_for_username("Alice")
    with factory() as s:
        assert consent.has_consent(s, pid, "meeting_import", "action_items",
                                   at=datetime(2026, 10, 5))
        assert not consent.has_consent(s, pid, "meeting_import", "action_items",
                                       at=datetime(2026, 9, 30))
        details = s.connection().exec_driver_sql("SELECT details FROM audit_log").all()[0][0]
        assert "2026-10-01" in details


def test_cli_rejects_a_badly_formatted_since_date(factory):
    with pytest.raises(SystemExit):
        cli.main(["grant", "Alice", "meeting_import", "action_items", "--since", "yesterday"],
                 factory)