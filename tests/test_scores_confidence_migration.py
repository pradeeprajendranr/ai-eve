"""The "scores confidence" migration, tested on a database shaped like yours before it ran."""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from scoring import store

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"
OLD_SCORES = ("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR NOT NULL, "
              "person_id VARCHAR NOT NULL, score FLOAT NOT NULL, explanation TEXT, "
              "profile_version VARCHAR NOT NULL, created_at DATETIME NOT NULL)")
AUDIT = ("CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor VARCHAR, action VARCHAR, "
         "target VARCHAR, timestamp DATETIME, details TEXT)")
ROWS = [
    ("t1", "gh_a", 0.71, "Task score 0.71 (evidence confidence 0.64).\n- code: v=0.9", "developer-v0.4"),
    ("t2", "gh_a", 0.31, "[LOW EVIDENCE] Task score 0.31 (evidence confidence 0.18).", "developer-v0.4"),
    ("t3", "gh_b", 0.50, "Something unexpected with no confidence in it", "developer-v0.4"),
    ("t4", "gh_b", 0.80, None, "developer-v0.4"),
    ("t5", "gh_a", 0.90, "Manager override by lead: checked. Computed score was 0.71.", "manager-override"),
    ("t6", "gh_c", 0.40, "Task score 0.40 (evidence confidence 1.00).", "developer-v0.4"),
    ("t7", "gh_c", 0.20, "[LOW EVIDENCE] Task score 0.20 (evidence confidence .05).", "developer-v0.4"),
]


@pytest.fixture(scope="module")
def migration():
    files = sorted(VERSIONS.glob("*scores_confidence*.py"))
    assert len(files) == 1, f"expected exactly one migration file named *_scores_confidence.py, found {files}"
    spec = importlib.util.spec_from_file_location("scores_confidence_migration", files[0])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def engine():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(OLD_SCORES)
        conn.exec_driver_sql(AUDIT)
        for t, p, s, e, v in ROWS:
            conn.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, "
                                 "created_at) VALUES (?,?,?,?,?,?)", (t, p, s, e, v, "2026-11-01 10:00:00"))
    return engine


def run(engine, step):
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            step()


def table(engine):
    with engine.connect() as conn:
        return {r[0]: r[1:] for r in conn.exec_driver_sql(
            "SELECT task_id, score, explanation, confidence, low_evidence FROM scores")}


def test_the_file_chains_onto_the_previous_revision(migration):
    assert migration.revision == "9b1f4c7d2e60" and migration.down_revision == "325145964d0f"


def test_upgrade_adds_two_nullable_columns(engine, migration):
    run(engine, migration.upgrade)
    columns = {c["name"]: c for c in inspect(engine).get_columns("scores")}
    assert columns["confidence"]["nullable"] and columns["low_evidence"]["nullable"]
    assert len(table(engine)) == len(ROWS)


def test_upgrade_fills_old_rows_from_their_text(engine, migration):
    run(engine, migration.upgrade)
    rows = table(engine)
    assert rows["t1"][2:] == (0.64, 0)                     # confidence read, not low
    assert rows["t2"][2:] == (0.18, 1)                     # low-evidence prefix -> flag set
    assert rows["t3"][2:] == (None, 0)                     # unreadable text: no confidence, not low
    assert rows["t4"][2:] == (None, 0)                     # NULL explanation is handled
    assert rows["t6"][2:] == (1.0, 0) and rows["t7"][2:] == (0.05, 1)   # "1.00" and ".05"


def test_manager_overrides_keep_null_columns(engine, migration):
    run(engine, migration.upgrade)
    assert table(engine)["t5"][2:] == (None, None)


def test_upgrade_changes_no_existing_value(engine, migration):
    before = {t: v[:2] for t, v in table_before(engine).items()}
    run(engine, migration.upgrade)
    assert {t: v[:2] for t, v in table(engine).items()} == before


def table_before(engine):
    with engine.connect() as conn:
        return {r[0]: r[1:] for r in conn.exec_driver_sql("SELECT task_id, score, explanation FROM scores")}


def test_upgrade_on_an_empty_table(migration):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(OLD_SCORES)
    run(engine, migration.upgrade)
    assert {"confidence", "low_evidence"} <= {c["name"] for c in inspect(engine).get_columns("scores")}


def test_downgrade_removes_the_columns_and_keeps_every_row(engine, migration):
    run(engine, migration.upgrade)
    run(engine, migration.downgrade)
    assert {"confidence", "low_evidence"}.isdisjoint({c["name"] for c in inspect(engine).get_columns("scores")})
    assert table_before(engine).keys() == {r[0] for r in ROWS}
    assert table_before(engine)["t1"][1].startswith("Task score 0.71")


def test_upgrade_then_downgrade_then_upgrade_gives_the_same_result(engine, migration):
    run(engine, migration.upgrade)
    first = table(engine)
    run(engine, migration.downgrade)
    run(engine, migration.upgrade)
    assert table(engine) == first


def test_new_scores_are_saved_with_real_values_after_the_migration(engine, migration):
    from sqlalchemy.orm import Session
    run(engine, migration.upgrade)
    result = {"score": 0.66, "confidence": 0.639, "low_evidence": False, "explanation": "Task score 0.66",
              "profile_version": "developer-v0.4"}
    with Session(engine) as session:
        assert store.save_task_score(session, "t_new", "gh_z", result)
        session.commit()
        low = dict(result, score=0.2, confidence=0.12, low_evidence=True)
        store.save_task_score(session, "t_low", "gh_z", low)
        session.commit()
    rows = table(engine)
    assert rows["t_new"][2:] == (0.639, 0) and rows["t_low"][2:] == (0.12, 1)
    assert rows["t_low"][1].startswith("[LOW EVIDENCE] ")           # the text prefix is still written