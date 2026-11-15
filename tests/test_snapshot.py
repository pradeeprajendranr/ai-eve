import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import create_engine

from evaluation import manifest as mf
from scripts import freeze_snapshot as cli

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
SECRET_SALT = "TOP-SECRET-SALT-VALUE-12345"
SCHEME = {"salted": True, "fingerprint": "abc123def456"}
CLEAN = {"commit": "a" * 40, "dirty": False}
_n = [0]


def put(conn, person, task, payload, etype="code", ts="2026-10-05 10:00:00"):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, "
                         "timestamp, payload) VALUES (?,?,?,?,?,?,?)",
                         (f"s{_n[0]}", person, task, etype, "github", ts, json.dumps(payload)))


def make_db(path):
    engine = create_engine(f"sqlite:///{Path(path).as_posix()}")
    with engine.begin() as c:
        c.exec_driver_sql(EVIDENCE_SQL)
        for repo, count in (("o/a", 3), ("o/b", 2)):
            for i in range(1, count + 1):
                task = f"github:{repo}#{i}"
                put(c, f"gh_p{i}", task, {"kind": "pull_request", "author_is_bot": False})
                put(c, f"gh_p{i}", task, {"kind": "merge_status", "merged": i != 2})
        put(c, "gh_p9", "github:o/a#50", {"kind": "issue", "state": "open"}, "collaboration",
            "2026-11-01 09:00:00")
    engine.dispose()


@pytest.fixture(autouse=True)
def secret_salt(monkeypatch):
    monkeypatch.setenv("AIEVE_PSEUDONYM_SALT", SECRET_SALT)


@pytest.fixture()
def root(tmp_path):
    (tmp_path / "scoring" / "profiles").mkdir(parents=True)
    (tmp_path / "scoring" / "profiles" / "developer.yaml").write_text(
        'version: "developer-v0.4"\nweights:\n  code: 1.0\n', encoding="utf-8")
    return tmp_path


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "live.db"
    make_db(path)
    return path


# -------------------------------------------------------------------------- manifest

def fake_runner(head="a" * 40, status="", head_code=0, status_code=0):
    def run(cmd, **kw):
        if "rev-parse" in cmd:
            return NS(returncode=head_code, stdout=head + "\n")
        return NS(returncode=status_code, stdout=status)
    return run


def test_git_info_variants():
    assert mf.git_info(".", fake_runner()) == {"commit": "a" * 40, "dirty": False}
    assert mf.git_info(".", fake_runner(status=" M file.py\n"))["dirty"] is True
    assert mf.git_info(".", fake_runner(head_code=128))["error"] == "not a git repository"
    def boom(*a, **k):
        raise FileNotFoundError("git")
    assert mf.git_info(".", boom) == {"commit": None, "dirty": None, "error": "FileNotFoundError"}
    assert mf.git_info(".", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("git", 1)))["dirty"] is None


def test_profile_info_records_version_and_hash(root):
    info = mf.profile_info(root)
    text = (root / "scoring" / "profiles" / "developer.yaml").read_bytes()
    assert info == {"name": "developer", "version": "developer-v0.4",
                    "sha256": hashlib.sha256(text).hexdigest()}
    with pytest.raises(FileNotFoundError, match="nope.yaml"):
        mf.profile_info(root, "nope")


def test_package_versions_marks_missing_packages_as_none():
    v = mf.package_versions(("pytest", "definitely-not-installed-xyz"))
    assert v["pytest"] and v["definitely-not-installed-xyz"] is None


def test_build_manifest_content(root, db):
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        m = mf.build_manifest(conn, db, root, SCHEME, git=CLEAN)
    d = m["database"]
    assert d["file"] == "live.db" and d["sha256"] == mf.file_sha256(db)
    assert d["tasks"] == 6 and d["evidence_rows"] == 11 and d["people_count"] == 4
    assert d["repositories"] == {
        "o/a": {"tasks": 4, "pull_requests": 3, "eligible_merged_human_prs": 2},
        "o/b": {"tasks": 2, "pull_requests": 2, "eligible_merged_human_prs": 1}}
    assert d["eligible_prs_total"] == 3
    assert d["first_evidence"].startswith("2026-10-05") and d["last_evidence"].startswith("2026-11-01")
    assert m["profile"]["version"] == "developer-v0.4" and m["git"] == CLEAN
    assert m["pseudonyms"] == {"salted": True, "salt_fingerprint": "abc123def456"}
    assert m["manifest_version"] == mf.MANIFEST_VERSION and m["environment"]["python"]


