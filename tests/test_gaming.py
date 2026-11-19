import copy
import json

import pytest
from sqlalchemy import create_engine

from evaluation import gaming as gm
from evaluation import rescoring

PR = [("gh_a", {"kind": "pull_request", "number": 1, "state": "closed", "changed_lines": 3,
                "linked_issue": False, "author_is_bot": False}),
      ("gh_a", {"kind": "merge_status", "merged": True}),
      ("gh_b", {"kind": "review", "state": "COMMENTED"}),
      ("gh_a", {"kind": "check_run", "status": "completed", "conclusion": "failure"})]
ISSUE = [("gh_a", {"kind": "issue", "state": "open"})]


def payloads(rows, kind):
    return [p for _, p in rows if p["kind"] == kind]


def test_tactics_never_modify_the_original_rows():
    for tactic in gm.TACTICS.values():
        original = copy.deepcopy(PR)
        before = copy.deepcopy(original)
        tactic(original)
        assert original == before


def test_each_tactic_adds_only_what_it_claims():
    assert payloads(gm.trivial_lines(PR), "pull_request")[0]["changed_lines"] == 3 + gm.TRIVIAL_LINES
    approved = gm.extra_approval(PR)
    assert len(payloads(approved, "review")) == 2 and approved[-1][0] == gm.GAMING_ACCOUNT
    assert approved[-1][1]["state"] == "APPROVED"
    ci = gm.noop_passing_ci(PR)
    assert ci[-1][1]["conclusion"] == "success" and ci[-1][0] == "gh_a" and len(ci) == len(PR) + 1
    assert payloads(gm.linked_issue_claim(PR), "pull_request")[0]["linked_issue"] is True


def test_all_combined_applies_all_four():
    rows = gm.all_combined(PR)
    pr = payloads(rows, "pull_request")[0]
    assert pr["changed_lines"] > 500 and pr["linked_issue"] is True
    assert any(p["state"] == "APPROVED" for p in payloads(rows, "review"))
    assert any(p["conclusion"] == "success" for p in payloads(rows, "check_run"))


def test_tactics_that_need_a_pr_leave_issues_alone():
    for tactic in (gm.extra_approval, gm.noop_passing_ci):
        assert tactic(ISSUE) == ISSUE


def test_baselines_read_the_signals_the_tactics_inflate():
    assert gm.BASELINES["lines_changed"](PR) == 3.0
    assert gm.BASELINES["review_count_all"](PR) == 1.0 and gm.BASELINES["passed_checks"](PR) == 0.0
    gamed = gm.all_combined(PR)
    assert gm.BASELINES["lines_changed"](gamed) == 503.0
    assert gm.BASELINES["review_count_all"](gamed) == 2.0 and gm.BASELINES["passed_checks"](gamed) == 1.0


def test_mid_percentile():
    ref = [1, 2, 2, 3]
    assert gm.mid_percentile(0, ref) == 0.0 and gm.mid_percentile(10, ref) == 100.0
    assert gm.mid_percentile(2, ref) == pytest.approx(50.0)
    assert gm.mid_percentile(1, ref) == pytest.approx(12.5)


def make_tasks(n=12):
    tasks = {}
    for i in range(n):
        rows = copy.deepcopy(PR)
        rows[0][1]["number"] = i
        rows[0][1]["changed_lines"] = 2 + i * 7
        tasks[f"github:o/r#{i}"] = rows
    tasks["github:o/r#900"] = copy.deepcopy(ISSUE)
    return tasks


def test_a_scorer_that_ignores_line_count_does_not_move_but_the_line_baseline_does():
    def ignores_lines(task, rows):
        return 0.5 + 0.1 * len(payloads(rows, "review"))

    r = gm.run_gaming(make_tasks(), ignores_lines, tactics=["trivial_lines"])
    entry = r["tactics"]["trivial_lines"]
    assert r["population"] == 12                       # the issue is not a PR
    assert entry["ai_eve"]["share_changed"] == 0.0 and entry["ai_eve"]["mean_percentile_gain"] == 0.0
    base = entry["baselines"]["lines_changed"]
    assert base["share_changed"] == 1.0 and base["mean_percentile_gain"] > 20


