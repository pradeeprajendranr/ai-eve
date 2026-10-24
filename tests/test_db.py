from datetime import datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from db.models import Base, EvidenceRecord, Person, Task
from schema.evidence import EvidenceType


def test_task_and_evidence_round_trip_in_memory():
    """Create an in-memory schema, persist a task and evidence, then read them back."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        task = Task(task_id="task-1", title="Build database layer")
        person = Person(person_id="person-abc123")
        evidence = EvidenceRecord(
            id="evidence-1",
            person=person,
            task=task,
            evidence_type=EvidenceType.CODE,
            source="github",
            timestamp=datetime(2026, 10, 23, 10, 0),
            payload={"pull_request": 42},
        )
        session.add_all([task, person, evidence])
        session.commit()

        saved_task = session.scalar(select(Task).where(Task.task_id == "task-1"))
        saved_evidence = session.scalar(select(EvidenceRecord).where(EvidenceRecord.id == "evidence-1"))

        assert saved_task is not None
        assert saved_task.title == "Build database layer"
        assert saved_evidence is not None
        assert saved_evidence.person_id == "person-abc123"
        assert saved_evidence.task_id == "task-1"
        assert saved_evidence.evidence_type is EvidenceType.CODE
        assert saved_evidence.payload == {"pull_request": 42}
