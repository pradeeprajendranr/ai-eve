"""The pipeline must give exactly what the old inline code in scripts/score_all.py gave.
`legacy_*` below are copied from that script as it was before the refactor."""

import json
from collections import defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from scoring import pipeline
from verifiers.aggregate import aggregate_pr, github_due_source, task_timing
from verifiers.code import verify_code
from verifiers.timeliness import verify_timeliness


# The document and screenshot verifiers are replaced by recorders: this file tests that the
# pipeline hands them exactly the same inputs as the old inline code did, not their internals.
def verify_documents(docs, index, cfg):
    return 0.6, 0.5, repr((docs, index, cfg))


def verify_screenshots(shots, index, cfg):
    return 0.7, 0.5, repr((shots, index, cfg))


@pytest.fixture(autouse=True)
def recorders(monkeypatch):
    monkeypatch.setattr(pipeline, "verify_documents", verify_documents)
    monkeypatch.setattr(pipeline, "verify_screenshots", verify_screenshots)

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)
PROFILE = {"version": "developer-v0.4",
           "weights": {"timeliness": 0.30, "code": 0.55, "document": 0.10, "screenshot": 0.05},
           "timeliness": {"completion": "submitted", "penalty_per_day": 0.2, "overdue_score": 0.25},
           "document": {}, "screenshot": {}}


def legacy_bundle(records):
    by_task = defaultdict(list)
    docs_by_task = defaultdict(list)
    doc_index = []
    shots_by_task = defaultdict(list)
    shot_index = []
    for row in records:
        payload = row.payload
        if isinstance(payload, str):
            payload = json.loads(payload)
        by_task[row.task_id].append((row.person_id, payload))
        if payload.get("kind") == "document":
            docs_by_task[row.task_id].append(
                {"person_id": row.person_id, "timestamp": row.timestamp, "payload": payload})
            doc_index.append({"task_id": row.task_id, "person_id": row.person_id,
                              "path": payload.get("path"), "timestamp": row.timestamp,
                              "sha256": payload.get("sha256"), "minhash": payload.get("minhash")})
        if payload.get("kind") == "screenshot":
            shots_by_task[row.task_id].append(
                {"task_id": row.task_id, "person_id": row.person_id,
                 "timestamp": row.timestamp, "payload": payload})
            shot_index.append({"task_id": row.task_id, "person_id": row.person_id,
                               "timestamp": row.timestamp, "sha256": payload.get("sha256"),
                               "dhash": payload.get("dhash")})
    return by_task, docs_by_task, doc_index, shots_by_task, shot_index


def legacy_results(task_id, rows, docs_by_task, doc_index, shots_by_task, shot_index,
                   profile, manager_deadlines, now):
    settings = profile.get("timeliness", {})
    completion = settings.get("completion", "merged")
    penalty = settings.get("penalty_per_day", 0.1)
    overdue_score = settings.get("overdue_score", 0.3)
    doc_settings = profile.get("document", {})
    shot_settings = profile.get("screenshot", {})
    payloads = [p for _, p in rows]
    github_due, completed_at = task_timing(payloads, completion)
    if task_id in manager_deadlines:
        due_at, source = manager_deadlines[task_id].isoformat(), "manager"
    else:
        due_at, source = github_due, github_due_source(payloads) or "manager"
    return {
        "timeliness": verify_timeliness(
            due_at, completed_at, penalty_per_day=penalty, now=now,
            due_source=source, overdue_score=overdue_score),
        "code": verify_code(aggregate_pr(payloads)),
        "document": verify_documents(docs_by_task.get(task_id, []), doc_index, doc_settings),
        "screenshot": verify_screenshots(shots_by_task.get(task_id, []), shot_index, shot_settings),
    }


def rec(task, person, payload, as_json=False, ts=datetime(2026, 10, 5)):
    return NS(task_id=task, person_id=person, payload=json.dumps(payload) if as_json else payload,
              timestamp=ts)


