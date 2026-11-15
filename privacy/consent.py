"""Consent records for conversation and meeting metadata (opt-in).

Rules this module enforces:
  * Nothing about chats or meetings is collected for a person unless an ACTIVE consent
    exists for that person, that source and that scope.
  * Consent is time-bound: activity from BEFORE consent was granted, or AFTER it was
    revoked, is not collectable (has_consent(..., at=<when it happened>)).
  * Granting and revoking are written to the audit log. Withdrawing consent can also
    delete what was already collected (delete_collected; a dry run by default).

Person ids here are the salted pseudonyms, never usernames.
"""

import json
from datetime import datetime, timezone

from sqlalchemy import JSON, MetaData, Table, and_, delete, insert, or_, select, update

SOURCES = ("github_comments", "github_discussions", "meeting_import", "slack_export")
SCOPES = ("chat_metadata", "meeting_attendance", "action_items")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)      # naive UTC, like the rest


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _tables(session, with_evidence: bool = False):
    """Reflect the tables needed. The evidence table is only read when asked for, so the
    consent checks work even before any evidence exists."""
    conn, md = session.connection(), MetaData()
    consent = Table("consent", md, autoload_with=conn)
    audit = Table("audit_log", md, autoload_with=conn)
    if with_evidence:
        return consent, audit, Table("evidence", md, autoload_with=conn)
    return consent, audit, None


def _audit(session, audit, actor, action, target, details):
    value = details if isinstance(audit.c.details.type, JSON) else json.dumps(details)
    session.execute(insert(audit).values(
        actor=actor, action=action, target=target, timestamp=_now(), details=value))


def _check(source: str, scope: str | None = None) -> None:
    if source not in SOURCES:
        raise ValueError(f"Unknown source {source!r}. Allowed: {', '.join(SOURCES)}")
    if scope is not None and scope not in SCOPES:
        raise ValueError(f"Unknown scope {scope!r}. Allowed: {', '.join(SCOPES)}")


def grant(session, person_id: str, source: str, scope: str, actor: str,
          now: datetime | None = None) -> int:
    """Record consent. Idempotent: if an active consent already exists, return its id."""
    _check(source, scope)
    if not person_id:
        raise ValueError("person_id is required")
    consent, audit, _ = _tables(session)
    existing = session.execute(select(consent.c.id).where(
        consent.c.person_id == person_id, consent.c.source == source,
        consent.c.scope == scope, consent.c.revoked_at.is_(None))).first()
    if existing:
        return existing[0]
    when = _naive_utc(now) if now else _now()
    result = session.execute(insert(consent).values(
        person_id=person_id, source=source, scope=scope, granted_at=when,
        revoked_at=None, granted_by=actor))
    _audit(session, audit, actor, "consent.grant", person_id,
           {"source": source, "scope": scope, "effective_from": when.isoformat()})
    return result.inserted_primary_key[0]


def revoke(session, person_id: str, source: str, scope: str | None = None,
           actor: str = "system", now: datetime | None = None) -> int:
    """Withdraw consent for a source (all scopes, or just one). Returns how many were revoked."""
    _check(source, scope)
    consent, audit, _ = _tables(session)
    when = _naive_utc(now) if now else _now()
    conditions = [consent.c.person_id == person_id, consent.c.source == source,
                  consent.c.revoked_at.is_(None)]
    if scope is not None:
        conditions.append(consent.c.scope == scope)
    count = session.execute(update(consent).where(*conditions)
                            .values(revoked_at=when)).rowcount
    if count:
        _audit(session, audit, actor, "consent.revoke", person_id,
               {"source": source, "scope": scope or "all", "revoked": count})
    return count


def has_consent(session, person_id: str, source: str, scope: str,
                at: datetime | None = None) -> bool:
    """True when consent was active at time `at` (default: now)."""
    _check(source, scope)
    consent, _, _ = _tables(session)
    moment = _naive_utc(at) if at else _now()
    row = session.execute(select(consent.c.id).where(
        consent.c.person_id == person_id, consent.c.source == source,
        consent.c.scope == scope, consent.c.granted_at <= moment,
        or_(consent.c.revoked_at.is_(None), consent.c.revoked_at > moment))).first()
    return row is not None


def list_consents(session, person_id: str | None = None, active_only: bool = False):
    """Consent records as dicts, newest first."""
    consent, _, _ = _tables(session)
    query = select(consent).order_by(consent.c.id.desc())
    if person_id:
        query = query.where(consent.c.person_id == person_id)
    if active_only:
        query = query.where(consent.c.revoked_at.is_(None))
    return [dict(r) for r in session.execute(query).mappings()]


def delete_collected(session, person_id: str, source: str, apply: bool = False,
                     actor: str = "system") -> dict:
    """Delete evidence a person's withdrawn consent covered (everything stored from `source`).

    Dry run by default: it only counts. Refuses while an active consent for this source
    still exists, so it can never remove data the person has agreed to share.
    """
    _check(source)
    consent, audit, evidence = _tables(session, with_evidence=True)
    active = session.execute(select(consent.c.id).where(
        consent.c.person_id == person_id, consent.c.source == source,
        consent.c.revoked_at.is_(None))).first()
    if active:
        raise ValueError("Consent for this source is still active. Revoke it first.")
    where = and_(evidence.c.person_id == person_id, evidence.c.source == source)
    count = len(session.execute(select(evidence.c.id).where(where)).all())
    if apply and count:
        session.execute(delete(evidence).where(where))
        _audit(session, audit, actor, "consent.delete_collected", person_id,
               {"source": source, "deleted": count})
    return {"person_id": person_id, "source": source, "evidence": count,
            "applied": bool(apply)}