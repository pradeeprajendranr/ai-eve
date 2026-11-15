"""Engagement signals from conversation and meeting METADATA (experimental, opt-in).

A third block next to work quality and team contribution. It is kept SEPARATE on purpose:
it never changes task scores or the review-based team contribution, and it is not part of
the pre-registered evaluation. Presence in a meeting and the amount of chat are weak
signals of contribution; the output says so and nothing here should be used to rank people.

Inputs are evidence rows already collected with consent (see privacy/consent.py):
  comment            written on someone else's thread (own-thread comments are not counted)
  meeting_attendance minutes attended against minutes planned
  action_item        assigned in a meeting, done or not; credited fully only when a linked
                     GitHub task is closed or merged AND the person took part in that task

Anti-gaming: very short comments earn nothing; several comments in one thread count once in
full plus a little for follow-ups; the discussion index levels off, so volume cannot dominate;
a self-reported "done" counts less than a verified one.
"""

import json
import math
from datetime import datetime, timezone

from sqlalchemy import MetaData, Table, inspect, select

from privacy import consent as consent_store

VERSION = "engagement-v0.1"
SOURCES = ("github_comments", "meeting_import")
KIND_SCOPE = {"comment": "chat_metadata", "meeting_attendance": "meeting_attendance",
              "action_item": "action_items"}
KIND_SOURCE = {"comment": "github_comments", "meeting_attendance": "meeting_import",
               "action_item": "meeting_import"}
NOTE = ("Experimental and not part of the evaluation. Attendance and chat volume are weak "
        "signals of contribution. Do not rank people on them.")

DEFAULTS = {
    "discussion_scale": 8.0,          # discussion points at which the index reaches about 63%
    "min_discussion_threads": 3,      # threads helped before an index is shown
    "substantive_words": 25,          # words for full credit
    "min_comment_words": 3,           # shorter comments earn nothing
    "question_factor": 0.7,           # asking is not helping, but is not worthless
    "fast_reply_minutes": 1440,       # replies within a day count fully
    "slow_reply_factor": 0.8,
    "followup_weight": 0.2,           # extra comments in the same thread
    "max_followups": 2,
    "min_meetings": 3,
    "min_action_items": 3,
    "self_reported_done_factor": 0.6,
    "late_done_factor": 0.7,
}


def settings(user_cfg=None) -> dict:
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in (user_cfg or {}).items() if k in DEFAULTS})
    return cfg


def _clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------- pure calculations

def comment_weight(payload: dict, cfg: dict) -> float:
    """Value of one comment on someone else's thread (0 when it is too short to count)."""
    words = payload.get("words") or 0
    if words < cfg["min_comment_words"]:
        return 0.0
    weight = 0.3 + 0.7 * _clamp(words / cfg["substantive_words"])
    if payload.get("has_question"):
        weight *= cfg["question_factor"]
    minutes = payload.get("response_minutes")
    if minutes is not None and minutes > cfg["fast_reply_minutes"]:
        weight *= cfg["slow_reply_factor"]
    return weight


def discussion(comments: list, cfg: dict) -> dict:
    """comments: [(task_id, payload)] written by one person."""
    by_thread = {}
    for task_id, payload in comments:
        if payload.get("to_other"):
            w = comment_weight(payload, cfg)
            if w > 0:
                by_thread.setdefault(task_id, []).append(w)
    points = 0.0
    for weights in by_thread.values():
        weights.sort(reverse=True)
        points += weights[0] + cfg["followup_weight"] * sum(weights[1:1 + cfg["max_followups"]])
    threads = len(by_thread)
    enough = threads >= cfg["min_discussion_threads"]
    return {
        "discussion_points": round(points, 2),
        "threads_helped": threads,
        "discussion_index": round(1 - math.exp(-points / cfg["discussion_scale"]), 3)
        if enough else None,
        "discussion_status": "ok" if enough else
        f"not enough evidence ({threads} of {cfg['min_discussion_threads']} threads needed)",
    }


def attendance(rows: list, cfg: dict) -> dict:
    """rows: [payload] of meeting_attendance."""
    rates = [_clamp(float(p.get("rate", 0.0))) for p in rows]
    enough = len(rates) >= cfg["min_meetings"]
    return {
        "meetings_counted": len(rates),
        "attendance_rate": round(sum(rates) / len(rates), 3) if enough else None,
        "attendance_status": "ok" if enough else
        f"not enough evidence ({len(rates)} of {cfg['min_meetings']} meetings needed)",
    }


