import pytest
from scoring.engine import load_profile, score_task

PROFILE = {"version": "test", "weights": {"timeliness": 0.3, "code": 0.7},
           "min_confidence": 0.3}


def test_worked_example_by_hand():
    # (0.3*0.2*0.5 + 0.7*0.9*0.9) / (0.3*0.2 + 0.7*0.9) = 0.597 / 0.69
    r = score_task({"timeliness": (0.5, 0.2, "x"), "code": (0.9, 0.9, "y")}, PROFILE)
    assert r["score"] == pytest.approx(0.865, abs=1e-3)
    assert r["confidence"] == pytest.approx(0.69)
    assert not r["low_evidence"]


def test_gap_is_excluded_not_zero():
    r = score_task({"timeliness": (None, 0.0, "open"), "code": (0.9, 0.9, "y")}, PROFILE)
    assert r["score"] == pytest.approx(0.9)
    assert r["gaps"] == ["timeliness"]
    assert r["confidence"] == pytest.approx(0.63)


def test_all_gaps_gives_no_score():
    r = score_task({}, PROFILE)
    assert r["score"] is None and r["low_evidence"]


def test_thin_evidence_is_flagged():
    r = score_task({"timeliness": (0.5, 0.2, "x")}, PROFILE)
    assert r["score"] == pytest.approx(0.5)
    assert r["confidence"] == pytest.approx(0.06) and r["low_evidence"]


def test_weights_are_configurable():
    heavy = {**PROFILE, "weights": {"timeliness": 0.9, "code": 0.1}}
    r = score_task({"timeliness": (0.5, 0.2, "x"), "code": (0.9, 0.9, "y")}, heavy)
    assert r["score"] == pytest.approx(0.633, abs=1e-3)

def test_developer_profile_file_loads():
    profile = load_profile("developer")
    assert set(profile["weights"]) == {"timeliness", "code", "document"}
    assert sum(profile["weights"].values()) == pytest.approx(1.0)