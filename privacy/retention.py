"""Data retention: remove evidence older than a cutoff, and what only existed because of it.

Removed together: old evidence rows; a task's scores, manager overrides and the task itself once
ALL of its evidence has expired; people who no longer have any evidence or scores (and their
identity-map rows). NOT removed: the audit log, which is the accountability record and has its own,
longer retention. A dry run (the default) only reports what would go.
"""

from datetime import datetime

from sqlalchemy import MetaData, Table, delete, inspect, or_, select

from scoring import store


def _chunks(items, size: int = 500):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def purge(session, cutoff: datetime, apply: bool = False, actor: str = "system") -> dict:
    """Delete (apply=True) or just count (apply=False) everything past the cutoff.
    `cutoff` is a naive UTC datetime: evidence whose timestamp is earlier is expired.
    Evidence with no timestamp is never expired."""
    conn, metadata = session.connection(), MetaData()
    evidence = Table("evidence", metadata, autoload_with=conn)
    tasks = Table("tasks", metadata, autoload_with=conn)
    scores = Table("scores", metadata, autoload_with=conn)
    people = Table("people", metadata, autoload_with=conn)
    audit = Table("audit_log", metadata, autoload_with=conn)
    identity = (Table("person_identity_map", metadata, autoload_with=conn)
                if inspect(conn).has_table("person_identity_map") else None)

    expired = session.execute(select(evidence.c.task_id, evidence.c.person_id)
                              .where(evidence.c.timestamp < cutoff)).all()
    live = session.execute(select(evidence.c.task_id, evidence.c.person_id).where(
        or_(evidence.c.timestamp >= cutoff, evidence.c.timestamp.is_(None)))).all()
    gone_tasks = {r[0] for r in expired} - {r[0] for r in live}

    kept_scores = {r[0] for r in session.execute(
        select(scores.c.person_id).where(scores.c.task_id.not_in(gone_tasks) if gone_tasks else True))}
    gone_people = {r[1] for r in expired} - {r[1] for r in live} - kept_scores

    score_rows = 0
    for chunk in _chunks(gone_tasks):
        score_rows += len(session.execute(select(scores.c.id).where(scores.c.task_id.in_(chunk))).all())
    counts = {"evidence": len(expired), "tasks": len(gone_tasks), "scores": score_rows,
              "people": len(gone_people), "cutoff": cutoff.isoformat(), "applied": apply}
    if not apply:
        return counts

    session.execute(delete(evidence).where(evidence.c.timestamp < cutoff))
    for chunk in _chunks(gone_tasks):
        session.execute(delete(scores).where(scores.c.task_id.in_(chunk)))
        session.execute(delete(tasks).where(tasks.c.task_id.in_(chunk)))
    for chunk in _chunks(gone_people):
        session.execute(delete(people).where(people.c.person_id.in_(chunk)))
        if identity is not None and "person_id" in identity.c:
            session.execute(delete(identity).where(identity.c.person_id.in_(chunk)))
    store._audit(session, audit, actor, "retention_purge", "all", counts)
    session.commit()
    return counts



def purge_audit(session, cutoff: datetime, apply: bool = False, actor: str = "system") -> dict:
    """The audit log's own, longer retention. Removes audit rows older than the cutoff, EXCEPT the
    latest pseudonym-scheme record (the guard needs it). Dry run by default.
    Note: reasons typed into overrides and deadline changes are free text; keep them free of names."""
    conn, metadata = session.connection(), MetaData()
    audit = Table("audit_log", metadata, autoload_with=conn)
    latest_scheme = session.execute(select(audit.c.id).where(audit.c.action == "pseudonym_scheme")
                                    .order_by(audit.c.id.desc()).limit(1)).scalar()
    condition = audit.c.timestamp < cutoff
    if latest_scheme is not None:
        condition = condition & (audit.c.id != latest_scheme)
    expired = session.execute(select(audit.c.id).where(condition)).all()
    counts = {"audit_rows": len(expired), "cutoff": cutoff.isoformat(), "applied": apply}
    if not apply or not expired:
        return counts
    for chunk in _chunks([r[0] for r in expired]):
        session.execute(delete(audit).where(audit.c.id.in_(chunk)))
    store._audit(session, audit, actor, "audit_purge", "all", counts)   # the purge itself is logged
    session.commit()
    return counts