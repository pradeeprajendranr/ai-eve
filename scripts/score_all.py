"""Score every collected task, save the scores, and summarize per (pseudonymous) person."""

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
from scoring import pipeline
from scoring.engine import load_profile, score_task
from scoring.pipeline import is_bot_task, owner_of          # noqa: F401  (kept importable from here)
from scoring.store import OVERRIDE_VERSION, get_effective_score, save_task_score
from scoring.task_deadlines import get_all_deadlines


def main() -> None:
    profile = load_profile("developer")
    now = datetime.now(timezone.utc)       # used only to spot overdue, unsubmitted work

    with SessionLocal() as session:
        manager_deadlines = get_all_deadlines(session)
        bundle = pipeline.build_bundle(session.scalars(select(EvidenceRecord)))
        by_task = bundle.by_task

        per_person = defaultdict(list)
        saved = 0
        print(f"{'task':34} {'owner':12} {'score':>6} {'conf':>6}  flag")
        for task_id, rows in sorted(by_task.items()):
            if task_id.startswith("meeting:"):
                continue
            if is_bot_task(rows):
                print(f"{task_id[:34]:34} {'bot':12} {'skip':>6}")
                continue

            results = pipeline.task_results(task_id, rows, bundle, profile, manager_deadlines, now)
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