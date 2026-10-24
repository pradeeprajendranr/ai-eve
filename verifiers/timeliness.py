from datetime import datetime, timezone

def _to_dt(value):
    """Accept None, datetime, or ISO string; always return timezone-aware or None."""
    if value is None:
        return None
    if not isinstance(value, datetime):
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if value.tzinfo is None:                      # assume UTC if no timezone given
        value = value.replace(tzinfo=timezone.utc)
    return value

def verify_timeliness(due_at, completed_at, penalty_per_day=0.1):
    """Return (verification 0-1 or None, confidence 0-1, explanation)."""
    completed = _to_dt(completed_at)
    due = _to_dt(due_at)

    if completed is None:                          # not finished: a gap, not a zero
        return None, 0.0, "Evidence gap: no completion time recorded."
    if due is None:                                # finished, but nothing to compare to
        return 0.5, 0.2, "No deadline available, so timeliness cannot be judged."

    late_days = (completed - due).total_seconds() / 86400
    if late_days <= 0:
        return 1.0, 0.9, "Completed on or before the deadline."
    v = max(0.0, 1.0 - penalty_per_day * late_days)
    return round(v, 2), 0.9, f"Completed {late_days:.1f} days after the deadline."