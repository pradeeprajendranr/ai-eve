"""Smoke test: the Streamlit page renders for each role using a fake API client."""

from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import dashboard.client as client_module

APP = str(Path(__file__).resolve().parent.parent / "dashboard" / "app.py")

TASKS = [
    {"task_id": "github:o/r#1", "person_id": "gh_alice0000000", "score": 0.8, "overridden": False,
     "low_evidence": False, "profile_version": "developer-v0.4", "explanation": "Task score 0.80."},
    {"task_id": "github:o/r#2", "person_id": "gh_bob00000000000", "score": 0.5, "overridden": False,
     "low_evidence": True, "profile_version": "developer-v0.4", "explanation": "[LOW EVIDENCE] thin"},
]
EVIDENCE = [{"evidence_type": "code", "payload": {"kind": "pull_request", "state": "closed"},
             "timestamp": "2026-10-01T00:00:00", "person_id": "gh_alice0000000"}]


def fake_client(role):
    calls = {"override": [], "deadline": []}

    class Fake:
        def __init__(self, base_url, api_key, **kwargs):
            pass

        def me(self):
            return {"role": role, "identity": "gh_alice0000000" if role == "employee" else "lead_1"}

        def scores(self):
            return {"count": len(TASKS), "tasks": TASKS}

        def score(self, task_id):
            return next(t for t in TASKS if t["task_id"] == task_id)

        def evidence(self, task_id):
            return EVIDENCE

        def override(self, task_id, score, reason):
            calls["override"].append((task_id, score, reason))
            return {}

        def export(self, person_id):
            return {"person_id": person_id}

        def tasks(self):
            return {"tasks": [{"task_id": "github:o/r#1", "title": "Login page", "due_at": None},
                              {"task_id": "github:o/r#2", "title": None, "due_at": "2026-11-01T00:00:00+00:00"}]}

        def deadline(self, task_id):
            return {"task_id": task_id, "due_at": None}

        def set_deadline(self, task_id, due_at, reason):
            calls["deadline"].append((task_id, due_at, reason))
            return {}

        def people(self):
            return {"people": [
                {"person_id": "gh_alice0000000", "tasks_counted": 4, "tasks_total": 5,
                 "work_quality": 0.78, "work_interval": [0.64, 0.9], "prs_reviewed": 1,
                 "review_points": 1.2, "team_contribution": None},
                {"person_id": "gh_bob00000000000", "tasks_counted": 1, "tasks_total": 1,
                 "work_quality": None, "work_interval": None, "prs_reviewed": 6,
                 "review_points": 7.5, "team_contribution": 0.78}]}

        def person_summary(self, person_id):
            return {"person_id": person_id, "work_quality": 0.78, "work_interval": [0.64, 0.9],
                    "work_status": "ok", "team_contribution": None,
                    "team_status": "not enough evidence (1 of 3 reviewed PRs needed)", "prs_reviewed": 1,
                    "breakdown": [{"task_id": "github:o/r#1", "score": 0.8, "difficulty": 1.2,
                                   "confidence": 0.9, "weight_share": 1.0}],
                    "review_breakdown": []}

    return Fake, calls


def run_app(monkeypatch, role):
    fake, calls = fake_client(role)
    monkeypatch.setattr(client_module, "ApiClient", fake)
    at = AppTest.from_file(APP, default_timeout=20).run()
    at.sidebar.text_input[1].input("some-key").run()      # [0] API address, [1] API key
    return at, calls


def test_asks_for_key_first(monkeypatch):
    at = AppTest.from_file(APP, default_timeout=20).run()
    assert not at.exception and "Enter your API key" in at.info[0].value


def test_lead_sees_table_hides_low_evidence_by_default_and_gets_both_forms(monkeypatch):
    at, _ = run_app(monkeypatch, "lead")
    assert not at.exception
    assert len(at.dataframe[0].value) == 1                 # low-evidence task hidden
    subs = [s.value for s in at.subheader]
    assert "Manager override" in subs and "Set a deadline" in subs


def test_lead_override_form_calls_the_api_with_reason(monkeypatch):
    at, calls = run_app(monkeypatch, "lead")
    at.number_input[0].set_value(0.4)                      # the override score box comes first
    at.text_area[0].input("Blocked by vendor")
    at.button[0].click().run()
    assert calls["override"] == [("github:o/r#1", 0.4, "Blocked by vendor")]
    assert any("Override saved" in s.value for s in at.success)


def test_lead_deadline_form_sends_end_of_day_in_the_chosen_offset(monkeypatch):
    at, calls = run_app(monkeypatch, "lead")
    at.selectbox(key="deadline_task").select("github:o/r#2")
    at.date_input(key="deadline_day").set_value(date(2026, 11, 5))
    at.text_input(key="deadline_reason").input("Client moved the date")
    at.button[1].click().run()                             # second form's submit button
    assert calls["deadline"] == [("github:o/r#2", "2026-11-05T23:59:59+05:30", "Client moved the date")]
    assert any("Deadline saved" in s.value for s in at.success)


def test_employee_has_no_manager_forms_but_has_data_export(monkeypatch):
    at, _ = run_app(monkeypatch, "employee")
    assert not at.exception
    subs = [s.value for s in at.subheader]
    assert "Manager override" not in subs and "Set a deadline" not in subs
    assert "My data" in subs


def test_lead_sees_the_people_table_with_ranges_and_withheld_numbers(monkeypatch):
    at, _ = run_app(monkeypatch, "lead")
    assert "People summary" in [s.value for s in at.subheader]
    table = next(d.value for d in at.dataframe if "work quality" in d.value.columns)
    assert list(table["work quality"]) == ["0.78 (0.64 to 0.90)", "not enough evidence"]
    assert list(table["team contribution"]) == ["not enough evidence", "0.78"]


def test_employee_sees_their_own_summary_with_the_reasons(monkeypatch):
    at, _ = run_app(monkeypatch, "employee")
    assert "My summary" in [s.value for s in at.subheader]
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Work quality"] == "0.78" and metrics["Team contribution"] == "not enough evidence"
    assert any("weight_share" in d.value.columns for d in at.dataframe)