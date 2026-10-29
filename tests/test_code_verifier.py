import pytest
from verifiers.code import verify_code

GOOD = {"merged": True, "approved": True, "ci_state": "success",
        "linked_issue": 12, "changed_lines": 40}


def test_all_signals_pass():
    v, c, _ = verify_code(GOOD)
    assert v == 1.0 and c == 0.9


def test_unmerged_pr_scores_lower():
    v, _, _ = verify_code({**GOOD, "merged": False})
    assert v == pytest.approx(0.65)


def test_trivial_change_flagged():
    v, _, note = verify_code({**GOOD, "changed_lines": 2})
    assert v == pytest.approx(0.9) and "nontrivial" in note


def test_unknown_ci_lowers_confidence_not_score():
    v, c, _ = verify_code({**GOOD, "ci_state": None})
    assert v == 1.0 and c == pytest.approx(0.78)


def test_no_data_is_a_gap():
    v, c, _ = verify_code({})
    assert v is None and c == 0.0

def test_open_pr_is_in_progress_not_failure():
    v, c, note = verify_code({**GOOD, "merged": False, "state": "open"})
    assert v is None and c == 0.0 and "In progress" in note

def test_closed_unmerged_pr_is_not_a_failure():
    v, c, note = verify_code({**GOOD, "merged": False, "state": "closed"})
    assert v is None and c == 0.0 and "Closed without merging" in note
    