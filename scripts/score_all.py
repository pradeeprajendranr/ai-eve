"""Score every collected task, then summarize per (pseudonymous) person."""

import json
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select

from db.database import SessionLocal
from db.models import EvidenceRecord
from scoring.engine import load_profile, score_task
from verifiers.aggregate import aggregate_pr, task_timing
from verifiers.code import verify_code
from verifiers.timeliness import verify_timeliness


def owner_of(rows):
    """The task owner: author of the PR row, else of the issue row."""
    for kind in ("pull_request", "issue"):
        for person_id, payload in rows:
            if payload.get("kind") == kind:
                return person_id
    return None


def main() -> None:
    profile = load_profile("developer")
    by_task = defaultdict(list)
    with SessionLocal() as session:
        for row in session.scalars(select(EvidenceRecord)):
            payload = row.payload
            if isinstance(payload, str):
                payload = json.loads(payload)
            by_task[row.task_id].append((row.person_id, payload))

    per_person = defaultdict(list)
    print(f"{'task':34} {'owner':12} {'score':>6} {'conf':>6}  flag")
    for task_id, rows in sorted(by_task.items()):
        payloads = [p for _, p in rows]
        results = {
            "timeliness": verify_timeliness(*task_timing(payloads)),
            "code": verify_code(aggregate_pr(payloads)),
        }
        r = score_task(results, profile)
        owner = owner_of(rows) or "unknown"
        shown = "n/a" if r["score"] is None else f"{r['score']:.2f}"
        flag = "LOW EVIDENCE" if r["low_evidence"] else ""
        print(f"{task_id[:34]:34} {owner[:11]:12} {shown:>6} {r['confidence']:>6.2f}  {flag}")
        if r["score"] is not None and not r["low_evidence"]:
            per_person[owner].append(r["score"])

    print("\nPer-person average (tasks with enough evidence only):")
    for owner, scores in sorted(per_person.items(), key=lambda kv: -len(kv[1])):
        print(f"  {owner[:11]}  tasks={len(scores)}  avg={sum(scores)/len(scores):.2f}")


if __name__ == "__main__":
    main()