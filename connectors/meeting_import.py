"""Import meeting attendance and action items from two simple CSV files (opt-in).

Works with any meeting tool, free or paid, because it reads files you export or type up.

attendance.csv  columns: meeting_id, date, planned_minutes, username, minutes_attended
actions.csv     columns: meeting_id, action_id, username, assigned_date, due_date, done_date,
                         github_task        (due_date, done_date and github_task may be blank;
                                             github_task looks like owner/repo#12)
Dates are YYYY-MM-DD. Files are read as UTF-8 (a BOM from Excel is fine).

Privacy: usernames are turned into salted pseudonyms immediately and never stored. A row is
imported only if that person had active consent for this source and scope on the meeting date.
Rows that fail validation are reported with their line number and skipped. Nothing is scored here.
"""

import csv
import io
import re
from datetime import date, datetime, timezone

from privacy.pseudonyms import person_id_for_username
from schema.evidence import Evidence, EvidenceType

SOURCE = "meeting_import"
SCOPE_ATTENDANCE = "meeting_attendance"
SCOPE_ACTIONS = "action_items"
ATTENDANCE_COLUMNS = ("meeting_id", "date", "planned_minutes", "username", "minutes_attended")
ACTION_COLUMNS = ("meeting_id", "action_id", "username", "assigned_date", "due_date",
                  "done_date", "github_task")
MAX_PLANNED_MINUTES = 600
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TASK_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")


def new_stats() -> dict:
    return {"rows": 0, "stored": 0, "skipped_no_consent": 0, "skipped_invalid": 0}


def _read(source) -> list:
    """Rows as (line_number, dict). `source` is a path, or text when it contains a newline."""
    if "\n" in str(source):
        text = str(source)
    else:
        with open(source, encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
    text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    return reader.fieldnames, [(i, r) for i, r in enumerate(reader, start=2)]


def _check_columns(found, required, name):
    missing = [c for c in required if c not in (found or [])]
    if missing:
        raise ValueError(f"{name}: missing column(s): {', '.join(missing)}")


def _clean(row, key) -> str:
    return (row.get(key) or "").strip()


def _day(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} must be YYYY-MM-DD (got {value!r})")


def _stamp(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _meeting_id(row) -> str:
    value = _clean(row, "meeting_id")
    if not _ID_RE.match(value):
        raise ValueError("meeting_id must be 1-64 letters, digits, dot, dash or underscore")
    return value


def _person_part(person_id: str) -> str:
    return person_id[3:15]


def _attendance_row(row):
    meeting = _meeting_id(row)
    day = _day(_clean(row, "date"), "date")
    username = _clean(row, "username")
    if not username:
        raise ValueError("username is empty")
    try:
        planned, attended = int(_clean(row, "planned_minutes")), int(_clean(row, "minutes_attended"))
    except ValueError:
        raise ValueError("planned_minutes and minutes_attended must be whole numbers")
    if not 0 < planned <= MAX_PLANNED_MINUTES:
        raise ValueError(f"planned_minutes must be between 1 and {MAX_PLANNED_MINUTES}")
    if attended < 0:
        raise ValueError("minutes_attended cannot be negative")
    return meeting, day, username, planned, attended


def _action_row(row):
    meeting = _meeting_id(row)
    action = _clean(row, "action_id")
    if not _ID_RE.match(action):
        raise ValueError("action_id must be 1-64 letters, digits, dot, dash or underscore")
    username = _clean(row, "username")
    if not username:
        raise ValueError("username is empty")
    assigned = _day(_clean(row, "assigned_date"), "assigned_date")
    due = _day(_clean(row, "due_date"), "due_date") if _clean(row, "due_date") else None
    done = _day(_clean(row, "done_date"), "done_date") if _clean(row, "done_date") else None
    if done and done < assigned:
        raise ValueError("done_date is before assigned_date")
    link = _clean(row, "github_task")
    linked = None
    if link:
        match = _TASK_RE.match(link)
        if not match:
            raise ValueError("github_task must look like owner/repo#12")
        linked = f"github:{match.group(1)}#{match.group(2)}"
    return meeting, action, username, assigned, due, done, linked


def import_attendance(source, consent_check, stats=None, problems=None):
    stats = stats if stats is not None else new_stats()
    problems = problems if problems is not None else []
    fields, rows = _read(source)
    _check_columns(fields, ATTENDANCE_COLUMNS, "attendance file")
    evidence, tasks, seen = [], {}, set()
    for line, row in rows:
        stats["rows"] += 1
        try:
            meeting, day, username, planned, attended = _attendance_row(row)
        except ValueError as err:
            stats["skipped_invalid"] += 1
            problems.append(f"attendance line {line}: {err}")
            continue
        person_id = person_id_for_username(username)
        if (meeting, person_id) in seen:
            stats["skipped_invalid"] += 1
            problems.append(f"attendance line {line}: duplicate row for this meeting and person")
            continue
        seen.add((meeting, person_id))
        when = _stamp(day)
        if not consent_check(person_id, SOURCE, SCOPE_ATTENDANCE, when):
            stats["skipped_no_consent"] += 1
            continue
        task_id = f"meeting:{meeting}"
        tasks[task_id] = {"task_id": task_id, "title": f"Meeting {meeting}"}
        evidence.append(Evidence(
            id=f"meeting:attendance:{meeting}:{_person_part(person_id)}", person_id=person_id,
            task_id=task_id, evidence_type=EvidenceType.COLLABORATION, source=SOURCE,
            timestamp=when,
            payload={"kind": "meeting_attendance", "meeting_id": meeting,
                     "planned_minutes": planned, "minutes_attended": attended,
                     "rate": round(min(1.0, attended / planned), 3)},
            explanation="Meeting attendance imported (minutes only)."))
        stats["stored"] += 1
    return list(tasks.values()), evidence


def import_actions(source, consent_check, stats=None, problems=None):
    stats = stats if stats is not None else new_stats()
    problems = problems if problems is not None else []
    fields, rows = _read(source)
    _check_columns(fields, ACTION_COLUMNS, "actions file")
    evidence, tasks, seen = [], {}, set()
    for line, row in rows:
        stats["rows"] += 1
        try:
            meeting, action, username, assigned, due, done, linked = _action_row(row)
        except ValueError as err:
            stats["skipped_invalid"] += 1
            problems.append(f"actions line {line}: {err}")
            continue
        if (meeting, action) in seen:
            stats["skipped_invalid"] += 1
            problems.append(f"actions line {line}: duplicate action_id in this meeting")
            continue
        seen.add((meeting, action))
        person_id = person_id_for_username(username)
        when = _stamp(assigned)
        if not consent_check(person_id, SOURCE, SCOPE_ACTIONS, when):
            stats["skipped_no_consent"] += 1
            continue
        task_id = f"meeting:{meeting}"
        tasks[task_id] = {"task_id": task_id, "title": f"Meeting {meeting}"}
        evidence.append(Evidence(
            id=f"meeting:action:{meeting}:{action}", person_id=person_id, task_id=task_id,
            evidence_type=EvidenceType.COLLABORATION, source=SOURCE, timestamp=when,
            payload={"kind": "action_item", "meeting_id": meeting, "action_id": f"{meeting}:{action}",
                     "assigned": assigned.isoformat(), "due": due.isoformat() if due else None,
                     "done": done is not None, "done_at": done.isoformat() if done else None,
                     "on_time": (done <= due) if done and due else None,
                     "linked_task": linked},
            explanation="Meeting action item imported."))
        stats["stored"] += 1
    return list(tasks.values()), evidence