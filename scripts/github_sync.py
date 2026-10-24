"""Sync one public GitHub repository's normalized evidence into the database."""

import argparse
import sys
from pathlib import Path

# Make project packages importable when launched as `python scripts\github_sync.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from db.models import EvidenceRecord, Person, Task
from connectors.github_connector import collect_repo_evidence


def save_collection(tasks: list[dict], evidence: list, session) -> int:
    """Persist tasks, pseudonymous people, and evidence; return evidence count."""
    for task_data in tasks:
        session.merge(Task(task_id=task_data["task_id"], title=task_data["title"]))

    for item in evidence:
        session.merge(Person(person_id=item.person_id))
        session.merge(
            EvidenceRecord(
                id=item.id,
                person_id=item.person_id,
                task_id=item.task_id,
                evidence_type=item.evidence_type,
                source=item.source,
                timestamp=item.timestamp,
                payload=item.payload,
                verification=item.verification,
                confidence=item.confidence,
                explanation=item.explanation,
            )
        )
    session.commit()
    return len(evidence)


def main() -> None:
    """Collect one repository and save its tasks and evidence to SQLite."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", help="Public GitHub repository, for example owner/name")
    args = parser.parse_args()

    tasks, evidence = collect_repo_evidence(args.repo)
    with SessionLocal() as session:
        count = save_collection(tasks, evidence, session)
    print(f"Saved {len(tasks)} tasks and {count} evidence records for {args.repo}.")


if __name__ == "__main__":
    main()
