"""AI-EVE REST API: scores, evidence, manager overrides, and privacy rights.

Run from the project root:  python -m uvicorn api.main:app --reload
Keys live in .env as  AIEVE_API_KEYS=key:role:identity,key:role:identity
Roles: employee (own data only), lead (their team's data + overrides; everyone if no teams file),
admin (everything + deletion).
"""

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field
from sqlalchemy import MetaData, Table, delete, or_, select

from api import teams
from api.security import FailureLimiter, key_matches
from db.database import SessionLocal
from scoring import store, task_deadlines

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

ROLES = {"employee", "lead", "admin"}
app = FastAPI(title="AI-EVE", version="0.1")
limiter = FailureLimiter()               # too many wrong keys from one client: refused for a while
log = logging.getLogger("aieve.api")
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass
class Principal:
    role: str
    identity: str   # employee: their person_id; lead/admin: the name written to audit_log


def _load_keys() -> dict:
    """Parse AIEVE_API_KEYS ('key:role:identity,...') on every call, so edits apply."""
    keys = {}
    for item in os.getenv("AIEVE_API_KEYS", "").split(","):
        parts = item.strip().split(":")
        if len(parts) == 3 and parts[1] in ROLES:
            keys[parts[0]] = Principal(parts[1], parts[2])
    return keys


def get_principal(request: Request, api_key: str | None = Security(api_key_header)) -> Principal:
    client = request.client.host if request.client else "unknown"
    if limiter.blocked(client):
        raise HTTPException(429, "Too many wrong keys from this address. Try again in a few minutes.")
    if api_key:
        for key, principal in _load_keys().items():
            if key_matches(key, api_key):
                limiter.record_success(client)
                return principal
        limiter.record_failure(client)                  # a key was presented and it was wrong
        if limiter.blocked(client):
            log.warning("API key lockout for %s after repeated wrong keys", client)
    raise HTTPException(401, "Missing or invalid API key.")


def require(*roles):
    def checker(who: Principal = Depends(get_principal)) -> Principal:
        if who.role not in roles:
            raise HTTPException(403, "Your role is not allowed to do this.")
        return who
    return checker


def get_session():
    with SessionLocal() as session:
        yield session


def _table(session, name):
    return Table(name, MetaData(), autoload_with=session.connection())


