import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from privacy import consent
from privacy.pseudonyms import person_id_for_username
from scripts import make_demo_meetings, meeting_import as cli
from scripts import show_engagement

CONSENT_SQL = ("CREATE TABLE consent (id INTEGER PRIMARY KEY AUTOINCREMENT, person_id VARCHAR NOT NULL, "
               "source VARCHAR NOT NULL, scope VARCHAR NOT NULL, granted_at DATETIME NOT NULL, "
               "revoked_at DATETIME, granted_by VARCHAR NOT NULL)")
AUDIT_SQL = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, action VARCHAR, "
             "target VARCHAR, timestamp DATETIME, details TEXT)")


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    with engine.begin() as c:
        c.exec_driver_sql(CONSENT_SQL)
        c.exec_driver_sql(AUDIT_SQL)
    return sessionmaker(bind=engine)


def run(factory, argv, saved):
    return cli.main(argv, session_factory=factory,
                    save=lambda tasks, evidence, session: saved.append((tasks, evidence)),
                    guard=lambda session: None)


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def grant(factory, user, scope):
    with factory() as s:
        consent.grant(s, person_id_for_username(user), "meeting_import", scope, "test")
        s.commit()


def test_imports_only_consented_rows_and_reports_the_rest(factory, tmp_path, capsys):
    f = write(tmp_path, "a.csv", "meeting_id,date,planned_minutes,username,minutes_attended\n"
                                 "m1,2026-11-02,60,alice,50\nm1,2026-11-02,60,bob,50\n")
    grant(factory, "alice", "meeting_attendance")
    saved = []
    with factory() as s:        # consent that starts before the meeting date
        s.connection().exec_driver_sql("UPDATE consent SET granted_at='2020-01-01 00:00:00'")
        s.commit()
    assert run(factory, ["--attendance", f], saved) == 0
    (tasks, evidence), = saved
    assert [e.person_id for e in evidence] == [person_id_for_username("alice")]
    out = capsys.readouterr().out
    assert "1 records stored from 2 rows" in out and "1 without consent" in out


def test_problems_are_printed_and_exit_code_is_2(factory, tmp_path, capsys):
    f = write(tmp_path, "a.csv", "meeting_id,date,planned_minutes,username,minutes_attended\n"
                                 "m1,bad-date,60,alice,50\n")
    assert run(factory, ["--attendance", f], []) == 2
    assert "problem: attendance line 2" in capsys.readouterr().out


def test_missing_file_or_columns_stop_cleanly(factory, tmp_path, capsys):
    assert run(factory, ["--attendance", str(tmp_path / "nope.csv")], []) == 1
    bad = write(tmp_path, "b.csv", "meeting_id,date\nm1,2026-11-02\n")
    assert run(factory, ["--attendance", bad], []) == 1
    assert capsys.readouterr().out.count("STOP:") == 2


def test_requires_at_least_one_file(factory):
    with pytest.raises(SystemExit):
        run(factory, [], [])


def test_demo_generator_is_repeatable_and_synthetic(tmp_path, capsys):
    make_demo_meetings.main(str(tmp_path / "d1"), seed=7)
    make_demo_meetings.main(str(tmp_path / "d2"), seed=7)
    a = (tmp_path / "d1" / "synthetic_attendance.csv").read_text()
    assert a == (tmp_path / "d2" / "synthetic_attendance.csv").read_text()
    assert "demo_ana" in a and a.count("\n") == 1 + 5 * 4
    assert "SYNTHETIC" in capsys.readouterr().out


def test_show_engagement_prints_scores_and_handles_empty(factory, capsys):
    assert show_engagement.main(session_factory=factory, report=lambda s: [{"person_id": "x"}]) == 0
    assert "No engagement data" in capsys.readouterr().out
    person = {"person_id": "gh_abcdefghijklmnop", "engagement": {
        "discussion_index": 0.5, "threads_helped": 4, "attendance_rate": None, "meetings_counted": 1,
        "action_item_rate": 0.8, "action_items_done": 3, "action_items": 4,
        "action_items_verified": 2, "note": "NOTE TEXT"}}
    assert show_engagement.main(session_factory=factory, report=lambda s: [person]) == 0
    out = capsys.readouterr().out
    assert "discussion 0.5 (4 threads)" in out and "attendance n/a" in out and "NOTE TEXT" in out