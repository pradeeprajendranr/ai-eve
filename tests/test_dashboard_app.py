"""Smoke test: the Streamlit page renders for each role using a fake API client."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import dashboard.client as client_module

APP = str(Path(__file__).resolve().parent.parent / "dashboard" / "app.py")

TASKS = [
    {"task_id": "github:o/r#1", "person_id": "gh_alice0000000", "score": 0.8, "overridden": False,
     "low_evidence": False, "profile_version": "developer-v0.1", "explanation": "Task score 0.80."},
    {"task_id": "github:o/r#2", "person_id": "gh_bob00000000000", "score": 0.5, "overridden": False,
     "low_evidence": True, "profile_version": "developer-v0.1", "explanation": "[LOW EVIDENCE] thin"},
]
EVIDENCE = [{"evidence_type": "code", "payload": {"kind": "pull_request", "state": "closed"},
             "timestamp": "2026-10-01T00:00:00", "person_id": "gh_alice0000000"}]


def fake_client(role):
    calls = []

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
            calls.append((task_id, score, reason))
            return {}

        def export(self, person_id):
            return {"person_id": person_id}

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


def test_lead_sees_table_hides_low_evidence_by_default_and_gets_override_form(monkeypatch):
    at, _ = run_app(monkeypatch, "lead")
    assert not at.exception
    assert len(at.dataframe[0].value) == 1                 # low-evidence task hidden
    assert any("Manager override" in s.value for s in at.subheader)
    assert len(at.number_input) == 1


def test_lead_override_form_calls_the_api_with_reason(monkeypatch):
    at, calls = run_app(monkeypatch, "lead")
    at.number_input[0].set_value(0.4)
    at.text_area[0].input("Blocked by vendor")
    at.button[0].click().run()
    assert calls == [("github:o/r#1", 0.4, "Blocked by vendor")]
    assert any("Override saved" in s.value for s in at.success)


def test_employee_has_no_override_form_but_has_data_export(monkeypatch):
    at, _ = run_app(monkeypatch, "employee")
    assert not at.exception
    assert not any("Manager override" in s.value for s in at.subheader)
    assert any("My data" in s.value for s in at.subheader)