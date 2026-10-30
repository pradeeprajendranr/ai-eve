"""Manager-set deadlines, stored in tasks.deadline with every change audited.

A deadline set here beats deadlines found in GitHub labels or issue text,
because those can be edited by anyone who can edit the issue.
"""

from datetime import datetime, timezone

from sqlalchemy import DateTime, MetaData, Table, select, update

from scoring import store


def _tasks(session):
    return Table("tasks", MetaData(), autoload_with=session.connection())


def _to_utc(value):
    """A database value or ISO string -> timezone-aware UTC datetime (or None)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:                       # stored naive = UTC
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def task_exists(session, task_id: str) -> bool:
    t = _tasks(session)
    return session.execute(select(t.c.task_id).where(t.c.task_id == task_id)).first() is not None


def get_deadline(session, task_id: str):
    t = _tasks(session)
    row = session.execute(select(t.c.deadline).where(t.c.task_id == task_id)).first()
    return _to_utc(row[0]) if row else None


def get_all_deadlines(session) -> dict:
    """{task_id: aware UTC datetime} for every task that has a manager-set deadline."""
    t = _tasks(session)
    rows = session.execute(select(t.c.task_id, t.c.deadline)).all()
    return {r[0]: _to_utc(r[1]) for r in rows if r[1] is not None}


def list_tasks(session) -> list:
    t = _tasks(session)
    rows = session.execute(select(t.c.task_id, t.c.title, t.c.deadline).order_by(t.c.task_id)).all()
    return [{"task_id": r[0], "title": r[1],
             "due_at": _to_utc(r[2]).isoformat() if r[2] is not None else None} for r in rows]


def set_deadline(session, task_id: str, due_at: datetime, reason: str, actor: str):
    """Set or move a task's deadline. Needs an actor and a written reason; the old and
    new values are written to audit_log in the same commit."""
    if not actor or not actor.strip():
        raise ValueError("An actor (who is setting the deadline) is required.")
    if not reason or not reason.strip():
        raise ValueError("A written reason is required to set or move a deadline.")
    t = _tasks(session)
    row = session.execute(select(t.c.deadline).where(t.c.task_id == task_id)).first()
    if row is None:
        raise ValueError(f"Unknown task {task_id}.")
    old = _to_utc(row[0])
    new = _to_utc(due_at)
    value = new.replace(tzinfo=None) if isinstance(t.c.deadline.type, DateTime) else new.isoformat()
    session.execute(update(t).where(t.c.task_id == task_id).values(deadline=value))
    _, audit = store._tables(session)
    store._audit(session, audit, actor, "set_deadline", task_id, {
        "old": old.isoformat() if old else None, "new": new.isoformat(), "reason": reason})
    session.commit()