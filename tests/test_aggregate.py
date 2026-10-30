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

from verifiers.aggregate import github_due_source

PR_FULL = {"kind": "pull_request", "state": "closed", "created_at": "2026-10-01T00:00:00+00:00"}
MERGED = {"kind": "merge_status", "merged": True, "merged_at": "2026-10-12T12:00:00+00:00"}


def test_submitted_policy_uses_pr_opening_time_for_merged_prs():
    issue = {"kind": "issue", "due_on": "2026-10-10T00:00:00+00:00"}
    assert task_timing([issue, PR_FULL, MERGED], "submitted")[1] == "2026-10-01T00:00:00+00:00"
    assert task_timing([issue, PR_FULL, MERGED], "merged")[1] == "2026-10-12T12:00:00+00:00"


def test_submitted_policy_ignores_unmerged_prs():
    unmerged = {"kind": "merge_status", "merged": False, "merged_at": None}
    assert task_timing([PR_FULL, unmerged], "submitted")[1] is None


def test_submitted_policy_falls_back_when_old_data_has_no_created_at():
    old_pr = {"kind": "pull_request", "state": "closed"}
    assert task_timing([old_pr, MERGED], "submitted")[1] == "2026-10-12T12:00:00+00:00"


def test_due_source_reading_including_old_rows():
    assert github_due_source([{"kind": "issue", "due_on": "x", "due_source": "label"}]) == "label"
    assert github_due_source([{"kind": "issue", "due_on": "x"}]) == "milestone"   # old rows
    assert github_due_source([{"kind": "issue", "due_on": None}]) is None
    assert github_due_source([]) is None