from datetime import datetime, timezone

import pytest

from connectors.deadlines import extract_due_date

END = "2026-11-05T23:59:59+00:00"


@pytest.mark.parametrize("label", ["due:2026-11-05", "Due/2026-11-05", "deadline-2026-11-05",
                                   " DUE : 2026-11-05 "])
def test_label_forms(label):
    assert extract_due_date(labels=[label]) == (END, "label")


@pytest.mark.parametrize("body", [
    "Due: 2026-11-05",
    "Some intro\n**Deadline:** 2026-11-05\nMore text",
    "- Due date = 2026-11-05",
    "> due: 2026-11-05",
    "text\r\nDue: 2026-11-05\r\n",          # Windows line endings
])
def test_body_forms(body):
    assert extract_due_date(body=body) == (END, "body")


def test_overdue_and_midsentence_mentions_are_not_deadlines():
    assert extract_due_date(body="overdue: 2026-01-01") == (None, None)
    assert extract_due_date(body="this was due: 2026-01-01 apparently") == (None, None)


def test_invalid_date_is_ignored_and_next_source_is_used():
    ms = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert extract_due_date(body="Due: 2026-13-45", milestone_due=ms) == (ms.isoformat(), "milestone")


def test_priority_label_then_body_then_milestone():
    ms = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert extract_due_date("Due: 2026-11-10", ["due:2026-11-05"], ms) == (END, "label")
    assert extract_due_date("Due: 2026-11-10", ["bug"], ms) == ("2026-11-10T23:59:59+00:00", "body")
    assert extract_due_date("no date here", ["bug"], ms) == (ms.isoformat(), "milestone")


def test_nothing_found():
    assert extract_due_date() == (None, None)
    assert extract_due_date(body=None, labels=None) == (None, None)


def test_timezone_offset_moves_end_of_day():
    # end of 5 Nov in India (UTC+5:30) is 18:29:59 UTC the same day
    assert extract_due_date("Due: 2026-11-05", tz_offset_minutes=330) == \
        ("2026-11-05T18:29:59+00:00", "body")