def test_manifest_contains_no_salt_no_person_ids_no_absolute_paths(root, db, tmp_path):
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.connect() as conn:
        text = mf.dumps(mf.build_manifest(conn, db, root, SCHEME, git=CLEAN))
    assert SECRET_SALT not in text and "gh_p1" not in text
    assert str(tmp_path) not in text and tmp_path.name not in text


# -------------------------------------------------------------------------- the script

def run(root, db, out_root, name="snap-1", extra=(), **kw):
    args = [name, "--db", str(db), "--out-root", str(out_root), *extra]
    kw.setdefault("guard", lambda s: None)
    kw.setdefault("scheme", SCHEME)
    kw.setdefault("git", CLEAN)
    return cli.main(args, **kw)


@pytest.fixture()
def in_root(root, monkeypatch):
    monkeypatch.setattr(cli, "PROJECT_ROOT", root)
    return root


def test_freeze_creates_a_read_only_consistent_copy_and_manifest(in_root, db, tmp_path, capsys):
    out = tmp_path / "snaps"
    assert run(in_root, db, out) == 0
    folder = out / "snap-1"
    assert sorted(p.name for p in folder.iterdir()) == ["ai_eve.db", "manifest.json"]
    m = json.loads((folder / "manifest.json").read_text())
    assert m["database"]["sha256"] == mf.file_sha256(folder / "ai_eve.db")
    assert m["database"]["evidence_rows"] == 11
    for name in ("ai_eve.db", "manifest.json"):
        assert not (os.stat(folder / name).st_mode & stat.S_IWUSR)
    text = capsys.readouterr().out
    assert "Snapshot snap-1 frozen: 6 tasks, 11 evidence rows, 2 repositories, 3 eligible PRs" in text
    assert "make_rating_sheets.py --db" in text
    assert SECRET_SALT not in text + (folder / "manifest.json").read_text()


def test_snapshot_is_independent_of_later_changes_to_the_live_database(in_root, db, tmp_path):
    out = tmp_path / "snaps"
    run(in_root, db, out)
    frozen = mf.file_sha256(out / "snap-1" / "ai_eve.db")
    engine = create_engine(f"sqlite:///{db.as_posix()}")
    with engine.begin() as c:
        put(c, "gh_new", "github:o/a#99", {"kind": "issue"})
    engine.dispose()
    assert mf.file_sha256(out / "snap-1" / "ai_eve.db") == frozen


def test_existing_snapshot_is_never_overwritten(in_root, db, tmp_path, capsys):
    out = tmp_path / "snaps"
    assert run(in_root, db, out) == 0
    before = mf.file_sha256(out / "snap-1" / "manifest.json")
    assert run(in_root, db, out) == 1
    assert "never overwritten" in capsys.readouterr().out
    assert mf.file_sha256(out / "snap-1" / "manifest.json") == before


def test_dirty_working_tree_is_refused_unless_allowed_and_is_recorded(in_root, db, tmp_path, capsys):
    out = tmp_path / "snaps"
    dirty = {"commit": "b" * 40, "dirty": True}
    assert run(in_root, db, out, git=dirty) == 1
    assert "uncommitted changes" in capsys.readouterr().out and not (out / "snap-1").exists()
    assert run(in_root, db, out, extra=["--allow-dirty"], git=dirty) == 0
    assert json.loads((out / "snap-1" / "manifest.json").read_text())["git"]["dirty"] is True
    assert "(DIRTY)" in capsys.readouterr().out


def test_bad_inputs_stop_cleanly(in_root, db, tmp_path, capsys):
    out = tmp_path / "snaps"
    assert run(in_root, db, out, name="bad name!") == 1
    assert run(in_root, tmp_path / "missing.db", out) == 1
    assert capsys.readouterr().out.count("STOP:") == 2


def test_salt_mismatch_guard_stops_before_anything_is_created(in_root, db, tmp_path):
    def guard(session):
        raise SystemExit("STOP: salt mismatch")
    with pytest.raises(SystemExit, match="salt mismatch"):
        run(in_root, db, tmp_path / "snaps", guard=guard)
    assert not (tmp_path / "snaps").exists()


def test_a_failed_freeze_leaves_no_partial_snapshot(root, db, tmp_path, monkeypatch, capsys):
    empty_root = tmp_path / "empty"                      # no scoring profile -> manifest fails
    empty_root.mkdir()
    monkeypatch.setattr(cli, "PROJECT_ROOT", empty_root)
    out = tmp_path / "snaps"
    assert run(root, db, out) == 1
    assert "snapshot failed and was removed" in capsys.readouterr().out
    assert not (out / "snap-1").exists()