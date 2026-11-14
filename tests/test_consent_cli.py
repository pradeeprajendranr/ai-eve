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