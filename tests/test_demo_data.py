import json
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from evaluation import sampling
from privacy.pseudonyms import person_id_for_username
from scoring import pipeline
from scoring.engine import load_profile, score_task
from scripts import make_demo_data as demo

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


# ------------------------------------------------------------------------- the generator

def test_the_demo_is_repeatable_and_the_seed_changes_it():
    a = [e.model_dump() for e in demo.build_demo(1)[1]]
    assert a == [e.model_dump() for e in demo.build_demo(1)[1]]
    assert a != [e.model_dump() for e in demo.build_demo(2)[1]]


def test_the_demo_has_the_expected_shape():
    tasks, evidence = demo.build_demo()
    kinds = {e.payload["kind"] for e in evidence}
    assert len(tasks) == 63 and len({t["task_id"] for t in tasks}) == 63
    assert len({e.id for e in evidence}) == len(evidence)
    assert kinds == {"issue", "pull_request", "merge_status", "review", "check_run"}
    assert all(t["task_id"].startswith(demo.DEMO_TASK_PREFIX) and t["title"].startswith("[DEMO]") for t in tasks)
    assert all(e.task_id.startswith(demo.DEMO_TASK_PREFIX) for e in evidence)
    bots = [e for e in evidence if e.payload["kind"] == "pull_request" and e.payload["author_is_bot"]]
    assert len(bots) == 3 and all(e.person_id == person_id_for_username(demo.BOT) for e in bots)


def test_only_invented_people_appear_and_only_as_pseudonyms():
    _, evidence = demo.build_demo()
    assert {e.person_id for e in evidence} <= demo.demo_person_ids()
    assert all(e.person_id.startswith("gh_") for e in evidence)
    assert {n for n, *_ in demo.DEVELOPERS} == {f"demo_dev_{i}" for i in range(1, 7)}


def test_payloads_carry_the_fields_the_real_readers_use():
    _, evidence = demo.build_demo()
    by_kind = defaultdict(list)
    for e in evidence:
        by_kind[e.payload["kind"]].append(e.payload)
    assert all({"changed_lines", "linked_issue", "state", "author_is_bot", "head_sha"} <= p.keys()
               for p in by_kind["pull_request"])
    assert all({"merged", "merged_at"} <= p.keys() for p in by_kind["merge_status"])
    assert all({"state", "body_words", "reviewer_is_bot"} <= p.keys() for p in by_kind["review"])
    assert all({"status", "conclusion", "name"} <= p.keys() for p in by_kind["check_run"])
    assert all({"state", "due_on", "closed_at", "author_is_bot"} <= p.keys() for p in by_kind["issue"])
    assert {p["state"] for p in by_kind["review"]} <= {"APPROVED", "COMMENTED", "CHANGES_REQUESTED"}
    assert any(p["merged"] for p in by_kind["merge_status"]) and not all(p["merged"] for p in by_kind["merge_status"])


def test_timestamps_are_aware_and_payload_dates_are_iso_strings():
    _, evidence = demo.build_demo()
    assert all(e.timestamp.tzinfo is not None for e in evidence)
    merged = [e.payload["merged_at"] for e in evidence if e.payload["kind"] == "merge_status" and e.payload["merged"]]
    assert all(len(m) == 20 and m.endswith("Z") for m in merged)


def test_developers_really_differ_when_scored_by_the_real_pipeline():
    _, evidence = demo.build_demo()
    records = [NS(task_id=e.task_id, person_id=e.person_id, payload=e.payload, timestamp=e.timestamp)
               for e in evidence]
    bundle = pipeline.build_bundle(records)
    profile = load_profile("developer")
    names = {person_id_for_username(n): n for n, *_ in demo.DEVELOPERS}
    scores = defaultdict(list)
    for task, rows in bundle.by_task.items():
        if pipeline.is_bot_task(rows):
            continue
        result = score_task(pipeline.task_results(task, rows, bundle, profile, {}, NOW), profile)
        if result["score"] is not None:
            scores[names[pipeline.owner_of(rows)]].append(result["score"])
    means = {n: statistics.mean(v) for n, v in scores.items() if len(v) >= 4}
    assert len(means) == 6
    assert max(means.values()) - min(means.values()) >= 0.15
    assert means["demo_dev_2"] > means["demo_dev_6"]          # careful beats newcomer


# ------------------------------------------------------- the sampler ignores demo data

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT)")


def put_row(conn, e):
    conn.exec_driver_sql("INSERT OR REPLACE INTO evidence VALUES (?,?,?,?,?,?,?)",
                         (e.id, e.person_id, e.task_id, str(e.evidence_type), e.source, str(e.timestamp),
                          json.dumps(e.payload)))


