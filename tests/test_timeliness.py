from verifiers.timeliness import verify_timeliness

def test_on_time():
    v, c, _ = verify_timeliness("2026-10-10T00:00:00Z", "2026-10-09T12:00:00Z")
    assert v == 1.0 and c == 0.9

def test_three_days_late():
    v, c, _ = verify_timeliness("2026-10-10T00:00:00Z", "2026-10-13T00:00:00Z")
    assert v == 0.7

def test_very_late_floors_at_zero():
    v, _, _ = verify_timeliness("2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z")
    assert v == 0.0

def test_no_deadline_low_confidence():
    v, c, _ = verify_timeliness(None, "2026-10-09T00:00:00Z")
    assert v == 0.5 and c == 0.2

def test_not_completed_is_gap():
    v, c, _ = verify_timeliness("2026-10-10T00:00:00Z", None)
    assert v is None and c == 0.0