def action_items(rows: list, verified_ids: set, cfg: dict) -> dict:
    """rows: [payload] of action_item. verified_ids: action ids whose linked task is verified."""
    credit, done, verified = 0.0, 0, 0
    for p in rows:
        if not p.get("done"):
            continue
        done += 1
        is_verified = p.get("action_id") in verified_ids
        verified += is_verified
        value = 1.0 if is_verified else cfg["self_reported_done_factor"]
        if p.get("on_time") is False:
            value *= cfg["late_done_factor"]
        credit += value
    n = len(rows)
    enough = n >= cfg["min_action_items"]
    return {
        "action_items": n, "action_items_done": done, "action_items_verified": verified,
        "action_item_rate": round(credit / n, 3) if enough and n else None,
        "action_status": "ok" if enough else
        f"not enough evidence ({n} of {cfg['min_action_items']} action items needed)",
    }


def summarize_person(comments, attendance_rows, action_rows, verified_ids, cfg) -> dict:
    out = {"version": VERSION, "note": NOTE}
    out.update(discussion(comments, cfg))
    out.update(attendance(attendance_rows, cfg))
    out.update(action_items(action_rows, verified_ids, cfg))
    return out


# ------------------------------------------------------------------ database wiring

def _payload(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def _blank_summary(person_id: str, cfg: dict) -> dict:
    return {"person_id": person_id, "tasks_counted": 0, "tasks_total": 0, "work_quality": None,
            "work_interval": None,
            "work_status": f"not enough evidence (0 of {cfg.get('min_tasks', 3)} scored tasks needed)",
            "prs_reviewed": 0, "reviews_given": 0, "review_points": 0.0,
            "team_contribution": None,
            "team_status": f"not enough evidence (0 of {cfg.get('min_reviewed_prs', 3)} reviewed PRs needed)",
            "breakdown": [], "review_breakdown": []}


def attach(session, summaries: list, cfg: dict = None) -> list:
    """Add an `engagement` block to every person summary when consented data exists.

    Returns `summaries` untouched (the same list) when there is nothing to add, so adding
    this to the report changes nothing for databases without conversation or meeting data.
    Fails closed: without a consent table, or without active consent for a source and scope,
    that person's rows are ignored.
    """
    conn = session.connection()
    inspector = inspect(conn)
    if not inspector.has_table("evidence"):
        return summaries
    evidence = Table("evidence", MetaData(), autoload_with=conn)
    if not {"task_id", "person_id", "payload", "source"} <= set(evidence.c.keys()):
        return summaries                                  # an older or partial database
    rows = session.execute(select(evidence.c.task_id, evidence.c.person_id, evidence.c.payload)
                           .where(evidence.c.source.in_(SOURCES))).all()
    if not rows:
        return summaries

    allowed_cache = {}

    def allowed(person_id, kind):
        key = (person_id, kind)
        if key not in allowed_cache:
            allowed_cache[key] = (inspector.has_table("consent") and consent_store.has_consent(
                session, person_id, KIND_SOURCE[kind], KIND_SCOPE[kind]))
        return allowed_cache[key]

    comments, attend, actions = {}, {}, {}
    for task_id, person_id, raw in rows:
        payload = _payload(raw)
        kind = payload.get("kind")
        if kind not in KIND_SCOPE or not allowed(person_id, kind):
            continue
        if kind == "comment":
            comments.setdefault(person_id, []).append((task_id, payload))
        elif kind == "meeting_attendance":
            attend.setdefault(person_id, []).append(payload)
        else:
            actions.setdefault(person_id, []).append(payload)
    people = set(comments) | set(attend) | set(actions)
    if not people:
        return summaries

    # Which action items are backed by a closed or merged task the person took part in?
    linked = {p["linked_task"] for rows_ in actions.values() for p in rows_ if p.get("linked_task")}
    done_tasks, involved = set(), set()
    if linked:
        for task_id, person_id, raw in session.execute(
                select(evidence.c.task_id, evidence.c.person_id, evidence.c.payload)
                .where(evidence.c.task_id.in_(sorted(linked)))):
            p = _payload(raw)
            involved.add((task_id, person_id))
            if (p.get("kind") == "issue" and p.get("state") == "closed") or \
                    (p.get("kind") == "merge_status" and p.get("merged")):
                done_tasks.add(task_id)

    cfg_e = settings(cfg)
    known = {s["person_id"] for s in summaries}
    result = [dict(s) for s in summaries]
    result += [_blank_summary(pid, cfg or {}) for pid in sorted(people - known)]
    for s in result:
        pid = s["person_id"]
        verified = {p["action_id"] for p in actions.get(pid, [])
                    if p.get("linked_task") in done_tasks and (p["linked_task"], pid) in involved}
        s["engagement"] = summarize_person(comments.get(pid, []), attend.get(pid, []),
                                           actions.get(pid, []), verified, cfg_e)
    return result