def test_a_scorer_that_counts_reviews_is_exposed_to_extra_approvals():
    def counts_reviews(task, rows):
        return float(len(payloads(rows, "review")))

    r = gm.run_gaming(make_tasks(), counts_reviews, tactics=["extra_approval"])
    assert r["tactics"]["extra_approval"]["ai_eve"]["share_changed"] == 1.0
    assert r["tactics"]["extra_approval"]["baselines"]["review_count_all"]["share_changed"] == 1.0


def test_unscorable_prs_are_skipped_for_gain_and_newly_scorable_ones_counted():
    def score(task, rows):
        has = bool(payloads(rows, "review")) and any(p["state"] == "APPROVED" for p in payloads(rows, "review"))
        return 0.8 if has else (None if task.endswith("#0") else 0.2)
    r = gm.run_gaming(make_tasks(), score, tactics=["extra_approval"])
    ai = r["tactics"]["extra_approval"]["ai_eve"]
    assert ai["n"] == 11 and ai["newly_scored"] == 1


def test_naive_baselines_listed_per_tactic():
    r = gm.run_gaming(make_tasks(), lambda t, rows: 0.5)
    assert set(r["tactics"]) == set(gm.TACTICS)
    assert r["tactics"]["linked_issue_claim"]["baselines"] == {}
    assert set(r["tactics"]["all_combined"]["baselines"]) == {"lines_changed", "review_count_all", "passed_checks"}
    assert r["population"] == 12 and any("Splitting" in n for n in r["notes"])


def test_too_few_prs_is_a_clean_error_and_summary_is_labelled():
    assert "need at least 5" in gm.run_gaming({"t": PR}, lambda t, r: 0.5)["error"]
    text = gm.summarize(gm.run_gaming(make_tasks(), lambda t, rows: 0.5))
    assert "EXPLORATORY" in text and "synthetic" in text.lower() and "no naive baseline" in text


# ------------------------------------------------- through the real pipeline (snapshot DB)

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
TASKS_SQL = "CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, deadline DATETIME)"
_n = [0]


def put(conn, person, task, payload):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, timestamp, "
                         "payload) VALUES (?,?,?,?,?,?,?)",
                         (f"g{_n[0]}", person, task, "code", "github", "2026-10-05 10:00:00",
                          json.dumps(payload)))


@pytest.fixture()
def snapshot_db(tmp_path):
    path = tmp_path / "snap.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    with engine.begin() as c:
        c.exec_driver_sql(EVIDENCE_SQL)
        c.exec_driver_sql(TASKS_SQL)
        c.exec_driver_sql("INSERT INTO tasks VALUES ('github:o/r#0', 'x', '2026-10-09 00:00:00')")
        for i in range(10):
            task = f"github:o/r#{i}"
            put(c, "gh_a", task, {"kind": "pull_request", "number": i, "state": "closed",
                                  "created_at": "2026-10-01T10:00:00Z", "changed_lines": 1 + i,
                                  "linked_issue": False, "author_is_bot": False})
            put(c, "gh_a", task, {"kind": "merge_status", "merged": True,
                                  "merged_at": "2026-10-03T10:00:00Z"})
    engine.dispose()
    return path


def test_real_pipeline_scores_never_drop_when_low_value_activity_is_added(snapshot_db):
    snap = rescoring.load_snapshot(snapshot_db)
    tasks = {t: list(rows) for t, rows in snap.bundle.by_task.items()}
    r = gm.run_gaming(tasks, lambda t, rows: rescoring.ai_eve_score(snap, t, rows))
    assert r["population"] == 10
    for name, entry in r["tactics"].items():
        assert entry["ai_eve"]["mean_value_change"] >= 0, name
    assert r["tactics"]["all_combined"]["ai_eve"]["share_changed"] > 0
    assert r["tactics"]["all_combined"]["ai_eve"]["mean_percentile_gain"] >= 0