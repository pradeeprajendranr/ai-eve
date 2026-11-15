import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from privacy.pseudonyms import person_id_for_username
from scripts import make_rating_sheets as cli

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
_n = [0]


def _add(conn, person, task, payload):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, "
                         "timestamp, payload) VALUES (?,?,?,?,?,?,?)",
                         (f"c{_n[0]}", person, task, "code", "github", "2026-10-01", json.dumps(payload)))


def add_pr(conn, repo, number, author="gh_x", merged=True, bot=False):
    task = f"github:{repo}#{number}"
    _add(conn, author, task, {"kind": "pull_request", "number": number, "author_is_bot": bot})
    _add(conn, author, task, {"kind": "merge_status", "number": number, "merged": merged})


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "snap.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    with engine.begin() as c:
        c.exec_driver_sql(EVIDENCE_SQL)
        for repo in ("o/a", "o/b"):
            for i in range(1, 31):
                add_pr(c, repo, i, author=person_id_for_username(f"dev{i % 5}"))
        add_pr(c, "o/a", 99, merged=False)
    engine.dispose()
    return path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_dry_run_prints_counts_and_writes_nothing(db, tmp_path, capsys):
    before = digest(db)
    assert cli.main(["--db", str(db), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "61 PRs in the database: 60 eligible, 1 not merged" in out
    assert "o/a" in out and "o/b" in out
    assert digest(db) == before and not (Path(__file__).parent.parent / "evaluation" / "sheets" / "draw-None").exists()


def test_full_run_writes_the_study_and_never_modifies_the_database(db, tmp_path, capsys):
    before, out_dir = digest(db), tmp_path / "out"
    code = cli.main(["--db", str(db), "--seed", "42", "--raters", "A", "B", "C", "--n", "40",
                     "--out", str(out_dir)])
    assert code == 0
    assert digest(db) == before
    assert sorted(p.name for p in out_dir.iterdir()) == [
        "key.csv", "rater_A.csv", "rater_B.csv", "rater_C.csv", "sampling_info.json"]
    info = json.loads((out_dir / "sampling_info.json").read_text())
    assert info["n"] == 40 and info["drawn_per_repo"] == {"o/a": 20, "o/b": 20}
    assert "Keep key.csv private" in capsys.readouterr().out


def test_exclude_authors_removes_their_prs_and_never_prints_the_username(db, tmp_path, capsys):
    code = cli.main(["--db", str(db), "--dry-run", "--exclude-authors", "dev1", "dev2"],
                    guard=lambda session: None)
    out = capsys.readouterr().out
    assert code == 0 and "written by a rater" in out
    assert "36 eligible" in out and "24 written by a rater" in out
    assert "dev1" not in out and "dev2" not in out


def test_guard_failure_stops_before_anything_is_read(db, capsys):
    def guard(session):
        raise SystemExit("STOP: salt mismatch")
    with pytest.raises(SystemExit, match="salt mismatch"):
        cli.main(["--db", str(db), "--dry-run", "--exclude-authors", "dev1"], guard=guard)


def test_requires_seed_and_raters_unless_dry_run(db):
    with pytest.raises(SystemExit):
        cli.main(["--db", str(db), "--raters", "A", "B"])
    with pytest.raises(SystemExit):
        cli.main(["--db", str(db), "--seed", "1"])


def test_bad_inputs_stop_cleanly(db, tmp_path, capsys):
    assert cli.main(["--db", str(tmp_path / "missing.db"), "--dry-run"]) == 1
    assert cli.main(["--db", str(db), "--seed", "1", "--raters", "A"]) == 1
    assert cli.main(["--db", str(db), "--seed", "1", "--raters", "A", "B", "--n", "500",
                     "--out", str(tmp_path / "o")]) == 1
    out = capsys.readouterr().out
    assert out.count("STOP:") == 3 and "Only 60 eligible" in out


def test_second_draw_into_the_same_folder_is_refused(db, tmp_path, capsys):
    args = ["--db", str(db), "--seed", "1", "--raters", "A", "B", "--n", "10",
            "--out", str(tmp_path / "o")]
    assert cli.main(args) == 0
    assert cli.main(args) == 1
    assert "already holds a draw" in capsys.readouterr().out