def _decode(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _scope(who: Principal):
    """The person IDs this caller may see, or None for no restriction (admins; leads when there
    is no teams file)."""
    return teams.lead_scope(who.identity) if who.role == "lead" else None


def _check_owner(who: Principal, person_id: str):
    """Employees may only see their own data; scoped leads only their team's."""
    if who.role == "employee" and who.identity != person_id:
        raise HTTPException(403, "You can only access your own data.")
    scope = _scope(who)
    if scope is not None and person_id not in scope:
        raise HTTPException(403, "That person is not in your team.")


def _owner_rows(session, task_id=None):
    """(task_id, person_id, id) of the rows that name a task's owner: its PR row, else its issue row.
    These rows are recognised by their id prefix, which the GitHub connector always uses."""
    ev = _table(session, "evidence")
    query = select(ev.c.task_id, ev.c.person_id, ev.c.id).where(
        or_(ev.c.id.like("github:pull:%"), ev.c.id.like("github:issue:%")))
    if task_id is not None:
        query = query.where(ev.c.task_id == task_id)
    return session.execute(query).all()


def _owners(session, task_id=None) -> dict:
    owners = {}
    for prefix in ("github:issue:", "github:pull:"):          # PR rows are read last, so they win
        for task, person, row_id in _owner_rows(session, task_id):
            if row_id.startswith(prefix):
                owners[task] = person
    return owners


def _check_task_scope(session, who: Principal, task_id: str):
    """A scoped lead may only touch tasks owned by their team. Tasks whose owner is unknown are
    refused too (the answer is the same for tasks that do not exist)."""
    scope = _scope(who)
    if scope is None:
        return
    score = store.get_effective_score(session, task_id)
    owner = score["person_id"] if score else _owners(session, task_id).get(task_id)
    if owner is None or owner not in scope:
        raise HTTPException(403, "That task is not in your team.")


def _evidence_dict(r) -> dict:
    d = dict(r)
    d["payload"] = _decode(d.get("payload"))
    d["evidence_type"] = getattr(d.get("evidence_type"), "value", d.get("evidence_type"))
    return d


def _best_per_task(rows) -> list:
    """rows newest first: one row per task, a manager override beating computed rows."""
    best = {}
    for r in rows:
        cur = best.get(r["task_id"])
        if cur is None or (r["profile_version"] == store.OVERRIDE_VERSION
                           and cur["profile_version"] != store.OVERRIDE_VERSION):
            best[r["task_id"]] = r
    return [{**dict(r),
             "overridden": r["profile_version"] == store.OVERRIDE_VERSION,
             "low_evidence": (r["explanation"] or "").startswith("[LOW EVIDENCE]")}
            for r in best.values()]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/me")
def me(who: Principal = Depends(get_principal)):
    """Who the API key belongs to (the dashboard uses this to show the right controls)."""
    return {"role": who.role, "identity": who.identity}


@app.get("/scores")
def list_scores(session=Depends(get_session), who: Principal = Depends(get_principal)):
    """Effective score per task. Employees get their own tasks only; scoped leads their team's."""
    sc = _table(session, "scores")
    query = select(sc).order_by(sc.c.created_at.desc(), sc.c.id.desc())
    if who.role == "employee":
        query = query.where(sc.c.person_id == who.identity)
    tasks = _best_per_task(session.execute(query).mappings().all())
    scope = _scope(who)
    if scope is not None:
        tasks = [t for t in tasks if t["person_id"] in scope]
    return {"count": len(tasks), "tasks": tasks}


@app.get("/score")
def get_score(task_id: str = Query(..., description="e.g. github:pallets/click#3877"),
              session=Depends(get_session), who: Principal = Depends(get_principal)):
    """The effective score for a task: the manager override if any, else the computed one."""
    row = store.get_effective_score(session, task_id)
    if row is None:
        raise HTTPException(404, "No score for this task.")
    _check_owner(who, row["person_id"])
    row["overridden"] = row["profile_version"] == store.OVERRIDE_VERSION
    return row


@app.get("/evidence")
def get_evidence(task_id: str = Query(...), session=Depends(get_session),
                 who: Principal = Depends(get_principal)):
    """The evidence rows behind a task's score, so every number can be traced."""
    score = store.get_effective_score(session, task_id)
    if score is not None:
        _check_owner(who, score["person_id"])
    elif who.role == "employee":
        raise HTTPException(403, "You can only access your own data.")
    else:
        _check_task_scope(session, who, task_id)
    ev = _table(session, "evidence")
    rows = session.execute(
        select(ev).where(ev.c.task_id == task_id).order_by(ev.c.timestamp)).mappings().all()
    if not rows:
        raise HTTPException(404, "No evidence for this task.")
    return [_evidence_dict(r) for r in rows]


@app.get("/people/{person_id}/scores")
def person_scores(person_id: str, session=Depends(get_session),
                  who: Principal = Depends(get_principal)):
    """One effective score per task for a person (overrides win over computed rows)."""
    _check_owner(who, person_id)
    sc = _table(session, "scores")
    rows = session.execute(
        select(sc).where(sc.c.person_id == person_id)
        .order_by(sc.c.created_at.desc(), sc.c.id.desc())).mappings().all()
    if not rows:
        raise HTTPException(404, "No scores for this person.")
    tasks = _best_per_task(rows)
    return {"person_id": person_id, "task_count": len(tasks), "tasks": tasks}


class OverrideRequest(BaseModel):
    task_id: str
    score: float = Field(ge=0, le=1)
    reason: str = Field(min_length=5, max_length=500)


@app.post("/override")
def override(body: OverrideRequest, session=Depends(get_session),
             who: Principal = Depends(require("lead", "admin"))):
    """Leads and admins only. The actor comes from the API key, never from the request."""
    _check_task_scope(session, who, body.task_id)
    try:
        store.override_score(session, body.task_id, body.score, body.reason, who.identity)
    except ValueError as err:
        session.rollback()
        status = 404 if "No computed score" in str(err) else 400
        raise HTTPException(status, str(err))
    row = store.get_effective_score(session, body.task_id)
    row["overridden"] = True
    return row


@app.get("/people/{person_id}/export")
def export_person(person_id: str, session=Depends(get_session),
                  who: Principal = Depends(get_principal)):
    """Right of access: everything stored about one person."""
    _check_owner(who, person_id)
    sc, ev, audit = (_table(session, n) for n in ("scores", "evidence", "audit_log"))
    scores = [dict(r) for r in session.execute(
        select(sc).where(sc.c.person_id == person_id)).mappings()]
    evidence = [_evidence_dict(r) for r in session.execute(
        select(ev).where(ev.c.person_id == person_id)).mappings()]
    if not scores and not evidence:
        raise HTTPException(404, "No data for this person.")
    store._audit(session, audit, who.identity, "export_person", person_id,
                 {"scores": len(scores), "evidence": len(evidence)})
    session.commit()
    return {"person_id": person_id, "scores": scores, "evidence": evidence}


@app.delete("/people/{person_id}")
def delete_person(person_id: str, session=Depends(get_session),
                  who: Principal = Depends(require("admin"))):
    """Right of erasure (admin only). Removes the person's evidence, scores and identity map."""
    counts = {}
    for name in ("evidence", "scores", "person_identity_map", "people"):
        table = _table(session, name)
        if "person_id" in table.c:
            counts[name] = session.execute(
                delete(table).where(table.c.person_id == person_id)).rowcount
    if not any(counts.values()):
        session.rollback()
        raise HTTPException(404, "No data for this person.")
    audit = _table(session, "audit_log")
    store._audit(session, audit, who.identity, "delete_person", person_id, {"deleted": counts})
    session.commit()
    return {"person_id": person_id, "deleted": counts}


class DeadlineRequest(BaseModel):
    task_id: str
    due_at: datetime            # include a timezone, e.g. 2026-11-05T23:59:59+05:30
    reason: str = Field(min_length=3, max_length=500)


@app.get("/tasks")
def list_all_tasks(session=Depends(get_session),
                   who: Principal = Depends(require("lead", "admin"))):
    """Every task with its manager-set deadline (used by the dashboard's deadline form).
    Scoped leads see only their team's tasks."""
    rows = task_deadlines.list_tasks(session)
    scope = _scope(who)
    if scope is not None:
        owners = _owners(session)
        rows = [r for r in rows if owners.get(r["task_id"]) in scope]
    return {"tasks": rows}


@app.get("/deadline")
def read_deadline(task_id: str = Query(...), session=Depends(get_session),
                  who: Principal = Depends(get_principal)):
    """The manager-set deadline. Employees may read it only for tasks they worked on."""
    if who.role == "employee":
        ev = _table(session, "evidence")
        mine = session.execute(select(ev.c.id).where(
            ev.c.task_id == task_id, ev.c.person_id == who.identity).limit(1)).first()
        if mine is None:
            raise HTTPException(403, "You can only access your own data.")
    elif not task_deadlines.task_exists(session, task_id):
        raise HTTPException(404, "Unknown task.")
    else:
        _check_task_scope(session, who, task_id)
    due = task_deadlines.get_deadline(session, task_id)
    return {"task_id": task_id, "due_at": due.isoformat() if due else None}


@app.post("/deadline")
def set_deadline(body: DeadlineRequest, session=Depends(get_session),
                 who: Principal = Depends(require("lead", "admin"))):
    """Leads and admins only. The change, with its reason, is written to the audit log."""
    _check_task_scope(session, who, body.task_id)
    try:
        task_deadlines.set_deadline(session, body.task_id, body.due_at, body.reason, who.identity)
    except ValueError as err:
        session.rollback()
        raise HTTPException(404 if "Unknown task" in str(err) else 400, str(err))
    due = task_deadlines.get_deadline(session, body.task_id)
    return {"task_id": body.task_id, "due_at": due.isoformat() if due else None}


def _people_report(session):
    from scoring import people_report              # imported here so this block is self-contained
    return people_report.build_report(session)


@app.get("/summary/people")
def people_summary(session=Depends(get_session),
                   who: Principal = Depends(require("lead", "admin"))):
    """Everyone's two numbers (work quality and team contribution). Leads and admins only.
    The per-task breakdowns are left out here; ask for one person to see them."""
    scope = _scope(who)
    rows = [{k: v for k, v in p.items() if k not in ("breakdown", "review_breakdown")}
            for p in _people_report(session) if scope is None or p["person_id"] in scope]
    return {"people": rows, "version": "people-v0.1"}


@app.get("/people/{person_id}/summary")
def person_summary(person_id: str, session=Depends(get_session),
                   who: Principal = Depends(get_principal)):
    """One person's two numbers with the breakdown behind each. Employees: only their own."""
    _check_owner(who, person_id)
    for person in _people_report(session):
        if person["person_id"] == person_id:
            return {**person, "version": "people-v0.1"}
    raise HTTPException(404, "No summary for this person.")