"""Score every collected task, save the scores, and summarize per (pseudonymous) person."""

import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select

from db.database import SessionLocal
from db.models import EvidenceRecord
from scoring.engine import load_profile, score_task
from scoring.store import OVERRIDE_VERSION, get_effective_score, save_task_score
from scoring.task_deadlines import get_all_deadlines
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


def main() -> None:
    profile = load_profile("developer")
    settings = profile.get("timeliness", {})
    completion = settings.get("completion", "merged")
    penalty = settings.get("penalty_per_day", 0.1)
    overdue_score = settings.get("overdue_score", 0.3)
    doc_settings = profile.get("document", {})
    shot_settings = profile.get("screenshot", {})
    now = datetime.now(timezone.utc)       # used only to spot overdue, unsubmitted work

    by_task = defaultdict(list)
    docs_by_task = defaultdict(list)       # document evidence, with timestamps for copy checks
    doc_index = []                         # every known document sketch (copy detection)
    shots_by_task = defaultdict(list)      # screenshot evidence
    shot_index = []                        # every known screenshot hash (reuse detection)
    with SessionLocal() as session:
        manager_deadlines = get_all_deadlines(session)
        for row in session.scalars(select(EvidenceRecord)):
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

        per_person = defaultdict(list)
        saved = 0
        print(f"{'task':34} {'owner':12} {'score':>6} {'conf':>6}  flag")
        for task_id, rows in sorted(by_task.items()):
            if task_id.startswith("meeting:"):
                continue
            payloads = [p for _, p in rows]
            if is_bot_task(rows):
                print(f"{task_id[:34]:34} {'bot':12} {'skip':>6}")
                continue

            # A deadline set by a manager in AI-EVE beats one found in GitHub text or labels.
            github_due, completed_at = task_timing(payloads, completion)
            if task_id in manager_deadlines:
                due_at, source = manager_deadlines[task_id].isoformat(), "manager"
            else:
                due_at, source = github_due, github_due_source(payloads) or "manager"

            results = {
                "timeliness": verify_timeliness(
                    due_at, completed_at, penalty_per_day=penalty, now=now,
                    due_source=source, overdue_score=overdue_score),
                "code": verify_code(aggregate_pr(payloads)),
                "document": verify_documents(docs_by_task.get(task_id, []), doc_index, doc_settings),
                "screenshot": verify_screenshots(shots_by_task.get(task_id, []), shot_index, shot_settings),
            }
            r = score_task(results, profile)
            owner = owner_of(rows)

            if owner and save_task_score(session, task_id, owner, r):
                saved += 1
            session.commit()

            eff = get_effective_score(session, task_id)
            overridden = bool(eff and eff["profile_version"] == OVERRIDE_VERSION)
            shown = "n/a" if eff is None else f"{eff['score']:.2f}"
            flag = "OVERRIDDEN" if overridden else ("LOW EVIDENCE" if r["low_evidence"] else "")
            print(f"{task_id[:34]:34} {(owner or 'unknown')[:11]:12} {shown:>6} "
                  f"{r['confidence']:>6.2f}  {flag}")
            if eff and owner and (overridden or not r["low_evidence"]):
                per_person[owner].append(eff["score"])

    print(f"\n{saved} computed scores saved.")
    print("\nPer-person average (tasks with enough evidence, or manager-confirmed):")
    for owner, scores in sorted(per_person.items(), key=lambda kv: -len(kv[1])):
        print(f"  {owner[:11]}  tasks={len(scores)}  avg={sum(scores)/len(scores):.2f}")


if __name__ == "__main__":
    main()