"""Find a task's deadline from labels, the issue text, or the milestone.

Only the extracted date is kept; the issue text itself is never stored.
A date without a time means the END of that day, in the timezone given.
Only ISO dates (YYYY-MM-DD) are accepted, because 03/04/2026 is ambiguous.
"""

import re
from datetime import datetime, timedelta, timezone

# Label such as "due:2026-11-05", "due/2026-11-05" or "deadline-2026-11-05"
_LABEL_RE = re.compile(r"^\s*(?:due|deadline)\s*[:/_-]\s*(\d{4}-\d{2}-\d{2})\s*$", re.IGNORECASE)

# A line of the issue text such as "Due: 2026-11-05", "- **Deadline:** 2026-11-05"
# or "Due date = 2026-11-05". The word must start the line, so "overdue:" never matches.
_BODY_RE = re.compile(
    r"^[\s>*_`-]*(?:due(?:\s*date)?|deadline)[\s*_`]*[:=][\s*_`]*(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE | re.MULTILINE,
)


def _end_of_day_utc(date_text: str, tz_offset_minutes: int):
    """'2026-11-05' means 23:59:59 that day; return it as a UTC ISO string."""
    try:
        day = datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:                     # e.g. 2026-13-45
        return None
    local = day.replace(hour=23, minute=59, second=59,
                        tzinfo=timezone(timedelta(minutes=tz_offset_minutes)))
    return local.astimezone(timezone.utc).isoformat()


def extract_due_date(body=None, labels=(), milestone_due=None, tz_offset_minutes=0):
    """Return (due_at ISO string or None, source) where source is
    'label', 'body', 'milestone' or None. An issue-level date beats the milestone."""
    for name in labels or ():
        match = _LABEL_RE.match(name or "")
        if match:
            due = _end_of_day_utc(match.group(1), tz_offset_minutes)
            if due:
                return due, "label"
    for match in _BODY_RE.finditer(body or ""):
        due = _end_of_day_utc(match.group(1), tz_offset_minutes)
        if due:
            return due, "body"
    if milestone_due:
        text = milestone_due.isoformat() if hasattr(milestone_due, "isoformat") else str(milestone_due)
        return text, "milestone"
    return None, None