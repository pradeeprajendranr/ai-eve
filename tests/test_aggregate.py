from verifiers.aggregate import aggregate_pr, task_timing
from verifiers.code import verify_code

PR = {"kind": "pull_request", "changed_lines": 40, "linked_issue": True}
MERGE = {"kind": "merge_status", "merged": True, "merged_at": "2026-10-09T12:00:00+00:00"}
REVIEW = {"kind": "review", "state": "APPROVED"}
CHECK_OK = {"kind": "check_run", "status": "completed", "conclusion": "success"}


def test_full_pr_gives_perfect_code_score():
    agg = aggregate_pr([PR, MERGE, REVIEW, CHECK_OK])
    assert agg["ci_state"] == "success"
    v, c, _ = verify_code(agg)
    assert v == 1.0 and c == 0.9


def test_failing_check_wins():
    bad = {"kind": "check_run", "status": "completed", "conclusion": "failure"}
    assert aggregate_pr([PR, MERGE, CHECK_OK, bad])["ci_state"] == "failure"


def test_no_checks_means_unknown_ci():
    assert aggregate_pr([PR, MERGE, REVIEW])["ci_state"] is None


def test_issue_without_pr_is_a_gap():
    assert aggregate_pr([{"kind": "issue"}]) == {}


def test_timing_prefers_merge_date_and_reads_due_date():
    issue = {"kind": "issue", "due_on": "2026-10-10T00:00:00+00:00",
             "closed_at": "2026-10-11T00:00:00+00:00"}
    assert task_timing([issue, MERGE]) == ("2026-10-10T00:00:00+00:00",
                                           "2026-10-09T12:00:00+00:00")