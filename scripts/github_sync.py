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
from connectors.github_connector import iter_repo_evidence
from privacy.pseudonyms import is_salted
from privacy.scheme import SchemeMismatch, check_scheme


def save_collection(tasks: list[dict], evidence: list, session) -> int:
    """Persist tasks, pseudonymous people, and evidence; return evidence count."""
    # One row per task (a dict keyed by id removes duplicates)
    for task_data in {t["task_id"]: t for t in tasks}.values():
        session.merge(Task(task_id=task_data["task_id"], title=task_data["title"]))

    # One row per person, written before the evidence that points to them
    for person_id in {item.person_id for item in evidence}:
        session.merge(Person(person_id=person_id))
    session.flush()

    for item in evidence:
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
    """Collect one repository in small batches and save each batch immediately."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", help="Public GitHub repository, for example owner/name")
    parser.add_argument("--limit", type=int, default=20,
                        help="Max recent issues and max recent PRs to read (default 20)")
    args = parser.parse_args()

    total_tasks = total_evidence = 0
    with SessionLocal() as session:
        try:
            check_scheme(session)                       # never mix pseudonym schemes in one database
        except SchemeMismatch as err:
            raise SystemExit(f"STOP: {err}")
        if not is_salted():
            print("WARNING: AIEVE_PSEUDONYM_SALT is not set. Person IDs are plain hashes of usernames "
                  "and can be reversed by guessing usernames. See the privacy notes before sharing any data.")
        for tasks, evidence in iter_repo_evidence(args.repo, limit=args.limit):
            save_collection(tasks, evidence, session)   # saved now, so Ctrl+C keeps progress
            total_tasks += len(tasks)
            total_evidence += len(evidence)
            print(f"  saved so far: {total_tasks} tasks, {total_evidence} evidence", flush=True)
    print(f"Done: {total_tasks} tasks and {total_evidence} evidence records for {args.repo}.")


if __name__ == "__main__":
    main()