def test_demo_pull_requests_are_never_eligible_for_the_study_sample():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(EVIDENCE_SQL)
        for e in demo.build_demo()[1]:
            put_row(conn, e)
        for kind, payload in (("pull_request", {"kind": "pull_request", "author_is_bot": False}),
                              ("merge_status", {"kind": "merge_status", "merged": True})):
            conn.exec_driver_sql("INSERT INTO evidence VALUES (?,?,?,?,?,?,?)",
                                 (f"real-{kind}", "gh_real", "github:pallets/click#1", "code", "github",
                                  "2026-10-01", json.dumps(payload)))
    with engine.connect() as conn:
        eligible, report = sampling.eligible_prs(conn)
    assert [e["task_id"] for e in eligible] == ["github:pallets/click#1"]
    assert report["totals"]["demo_data_ignored"] == 63 and report["totals"]["pull_requests"] == 1
    assert sampling.DEMO_REPO_PREFIX == demo.DEMO_REPO.split("/")[0] + "/"


# ------------------------------------------------------------------------- the script

TABLES = ["CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, deadline DATETIME)",
          "CREATE TABLE people (person_id VARCHAR PRIMARY KEY)",
          "CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, person_id VARCHAR, "
          "score FLOAT, explanation TEXT, profile_version VARCHAR, created_at DATETIME)", EVIDENCE_SQL]


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        for sql in TABLES:
            conn.exec_driver_sql(sql)
    return sessionmaker(bind=engine)


def save(tasks, evidence, session):
    conn = session.connection()
    for t in tasks:
        conn.exec_driver_sql("INSERT OR REPLACE INTO tasks (task_id, title) VALUES (?,?)", (t["task_id"], t["title"]))
    for pid in {e.person_id for e in evidence}:
        conn.exec_driver_sql("INSERT OR REPLACE INTO people VALUES (?)", (pid,))
    for e in evidence:
        put_row(conn, e)
    session.commit()


def counts(factory):
    with factory() as s:
        return {t: s.connection().exec_driver_sql(f"SELECT COUNT(*) FROM {t}").scalar()
                for t in ("evidence", "tasks", "people", "scores")}


def run(factory, argv=(), scored=None):
    calls = scored if scored is not None else []
    return demo.main(list(argv), session_factory=factory, save=save, guard=lambda s: None,
                     score=lambda: calls.append(1))


def test_loading_fills_an_empty_database_and_scores_it(factory, capsys):
    calls = []
    assert run(factory, scored=calls) == 0
    c = counts(factory)
    assert c["tasks"] == 63 and c["evidence"] == 348 and c["people"] == 7
    assert calls == [1]
    out = capsys.readouterr().out
    assert "Demo data loaded: 63 tasks, 348 evidence rows (synthetic)" in out
    assert person_id_for_username("demo_dev_1") in out and "--remove" in out


def test_no_score_skips_scoring(factory):
    calls = []
    assert run(factory, ["--no-score"], scored=calls) == 0 and calls == []


def test_loading_twice_does_not_duplicate_anything(factory):
    run(factory)
    first = counts(factory)
    assert run(factory) == 0 and counts(factory) == first


def test_a_database_with_real_evidence_is_refused_and_left_untouched(factory, capsys):
    with factory() as s:
        s.connection().exec_driver_sql("INSERT INTO evidence VALUES ('e1','gh_x','github:pallets/click#1',"
                                       "'code','github','2026-10-01','{}')")
        s.commit()
    calls = []
    assert run(factory, scored=calls) == 1 and calls == []
    assert counts(factory)["evidence"] == 1 and counts(factory)["tasks"] == 0
    assert "already holds 1 evidence rows that are not demo data" in capsys.readouterr().out


def test_a_missing_evidence_table_is_a_clear_message(capsys):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    assert run(sessionmaker(bind=engine)) == 1
    assert "alembic upgrade head" in capsys.readouterr().out


def test_remove_deletes_only_demo_rows(factory, capsys):
    run(factory)
    with factory() as s:
        c = s.connection()
        c.exec_driver_sql("INSERT INTO evidence VALUES ('e1','gh_real','github:pallets/click#1','code','github','2026-10-01','{}')")
        c.exec_driver_sql("INSERT INTO tasks (task_id, title) VALUES ('github:pallets/click#1', 'real')")
        c.exec_driver_sql("INSERT INTO people VALUES ('gh_real')")
        c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
                          "VALUES ('github:demo-org/demo-app#1','x',0.5,'t','v','2026-11-01')")
        c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, created_at) "
                          "VALUES ('github:pallets/click#1','gh_real',0.5,'t','v','2026-11-01')")
        s.commit()
    capsys.readouterr()
    assert run(factory, ["--remove"]) == 0
    assert counts(factory) == {"evidence": 1, "tasks": 1, "people": 1, "scores": 1}
    assert "Demo data removed" in capsys.readouterr().out
    assert run(factory, ["--remove"]) == 0 and "No demo data found" in capsys.readouterr().out


def test_removing_leaves_a_database_that_accepts_the_demo_again(factory):
    run(factory)
    run(factory, ["--remove"])
    assert counts(factory) == {"evidence": 0, "tasks": 0, "people": 0, "scores": 0}
    assert run(factory) == 0 and counts(factory)["evidence"] == 348