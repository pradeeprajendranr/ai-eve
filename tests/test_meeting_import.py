from datetime import datetime, timezone

import pytest

from connectors import meeting_import as mi
from privacy.pseudonyms import person_id_for_username

ATT_HEAD = "meeting_id,date,planned_minutes,username,minutes_attended\n"
ACT_HEAD = "meeting_id,action_id,username,assigned_date,due_date,done_date,github_task\n"


def everyone(*_):
    return True


def only(*names):
    allowed = {person_id_for_username(n) for n in names}
    return lambda pid, source, scope, when: pid in allowed


def attendance(rows, check=everyone):
    stats, problems = mi.new_stats(), []
    tasks, ev = mi.import_attendance(ATT_HEAD + rows, check, stats, problems)
    return tasks, ev, stats, problems


def actions(rows, check=everyone):
    stats, problems = mi.new_stats(), []
    tasks, ev = mi.import_actions(ACT_HEAD + rows, check, stats, problems)
    return tasks, ev, stats, problems


def test_attendance_row_becomes_pseudonymous_collaboration_evidence():
    tasks, ev, stats, problems = attendance("m1,2026-11-02,60,Alice,45\n")
    e = ev[0]
    assert tasks == [{"task_id": "meeting:m1", "title": "Meeting m1"}]
    assert e.person_id == person_id_for_username("Alice")
    assert e.evidence_type.value == "collaboration" and e.source == "meeting_import"
    assert e.payload == {"kind": "meeting_attendance", "meeting_id": "m1", "planned_minutes": 60,
                         "minutes_attended": 45, "rate": 0.75}
    assert e.timestamp == datetime(2026, 11, 2, tzinfo=timezone.utc)
    assert problems == [] and stats["stored"] == 1


def test_usernames_never_appear_in_evidence():
    _, ev, _, _ = attendance("m1,2026-11-02,60,SecretName,45\n")
    _, ev2, _, _ = actions("m1,a1,SecretName,2026-11-02,,,\n")
    assert "secretname" not in (repr(ev) + repr(ev2)).lower()


def test_rate_is_capped_at_one_when_someone_stays_longer():
    _, ev, _, _ = attendance("m1,2026-11-02,60,alice,90\n")
    assert ev[0].payload["rate"] == 1.0


def test_no_consent_rows_are_skipped_and_counted():
    _, ev, stats, _ = attendance("m1,2026-11-02,60,alice,50\nm1,2026-11-02,60,bob,50\n",
                                 check=only("alice"))
    assert [e.person_id for e in ev] == [person_id_for_username("alice")]
    assert stats["skipped_no_consent"] == 1


def test_consent_is_checked_with_source_scope_and_meeting_date():
    seen = []

    def check(pid, source, scope, when):
        seen.append((source, scope, when))
        return True

    attendance("m1,2026-11-02,60,alice,50\n", check)
    actions("m1,a1,alice,2026-11-03,,,\n", check)
    assert seen == [("meeting_import", "meeting_attendance", datetime(2026, 11, 2, tzinfo=timezone.utc)),
                    ("meeting_import", "action_items", datetime(2026, 11, 3, tzinfo=timezone.utc))]


@pytest.mark.parametrize("row,fragment", [
    ("m1,11/02/2026,60,alice,50", "date must be YYYY-MM-DD"),
    ("m1,2026-11-02,sixty,alice,50", "whole numbers"),
    ("m1,2026-11-02,0,alice,0", "between 1 and"),
    ("m1,2026-11-02,9999,alice,5", "between 1 and"),
    ("m1,2026-11-02,60,alice,-5", "cannot be negative"),
    ("m1,2026-11-02,60,,50", "username is empty"),
    ("bad id!,2026-11-02,60,alice,50", "meeting_id"),
])
def test_invalid_attendance_rows_are_reported_with_line_numbers_and_skipped(row, fragment):
    _, ev, stats, problems = attendance(row + "\n")
    assert ev == [] and stats["skipped_invalid"] == 1
    assert problems[0].startswith("attendance line 2:") and fragment in problems[0]


def test_duplicate_attendance_rows_are_rejected():
    _, ev, _, problems = attendance("m1,2026-11-02,60,alice,50\nm1,2026-11-02,60,ALICE,40\n")
    assert len(ev) == 1 and "duplicate" in problems[0]


def test_one_bad_row_does_not_block_the_good_ones():
    _, ev, stats, problems = attendance("m1,bad,60,alice,50\nm1,2026-11-02,60,bob,50\n")
    assert len(ev) == 1 and stats["rows"] == 2 and len(problems) == 1


def test_missing_columns_raise_a_clear_error():
    with pytest.raises(ValueError, match="missing column"):
        mi.import_attendance("meeting_id,date\nm1,2026-11-02\n", everyone)


def test_bom_and_blank_cells_are_handled(tmp_path):
    path = tmp_path / "a.csv"
    path.write_bytes(("\ufeff" + ACT_HEAD + "m1,a1,alice,2026-11-02,,,\n").encode("utf-8"))
    _, ev = mi.import_actions(str(path), everyone)
    assert ev[0].payload["due"] is None and ev[0].payload["done"] is False


def test_action_item_payload_and_on_time_logic():
    rows = ("m1,a1,alice,2026-11-02,2026-11-09,2026-11-08,o/r#12\n"
            "m1,a2,alice,2026-11-02,2026-11-09,2026-11-11,\n"
            "m1,a3,alice,2026-11-02,,2026-11-05,\n"
            "m1,a4,alice,2026-11-02,2026-11-09,,\n")
    _, ev, _, problems = actions(rows)
    by = {e.payload["action_id"]: e.payload for e in ev}
    assert problems == []
    assert by["m1:a1"]["on_time"] is True and by["m1:a1"]["linked_task"] == "github:o/r#12"
    assert by["m1:a2"]["on_time"] is False
    assert by["m1:a3"]["on_time"] is None and by["m1:a3"]["done"] is True
    assert by["m1:a4"]["done"] is False and by["m1:a4"]["done_at"] is None


@pytest.mark.parametrize("row,fragment", [
    ("m1,a1,alice,2026-11-09,,2026-11-02,", "before assigned_date"),
    ("m1,a1,alice,2026-11-02,,,not-a-task", "owner/repo#12"),
    ("m1,a 1,alice,2026-11-02,,,", "action_id"),
    ("m1,a1,alice,2026-13-02,,,", "assigned_date"),
])
def test_invalid_action_rows(row, fragment):
    _, ev, _, problems = actions(row + "\n")
    assert ev == [] and fragment in problems[0]


def test_duplicate_action_ids_in_a_meeting_are_rejected():
    _, ev, _, problems = actions("m1,a1,alice,2026-11-02,,,\nm1,a1,bob,2026-11-02,,,\n")
    assert len(ev) == 1 and "duplicate" in problems[0]


def test_ids_are_stable_for_reruns():
    _, a, _, _ = attendance("m1,2026-11-02,60,alice,50\n")
    _, b, _, _ = attendance("m1,2026-11-02,60,alice,55\n")
    assert a[0].id == b[0].id