"""Build the person-level report from the database (scores and evidence metadata)."""

import json
from collections import defaultdict

from sqlalchemy import MetaData, Table, select
from scoring import engagement, store
from scoring.confidence import is_low_evidence, read_confidence
from scoring.engine import load_profile
from scoring.people import parse_confidence, settings, summarize_people, task_difficulty


def _payload(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def build_report(session, cfg: dict = None) -> list:
    """Every person's summary. `cfg` defaults to the `people` block of the developer profile."""
    if cfg is None:
        cfg = load_profile("developer").get("people", {})
    cfg = settings(cfg)
    conn = session.connection()
    scores = Table("scores", MetaData(), autoload_with=conn)
    evidence = Table("evidence", MetaData(), autoload_with=conn)

    # one effective score per task: a manager override beats the computed one
    effective = {}
    for row in session.execute(
            select(scores).order_by(scores.c.created_at.desc(), scores.c.id.desc())).mappings():
        current = effective.get(row["task_id"])
        if current is None or (row["profile_version"] == store.OVERRIDE_VERSION
                               and current["profile_version"] != store.OVERRIDE_VERSION):
            effective[row["task_id"]] = row

    by_task = defaultdict(list)
    for task_id, person_id, payload in session.execute(
            select(evidence.c.task_id, evidence.c.person_id, evidence.c.payload)):
        by_task[task_id].append((person_id, _payload(payload)))

    scored = []
    for task_id, row in effective.items():
        overridden = row["profile_version"] == store.OVERRIDE_VERSION
        low = is_low_evidence(row)
        scored.append({
            "task_id": task_id, "owner": row["person_id"], "score": float(row["score"]),
            "confidence": read_confidence(row, overridden, parse_confidence),
            "difficulty": task_difficulty([p for _, p in by_task.get(task_id, [])], cfg),
            "counted": overridden or not low,
        })

    reviewed = []
    for task_id, rows in by_task.items():
        pull = next(((pid, p) for pid, p in rows if p.get("kind") == "pull_request"), None)
        if pull is None or pull[1].get("author_is_bot"):
            continue
        reviewed.append({
            "task_id": task_id, "owner": pull[0],
            "difficulty": task_difficulty([p for _, p in rows], cfg),
            "reviews": [{"reviewer": pid, "state": p.get("state"), "body_words": p.get("body_words"),
                         "reviewer_is_bot": p.get("reviewer_is_bot")}
                        for pid, p in rows if p.get("kind") == "review"],
        })
    return engagement.attach(session, summarize_people(scored, reviewed, cfg), cfg)