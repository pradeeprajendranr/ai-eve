import csv
import hashlib
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from evaluation import ratings as rt
from evaluation import rescoring
from evaluation import sampling as sm
from scripts import run_ablation as ablation_cli
from scripts import run_gaming as gaming_cli

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
TASKS_SQL = "CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, deadline DATETIME)"
SCORES_SQL = ("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, person_id VARCHAR, "
              "score FLOAT, explanation TEXT, profile_version VARCHAR, created_at DATETIME)")
_n = [0]


def put(conn, person, task, payload):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, timestamp, "
                         "payload) VALUES (?,?,?,?,?,?,?)",
                         (f"r{_n[0]}", person, task, "code", "github", "2026-10-05 10:00:00",
                          json.dumps(payload)))


def build_db(path, n=14, with_bot=True):
    rng = random.Random(2)
    engine = create_engine(f"sqlite:///{Path(path).as_posix()}")
    with engine.begin() as c:
        for sql in (EVIDENCE_SQL, TASKS_SQL, SCORES_SQL):
            c.exec_driver_sql(sql)
        c.exec_driver_sql("INSERT INTO tasks VALUES ('github:o/r#0', 'x', '2026-10-09 00:00:00')")
        for i in range(n):
            task = f"github:o/r#{i}"
            put(c, "gh_a", task, {"kind": "pull_request", "number": i, "state": "closed",
                                  "created_at": "2026-10-01T10:00:00Z", "changed_lines": rng.randint(1, 80),
                                  "linked_issue": rng.random() < 0.5, "author_is_bot": False})
            put(c, "gh_a", task, {"kind": "merge_status", "merged": True, "merged_at": "2026-10-03T10:00:00Z"})
            if rng.random() < 0.6:
                put(c, "gh_b", task, {"kind": "review", "state": "APPROVED"})
            c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, "
                              "created_at) VALUES (?,?,?,?,?,?)",
                              (task, "gh_a", 0.5, "Task score 0.50 (evidence confidence 0.60).",
                               "developer-v0.4", "x"))
        if with_bot:
            put(c, "gh_bot", "github:o/r#800", {"kind": "pull_request", "number": 800, "author_is_bot": True,
                                                "state": "closed", "changed_lines": 10})
        put(c, "gh_m", "meeting:m1", {"kind": "meeting_attendance", "rate": 1.0})
    engine.dispose()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "snap.db"
    build_db(path)
    return path


def test_load_snapshot_reads_evidence_and_manager_deadlines(db):
    snap = rescoring.load_snapshot(db)
    assert len(snap.bundle.by_task) == 16
    assert snap.manager_deadlines == {"github:o/r#0": datetime(2026, 10, 9, tzinfo=timezone.utc)}
    assert snap.profile["weights"] and snap.now.tzinfo is not None


def test_loading_and_scoring_never_modify_the_database(db):
    before = digest(db)
    snap = rescoring.load_snapshot(db)
    for task in list(snap.bundle.by_task):
        rescoring.results_for(snap, task)
    assert digest(db) == before


def test_results_for_accepts_modified_rows_without_touching_the_bundle(db):
    snap = rescoring.load_snapshot(db)
    task = "github:o/r#1"
    original = list(snap.bundle.by_task[task])
    base = rescoring.results_for(snap, task)
    gamed = rescoring.results_for(snap, task, original + [("x", {"kind": "review", "state": "APPROVED"})])
    assert gamed["code"][0] >= base["code"][0]
    assert snap.bundle.by_task[task] == original


def test_missing_database_is_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        rescoring.load_snapshot(tmp_path / "nope.db")


# ----------------------------------------------------------------- run_gaming script

def test_gaming_script_writes_a_result_and_never_overwrites(db, capsys):
    before = digest(db)
    assert gaming_cli.main(["--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "Gaming study on 14 PRs" in out          # the bot PR and the meeting are excluded
    result = json.loads((db.parent / "gaming_result.json").read_text())
    assert result["population"] == 14 and "all_combined" in result["tactics"]
    assert digest(db) == before
    assert gaming_cli.main(["--db", str(db)]) == 1 and "never overwritten" in capsys.readouterr().out
    assert gaming_cli.main(["--db", str(db), "--out", "second.json"]) == 0


def test_gaming_script_stops_on_missing_database_or_too_few_prs(tmp_path, capsys):
    assert gaming_cli.main(["--db", str(tmp_path / "nope.db")]) == 1
    small = tmp_path / "small.db"
    build_db(small, n=3, with_bot=False)
    assert gaming_cli.main(["--db", str(small)]) == 1
    assert capsys.readouterr().out.count("STOP:") == 2 and not (tmp_path / "gaming_result.json").exists()


# --------------------------------------------------------------- run_ablation script

def make_draw(tmp_path, db, lock=True):
    tasks = [f"github:o/r#{i}" for i in range(14)]
    pool = [{"task_id": t, "repo": "o/r", "number": int(t.split("#")[1]),
             "url": sm.pr_url("o/r", t.split("#")[1])} for t in tasks]
    draw = tmp_path / "draw"
    sm.write_study(draw, sm.draw(pool, 14, 5), ["A", "B"], 5, {"totals": {}, "per_repo": {}})
    key = {}
    with open(draw / "key.csv", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key[row["item_id"]] = row["task_id"]
    returned = draw / "returned"
    returned.mkdir()
    rng = random.Random(1)
    for label, template in rt.find_sheets(draw).items():
        rows, _, _ = rt.read_sheet(template)
        for row in rows:
            row["score"] = str(rng.randint(1, 5))
        with open(returned / template.name, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=sm.SHEET_COLUMNS)
            w.writeheader()
            w.writerows([{c: r.get(c, "") for c in sm.SHEET_COLUMNS} for r in rows])
    if lock:
        rt.lock(returned, ["A", "B"])
    return draw


def test_ablation_script_runs_and_reports_how_many_stored_scores_were_reproduced(tmp_path, db, capsys):
    draw = make_draw(tmp_path, db)
    args = [str(draw), "--db", str(db), "--seed", "3", "--resamples", "150"]
    assert ablation_cli.main(args) == 0
    out = capsys.readouterr().out
    assert "Ablation on" in out and "Re-scoring reproduced" in out and "EXPLORATORY" in out
    result = json.loads((draw / "ablation_result.json").read_text())
    assert result["pre_registered_run"] is True and "without_code" in result["variants"]
    assert set(result["stored_scores_reproduced"]) == {"matching", "compared"}
    assert ablation_cli.main(args) == 1 and "never overwritten" in capsys.readouterr().out


def test_ablation_script_refuses_unlocked_ratings_unless_allowed(tmp_path, db, capsys):
    draw = make_draw(tmp_path, db, lock=False)
    args = [str(draw), "--db", str(db), "--seed", "3", "--resamples", "100"]
    assert ablation_cli.main(args) == 1 and "not locked" in capsys.readouterr().out
    assert ablation_cli.main(args + ["--allow-unlocked"]) == 0
    assert "NOT A PRE-REGISTERED RUN" in capsys.readouterr().out