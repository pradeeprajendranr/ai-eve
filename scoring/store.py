"""Save computed scores and manager overrides, with an audit trail.

Reads the real table layout (reflection), so it matches db/models.py.
A manager override is its own row; the computed score is never overwritten.
"""

import json
from datetime import datetime, timezone

from sqlalchemy import JSON, MetaData, Table, delete, insert, select, update

OVERRIDE_VERSION = "manager-override"


def _tables(session):
    conn = session.connection()
    md = MetaData()
    return (Table("scores", md, autoload_with=conn),
            Table("audit_log", md, autoload_with=conn))


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)  # SQLite stores naive UTC


def _audit(session, audit, actor, action, target, details):
    """Append one audit row. `details` is stored as JSON (or JSON text)."""
    value = details if isinstance(audit.c.details.type, JSON) else json.dumps(details)
    session.execute(insert(audit).values(
        actor=actor, action=action, target=target, timestamp=_now(), details=value))


def save_task_score(session, task_id: str, person_id: str, result: dict) -> bool:
    """Store one computed score, replacing the previous computed row for the same
    task and profile version. Returns False when there is no score to store."""
    scores, _ = _tables(session)
    # Always clear the old computed row first, so a task that has become a gap
    # (for example an open PR) does not keep a stale score. Overrides are untouched.
    session.execute(delete(scores).where(
        scores.c.task_id == task_id,
        scores.c.profile_version == result["profile_version"]))
    if result["score"] is None:
        return False
    explanation = result["explanation"]
    if result["low_evidence"]:
        explanation = "[LOW EVIDENCE] " + explanation
    values = dict(
        task_id=task_id, person_id=person_id, score=result["score"],
        explanation=explanation, profile_version=result["profile_version"],
        created_at=_now())
    # Real columns, present once the "scores confidence" migration has run. An older database
    # does not have them yet, and then only the explanation text is stored, as before.
    if "confidence" in scores.c:
        values["confidence"] = result.get("confidence")
    if "low_evidence" in scores.c:
        values["low_evidence"] = bool(result["low_evidence"])
    session.execute(insert(scores).values(**values))
    # A manager override belongs to the task's owner. Keep it linked if the owner's ID changes
    # (for example after the pseudonym rebuild), so the person still sees their confirmed score.
    session.execute(update(scores).where(
        scores.c.task_id == task_id, scores.c.profile_version == OVERRIDE_VERSION,
        scores.c.person_id != person_id).values(person_id=person_id))
    return True


def get_effective_score(session, task_id: str):
    """The manager override if one exists, else the latest computed score."""
    scores, _ = _tables(session)
    rows = session.execute(
        select(scores).where(scores.c.task_id == task_id)
        .order_by(scores.c.created_at.desc(), scores.c.id.desc())).mappings().all()
    for row in rows:
        if row["profile_version"] == OVERRIDE_VERSION:
            return dict(row)
    return dict(rows[0]) if rows else None


def override_score(session, task_id: str, new_score: float, reason: str, actor: str):
    """Record a manager's override. Needs a reason and an existing computed score.
    The score row and the audit entry are committed together."""
    if not actor or not actor.strip():
        raise ValueError("An actor (who is overriding) is required.")
    if not reason or not reason.strip():
        raise ValueError("A written reason is required for an override.")
    if not 0.0 <= new_score <= 1.0:
        raise ValueError("Score must be between 0 and 1.")

    scores, audit = _tables(session)
    computed = session.execute(
        select(scores).where(scores.c.task_id == task_id,
                             scores.c.profile_version != OVERRIDE_VERSION)
        .order_by(scores.c.created_at.desc(), scores.c.id.desc())
    ).mappings().first()
    if computed is None:
        raise ValueError(f"No computed score exists for {task_id}.")

    previous = get_effective_score(session, task_id)        # what the manager saw
    session.execute(delete(scores).where(
        scores.c.task_id == task_id, scores.c.profile_version == OVERRIDE_VERSION))
    session.execute(insert(scores).values(
        task_id=task_id, person_id=computed["person_id"], score=new_score,
        explanation=(f"Manager override by {actor}: {reason}. "
                     f"Computed score was {computed['score']:.2f}."),
        profile_version=OVERRIDE_VERSION, created_at=_now()))
    _audit(session, audit, actor, "override_score", task_id, {
        "old_score": previous["score"], "new_score": new_score,
        "computed_score": computed["score"], "reason": reason})
    session.commit()