from datetime import datetime, timezone

# How far to trust a deadline depends on who could have written it. Anyone who can edit
# an issue can change its text, so deadlines found there count for less than one a
# manager set in AI-EVE (which is audited).
SOURCE_CONFIDENCE = {"manager": 0.9, "milestone": 0.8, "label": 0.7, "body": 0.6}


def _to_dt(value):
    """Accept None, datetime, or ISO string; always return timezone-aware or None."""
    if value is None:
        return None
    if not isinstance(value, datetime):
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if value.tzinfo is None:                      # assume UTC if no timezone given
        value = value.replace(tzinfo=timezone.utc)
    return value


def verify_timeliness(due_at, completed_at, penalty_per_day=0.1, now=None,
                      due_source="manager", overdue_score=0.3):
    """Return (verification 0-1 or None, confidence 0-1, explanation).

    `now` is only used to spot overdue work that was never submitted. An overdue task gets
    a FIXED provisional score (it does not drift lower every day) which is replaced by the
    real lateness-based score once the work is submitted.
    """
    completed = _to_dt(completed_at)
    due = _to_dt(due_at)
    conf = SOURCE_CONFIDENCE.get(due_source, 0.6)
    via = f" Deadline source: {due_source}."

    if completed is None:
        if due is not None and now is not None and _to_dt(now) > due:
            return (overdue_score, min(conf, 0.6),
                    "Overdue: nothing submitted by the deadline. Provisional result, "
                    "replaced once the work is submitted." + via)
        return None, 0.0, "Evidence gap: no completion time recorded."
    if due is None:                                # finished, but nothing to compare to
        return 0.5, 0.2, "No deadline available, so timeliness cannot be judged."

    late_days = (completed - due).total_seconds() / 86400
    if late_days <= 0:
        return 1.0, conf, "Completed on or before the deadline." + via
    v = max(0.0, 1.0 - penalty_per_day * late_days)
    return round(v, 2), conf, f"Completed {late_days:.1f} days after the deadline." + via