def records():
    def pr(n, **kw):
        return {"kind": "pull_request", "number": n, "state": "closed",
                "created_at": "2026-10-01T10:00:00Z", "changed_lines": 40,
                "linked_issue": True, "author_is_bot": False, **kw}

    return [
        rec("github:o/r#1", "gh_a", pr(1)),
        rec("github:o/r#1", "gh_a", {"kind": "merge_status", "merged": True,
                                     "merged_at": "2026-10-03T10:00:00Z"}, as_json=True),
        rec("github:o/r#1", "gh_b", {"kind": "review", "state": "APPROVED"}),
        rec("github:o/r#1", "gh_a", {"kind": "check_run", "status": "completed", "conclusion": "success"}),
        rec("github:o/r#1", "gh_a", {"kind": "issue", "due_on": "2026-10-02T00:00:00Z",
                                     "due_source": "label"}),
        rec("github:o/r#2", "gh_c", pr(2, state="open")),
        rec("github:o/r#3", "gh_bot", pr(3, author_is_bot=True)),
        rec("github:o/r#4", "gh_d", pr(4)),
        rec("github:o/r#4", "gh_d", {"kind": "document", "path": "d.md", "sha256": "abc", "minhash": [1, 2]}),
        rec("github:o/r#4", "gh_d", {"kind": "screenshot", "sha256": "def", "dhash": "0f0f"}),
        rec("github:o/r#4", "gh_e", {"kind": "document", "path": "e.md", "sha256": "xyz", "minhash": [3, 4]}),
    ]


def test_bundle_matches_the_legacy_grouping():
    b = pipeline.build_bundle(records())
    by_task, docs, doc_index, shots, shot_index = legacy_bundle(records())
    assert dict(b.by_task) == dict(by_task) and dict(b.docs_by_task) == dict(docs)
    assert b.doc_index == doc_index and dict(b.shots_by_task) == dict(shots)
    assert b.shot_index == shot_index
    assert len(b.doc_index) == 2 and len(b.shot_index) == 1


def test_json_string_payloads_are_decoded():
    b = pipeline.build_bundle(records())
    assert all(isinstance(p, dict) for rows in b.by_task.values() for _, p in rows)


@pytest.mark.parametrize("with_manager_deadline", [False, True])
def test_results_match_the_legacy_code_for_every_task(with_manager_deadline):
    recs = records()
    b = pipeline.build_bundle(recs)
    by_task, docs, doc_index, shots, shot_index = legacy_bundle(recs)
    deadlines = {"github:o/r#1": datetime(2026, 10, 2, tzinfo=timezone.utc)} if with_manager_deadline else {}
    for task_id, rows in by_task.items():
        new = pipeline.task_results(task_id, b.by_task[task_id], b, PROFILE, deadlines, NOW)
        old = legacy_results(task_id, rows, docs, doc_index, shots, shot_index, PROFILE, deadlines, NOW)
        assert new == old, task_id


def test_missing_profile_sections_use_the_same_defaults_as_before():
    bare = {"weights": {"code": 1.0}}
    recs = records()
    b = pipeline.build_bundle(recs)
    by_task, docs, doc_index, shots, shot_index = legacy_bundle(recs)
    for task_id, rows in by_task.items():
        assert pipeline.task_results(task_id, rows, b, bare, {}, NOW) == \
            legacy_results(task_id, rows, docs, doc_index, shots, shot_index, bare, {}, NOW)


def test_documents_and_screenshots_reach_their_verifiers_with_the_right_inputs():
    b = pipeline.build_bundle(records())
    r = pipeline.task_results("github:o/r#4", b.by_task["github:o/r#4"], b, PROFILE, {}, NOW)
    assert "d.md" in r["document"][2] and "e.md" in r["document"][2]       # own doc + the shared index
    assert "def" in r["screenshot"][2]
    none = pipeline.task_results("github:o/r#1", b.by_task["github:o/r#1"], b, PROFILE, {}, NOW)
    assert none["document"][2].startswith("([],") and none["screenshot"][2].startswith("([],")


def test_modified_rows_are_scored_but_documents_still_come_from_the_bundle():
    b = pipeline.build_bundle(records())
    rows = list(b.by_task["github:o/r#1"])
    base = pipeline.task_results("github:o/r#1", rows, b, PROFILE, {}, NOW)
    more = pipeline.task_results("github:o/r#1", rows + [("x", {"kind": "review", "state": "APPROVED"})],
                                 b, PROFILE, {}, NOW)
    assert more["code"][0] >= base["code"][0]
    assert more["document"] == base["document"] and more["screenshot"] == base["screenshot"]
    assert [p for _, p in b.by_task["github:o/r#1"]] == [p for _, p in rows]     # bundle not mutated


def test_owner_and_bot_helpers():
    b = pipeline.build_bundle(records())
    assert pipeline.owner_of(b.by_task["github:o/r#1"]) == "gh_a"
    assert pipeline.owner_of([("gh_z", {"kind": "issue"})]) == "gh_z"
    assert pipeline.owner_of([("gh_z", {"kind": "review"})]) is None
    assert pipeline.is_bot_task(b.by_task["github:o/r#3"]) and not pipeline.is_bot_task(b.by_task["github:o/r#1"])