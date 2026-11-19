"""The per-task scoring pipeline, shared by scripts/score_all.py and the evaluation.

This is a straight extraction of the logic that used to live inside scripts/score_all.py,
with no behaviour change: group evidence by task, run each verifier, return the results that
score_task() combines. Keeping it here lets the evaluation (ablation, gaming study) re-score
evidence through exactly the same code path, instead of a copy that could drift.

Nothing in this module touches the database. Callers load the evidence rows and the manager
deadlines and pass them in.
"""

import json
from collections import defaultdict
from dataclasses import dataclass, field

from verifiers.aggregate import aggregate_pr, github_due_source, task_timing
from verifiers.code import verify_code
from verifiers.document import verify_documents
from verifiers.screenshot import verify_screenshots
from verifiers.timeliness import verify_timeliness


def owner_of(rows):
    """The task owner: author of the PR row, else of the issue row."""
    for kind in ("pull_request", "issue"):
        for person_id, payload in rows:
            if payload.get("kind") == kind:
                return person_id
    return None


def is_bot_task(rows):
    return any(p.get("author_is_bot") for _, p in rows
               if p.get("kind") in ("pull_request", "issue"))


@dataclass
class Bundle:
    """All evidence grouped the way the verifiers need it."""
    by_task: dict = field(default_factory=lambda: defaultdict(list))
    docs_by_task: dict = field(default_factory=lambda: defaultdict(list))   # with timestamps (copy checks)
    doc_index: list = field(default_factory=list)       # every known document sketch (copy detection)
    shots_by_task: dict = field(default_factory=lambda: defaultdict(list))  # screenshot evidence
    shot_index: list = field(default_factory=list)      # every known screenshot hash (reuse detection)


def build_bundle(records) -> Bundle:
    """Group evidence rows. `records` yields objects with task_id, person_id, payload and
    timestamp (ORM EvidenceRecord rows, or any look-alike)."""
    bundle = Bundle()
    for row in records:
        payload = row.payload
        if isinstance(payload, str):
            payload = json.loads(payload)
        bundle.by_task[row.task_id].append((row.person_id, payload))
        if payload.get("kind") == "document":
            bundle.docs_by_task[row.task_id].append(
                {"person_id": row.person_id, "timestamp": row.timestamp, "payload": payload})
            bundle.doc_index.append({"task_id": row.task_id, "person_id": row.person_id,
                                     "path": payload.get("path"), "timestamp": row.timestamp,
                                     "sha256": payload.get("sha256"), "minhash": payload.get("minhash")})
        if payload.get("kind") == "screenshot":
            bundle.shots_by_task[row.task_id].append(
                {"task_id": row.task_id, "person_id": row.person_id,
                 "timestamp": row.timestamp, "payload": payload})
            bundle.shot_index.append({"task_id": row.task_id, "person_id": row.person_id,
                                      "timestamp": row.timestamp, "sha256": payload.get("sha256"),
                                      "dhash": payload.get("dhash")})
    return bundle


def task_results(task_id, rows, bundle, profile, manager_deadlines, now) -> dict:
    """Run every verifier for one task. Returns {evidence type: (verification, confidence, note)}.

    `rows` is the task's [(person_id, payload)] list. It may differ from bundle.by_task[task_id]
    (the evaluation passes modified rows); documents and screenshots still come from the bundle.
    """
    settings = profile.get("timeliness", {})
    completion = settings.get("completion", "merged")
    penalty = settings.get("penalty_per_day", 0.1)
    overdue_score = settings.get("overdue_score", 0.3)
    doc_settings = profile.get("document", {})
    shot_settings = profile.get("screenshot", {})

    payloads = [p for _, p in rows]
    # A deadline set by a manager in AI-EVE beats one found in GitHub text or labels.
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
        "document": verify_documents(bundle.docs_by_task.get(task_id, []), bundle.doc_index, doc_settings),
        "screenshot": verify_screenshots(bundle.shots_by_task.get(task_id, []), bundle.shot_index, shot_settings),
    }