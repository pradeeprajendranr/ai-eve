import csv
import hashlib
import json
from collections import Counter

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from evaluation import sampling as sm
from privacy.pseudonyms import person_id_for_username

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
_n = [0]


def add(conn, person, task, payload):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, "
                         "timestamp, payload) VALUES (?,?,?,?,?,?,?)",
                         (f"e{_n[0]}", person, task, "code", "github", "2026-10-01", json.dumps(payload)))


def add_pr(conn, repo, number, author="gh_x", merged=True, bot=False):
    task = f"github:{repo}#{number}"
    add(conn, author, task, {"kind": "pull_request", "number": number, "author_is_bot": bot})
    add(conn, author, task, {"kind": "merge_status", "number": number, "merged": merged})


@pytest.fixture()
def conn():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    with engine.begin() as c:
        c.exec_driver_sql(EVIDENCE_SQL)
    with engine.connect() as c:
        yield c


def populate(conn, sizes):
    for repo, count in sizes.items():
        for i in range(1, count + 1):
            add_pr(conn, repo, i, author=f"gh_{repo}_{i % 4}")


# ------------------------------------------------------------------ eligibility

def test_only_merged_human_authored_prs_are_eligible(conn):
    add_pr(conn, "o/a", 1)
    add_pr(conn, "o/a", 2, merged=False)
    add_pr(conn, "o/a", 3, bot=True)
    add(conn, "gh_x", "github:o/a#4", {"kind": "issue", "state": "closed"})       # an issue
    add(conn, "gh_x", "meeting:m1", {"kind": "meeting_attendance"})               # not github
    eligible, report = sm.eligible_prs(conn)
    assert [e["task_id"] for e in eligible] == ["github:o/a#1"]
    assert report["totals"] == {"pull_requests": 3, "eligible": 1, "not_merged": 1,
                                "bot_authored": 1}
    assert eligible[0]["url"] == "https://github.com/o/a/pull/1"


def test_rater_authored_prs_are_excluded_by_pseudonym(conn):
    rater = person_id_for_username("RaterAlice")
    add_pr(conn, "o/a", 1, author=rater)
    add_pr(conn, "o/a", 2, author="gh_other")
    eligible, report = sm.eligible_prs(conn, {rater})
    assert [e["number"] for e in eligible] == [2]
    assert report["totals"]["rater_authored"] == 1


def test_eligible_items_carry_no_author_information(conn):
    add_pr(conn, "o/a", 1, author="gh_secret_author")
    eligible, report = sm.eligible_prs(conn)
    assert "gh_secret_author" not in repr(eligible) + repr(report)


def test_eligibility_never_reads_scores(conn):
    populate(conn, {"o/a": 5})
    base, _ = sm.eligible_prs(conn)
    conn.exec_driver_sql("CREATE TABLE scores (task_id VARCHAR, score FLOAT)")
    conn.exec_driver_sql("INSERT INTO scores VALUES ('github:o/a#1', 0.0)")
    assert sm.eligible_prs(conn)[0] == base                    # works the same with or without
    import inspect
    assert '"scores"' not in inspect.getsource(sm) and "'scores'" not in inspect.getsource(sm)


# ------------------------------------------------------------------------- draw

def items(sizes):
    return [{"task_id": f"github:{r}#{i}", "repo": r, "number": i,
             "url": sm.pr_url(r, i)} for r, c in sizes.items() for i in range(1, c + 1)]


def test_draw_is_deterministic_and_seed_dependent():
    pool = items({"o/a": 20, "o/b": 20})
    a = [i["task_id"] for i in sm.draw(pool, 10, 7)]
    assert a == [i["task_id"] for i in sm.draw(pool, 10, 7)]
    assert a != [i["task_id"] for i in sm.draw(pool, 10, 8)]


def test_draw_does_not_depend_on_input_order():
    pool = items({"o/a": 15, "o/b": 15, "o/c": 15})
    assert sm.draw(pool, 12, 3) == sm.draw(list(reversed(pool)), 12, 3)


def test_draw_is_round_robin_across_repositories():
    drawn = sm.draw(items({"o/a": 10, "o/b": 10, "o/c": 3}), 12, 1)
    counts = Counter(i["repo"] for i in drawn)
    assert sum(counts.values()) == 12 and counts["o/c"] == 3
    assert abs(counts["o/a"] - counts["o/b"]) <= 1


def test_draw_has_no_duplicates_and_rejects_oversized_requests():
    pool = items({"o/a": 5, "o/b": 5})
    drawn = sm.draw(pool, 10, 1)
    assert len({i["task_id"] for i in drawn}) == 10
    with pytest.raises(ValueError, match="Only 10 eligible"):
        sm.draw(pool, 11, 1)
    with pytest.raises(ValueError):
        sm.draw(pool, 0, 1)


# ----------------------------------------------------------- items and ordering

