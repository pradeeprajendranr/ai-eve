"""Load a frozen snapshot and re-score tasks through the real pipeline.

Used by the ablation and the gaming study. It reads the snapshot only (never writes), builds the
evidence bundle with scoring.pipeline, and scores with scoring.engine.score_task, so the numbers
come from the same code path as scripts/score_all.py.

The database is read by reflection (no ORM models), and manager deadlines are read with the
project's own get_all_deadlines().
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import MetaData, Table, create_engine, select
from sqlalchemy.exc import NoSuchTableError
from sqlalchemy.orm import Session

from scoring import pipeline


@dataclass
class Snapshot:
    profile: dict
    bundle: pipeline.Bundle
    manager_deadlines: dict
    now: datetime


def load_snapshot(db_path, profile_name: str = "developer", now: datetime = None,
                  deadlines_fn=None, load_profile=None) -> Snapshot:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    if load_profile is None:
        from scoring.engine import load_profile
    if deadlines_fn is None:
        from scoring.task_deadlines import get_all_deadlines as deadlines_fn
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        with engine.connect() as conn:
            evidence = Table("evidence", MetaData(), autoload_with=conn)
            records = [SimpleNamespace(task_id=r.task_id, person_id=r.person_id,
                                       payload=r.payload, timestamp=r.timestamp)
                       for r in conn.execute(select(evidence.c.task_id, evidence.c.person_id,
                                                    evidence.c.payload, evidence.c.timestamp))]
        with Session(engine) as session:
            try:
                deadlines = deadlines_fn(session)
            except NoSuchTableError:                 # a database with no tasks table has no deadlines
                deadlines = {}
    finally:
        engine.dispose()
    return Snapshot(load_profile(profile_name), pipeline.build_bundle(records), deadlines,
                    now or datetime.now(timezone.utc))


def results_for(snapshot: Snapshot, task_id: str, rows=None) -> dict:
    """Verifier results for a task. Pass modified `rows` to re-score altered evidence."""
    rows = rows if rows is not None else snapshot.bundle.by_task[task_id]
    return pipeline.task_results(task_id, rows, snapshot.bundle, snapshot.profile,
                                 snapshot.manager_deadlines, snapshot.now)


def ai_eve_score(snapshot: Snapshot, task_id: str, rows=None, score_task=None):
    if score_task is None:
        from scoring.engine import score_task
    return score_task(results_for(snapshot, task_id, rows), snapshot.profile)["score"]