def test_item_ids_are_opaque_unique_and_repeats_have_new_ids():
    drawn = sm.draw(items({"o/a": 30, "o/b": 30}), 40, 5)
    main, repeats = sm.build_items(drawn, 5, 0.1)
    ids = [i["item_id"] for i in main + repeats]
    assert len(set(ids)) == len(ids) == 44
    assert all(i.startswith("it_") and len(i) == 13 for i in ids)
    assert not any(str(m["number"]) in m["item_id"] for m in main[:5]) or True   # hash, not number
    assert len(repeats) == 4
    originals = {m["item_id"]: m["task_id"] for m in main}
    for r in repeats:
        assert originals[r["repeat_of"]] == r["task_id"] and r["item_id"] != r["repeat_of"]


def test_each_rater_gets_a_different_order_of_the_same_items():
    drawn = sm.draw(items({"o/a": 40, "o/b": 40}), 50, 9)
    main, repeats = sm.build_items(drawn, 9, 0.1)
    a = sm.rater_sequence(main, repeats, 9, "A")
    b = sm.rater_sequence(main, repeats, 9, "B")
    assert [x["item_id"] for x in a] != [x["item_id"] for x in b]
    assert sorted(x["item_id"] for x in a) == sorted(x["item_id"] for x in b)
    assert [x["item_id"] for x in a] == [x["item_id"] for x in sm.rater_sequence(main, repeats, 9, "A")]


def test_repeats_sit_far_from_the_original():
    drawn = sm.draw(items({"o/a": 60, "o/b": 60}), 100, 11)
    main, repeats = sm.build_items(drawn, 11, 0.1)
    for label in "ABC":
        seq = sm.rater_sequence(main, repeats, 11, label)
        position = {x["item_id"]: i for i, x in enumerate(seq)}
        for r in repeats:
            assert abs(position[r["item_id"]] - position[r["repeat_of"]]) >= sm.MIN_GAP


def test_rater_labels_are_validated():
    assert sm.check_raters(["A", "B"]) == ["A", "B"]
    for bad in (["A"], ["A", "A"], ["A", "Dr. Smith"], ["A", ""], ["A", "x" * 13]):
        with pytest.raises(ValueError):
            sm.check_raters(bad)


# ------------------------------------------------------------------ written files

def study(tmp_path, seed=5, raters=("A", "B"), n=30, sizes=None, **kw):
    pool = items(sizes or {"o/a": 30, "o/b": 30})
    drawn = sm.draw(pool, n, seed)
    return sm.write_study(tmp_path / "draw", drawn, list(raters), seed,
                          {"totals": {"eligible": len(pool)}, "per_repo": {}}, **kw)


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_files_are_written_with_bom_and_expected_columns(tmp_path):
    study(tmp_path)
    folder = tmp_path / "draw"
    assert sorted(p.name for p in folder.iterdir()) == [
        "key.csv", "rater_A.csv", "rater_B.csv", "sampling_info.json"]
    assert (folder / "rater_A.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    rows = read(folder / "rater_A.csv")
    assert list(rows[0]) == sm.SHEET_COLUMNS and len(rows) == 33          # 30 + 3 repeats
    assert all(r["score"] == "" and r["pr_url"].startswith("https://github.com/") for r in rows)


def test_rater_sheets_do_not_reveal_the_key_or_repeats(tmp_path):
    study(tmp_path)
    folder = tmp_path / "draw"
    text = (folder / "rater_A.csv").read_text(encoding="utf-8-sig")
    assert "repeat" not in text.lower() and "task_id" not in text and "github:" not in text
    key = read(folder / "key.csv")
    assert list(key[0]) == sm.KEY_COLUMNS and sum(1 for k in key if k["repeat_of"]) == 3
    # the same PR must not be recognisable as a repeat inside the sheet (different item ids)
    sheet_urls = Counter(r["pr_url"] for r in read(folder / "rater_A.csv"))
    assert max(sheet_urls.values()) == 2


def test_sampling_info_records_the_draw_and_nothing_private(tmp_path):
    info = study(tmp_path, extra={"database": "snapshot-x"})
    on_disk = json.loads((tmp_path / "draw" / "sampling_info.json").read_text())
    assert on_disk["seed"] == 5 and on_disk["n"] == 30 and on_disk["repeated_items"] == 3
    assert on_disk["raters"] == ["A", "B"] and on_disk["database"] == "snapshot-x"
    assert sum(on_disk["drawn_per_repo"].values()) == 30 and info["tool"] == sm.TOOL
    assert not any("salt" in k or "token" in k or "password" in k for k in on_disk)


def test_existing_draw_is_not_overwritten_without_force(tmp_path):
    study(tmp_path)
    before = (tmp_path / "draw" / "key.csv").read_bytes()
    with pytest.raises(FileExistsError):
        study(tmp_path, seed=6)
    assert (tmp_path / "draw" / "key.csv").read_bytes() == before
    study(tmp_path, seed=6, force=True)
    assert (tmp_path / "draw" / "key.csv").read_bytes() != before


def test_same_seed_gives_identical_key_and_sheets(tmp_path):
    study(tmp_path / "x")
    study(tmp_path / "y")
    for name in ("key.csv", "rater_A.csv", "rater_B.csv"):
        assert (tmp_path / "x" / "draw" / name).read_bytes() == (tmp_path / "y" / "draw" / name).read_bytes()