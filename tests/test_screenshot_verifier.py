from datetime import datetime

from textkit.features import hashed_vector, task_features, tokenize
from verifiers.screenshot import verify_screenshot, verify_screenshots

TASK = ("Add login page with JWT authentication\nUsers can sign in with email and password. "
        "The server returns a JWT token that expires after one hour.")
LOGIN_TEXT = "Login Email Password Sign in Forgot password Welcome back"
T0, T1 = datetime(2026, 10, 1), datetime(2026, 10, 5)
HASH_A, HASH_B = "0f0f0f0f0f0f0f0f", "f0f0f0f0f0f0f0f0"      # 64 bits apart


def shot(text=LOGIN_TEXT, dhash=HASH_A, sha="s1", person="gh_a", task="t1", ts=T1,
         blank=False, ocr=True, task_text=TASK):
    tokens = tokenize(text) if text is not None else []
    payload = {"kind": "screenshot", "sha256": sha, "dhash": dhash, "blank": blank,
               "ocr_available": ocr, "ocr_words": len(tokens) if ocr else None,
               "vector": hashed_vector(tokens) if tokens else None, **task_features(task_text)}
    return {"task_id": task, "person_id": person, "timestamp": ts, "payload": payload}


def sketch(s):
    p = s["payload"]
    return {"task_id": s["task_id"], "person_id": s["person_id"], "timestamp": s["timestamp"],
            "sha256": p["sha256"], "dhash": p["dhash"]}


def test_a_readable_related_original_screenshot_scores_well_but_confidence_is_capped():
    v, c, note = verify_screenshot(shot(), [])
    assert v >= 0.85 and 0.5 <= c <= 0.7 and "reuse" in note


def test_a_screenshot_unrelated_to_the_task_scores_lower():
    on = verify_screenshot(shot(), [])[0]
    off = verify_screenshot(shot("Quarterly budget chart advertising forecast spend"), [])[0]
    assert off < on - 0.3


def test_blank_image_earns_nothing():
    v, c, note = verify_screenshot(shot(blank=True), [])
    assert v == 0.0 and "blank" in note


def test_the_same_picture_from_another_author_on_another_task_loses_most_credit():
    earlier = shot(person="gh_b", task="t0", ts=T0)
    v, _, note = verify_screenshot(shot(sha="s2"), [sketch(earlier)])           # same dhash, new file hash
    assert v < 0.35 and "another author's" in note


def test_an_identical_file_is_caught_even_when_the_hash_differs():
    earlier = shot(person="gh_b", task="t0", ts=T0, dhash=HASH_B)
    v, _, _ = verify_screenshot(shot(sha="s1", dhash=HASH_A), [sketch(earlier)])
    assert v < 0.35                                                              # same sha256


def test_reusing_your_own_screenshot_is_a_milder_penalty():
    own = verify_screenshot(shot(sha="s2"), [sketch(shot(person="gh_a", task="t0", ts=T0))])[0]
    other = verify_screenshot(shot(sha="s2"), [sketch(shot(person="gh_b", task="t0", ts=T0))])[0]
    assert other < own < verify_screenshot(shot(), [])[0]


def test_different_pictures_are_not_reuse():
    earlier = shot(dhash=HASH_B, sha="s9", person="gh_b", task="t0", ts=T0)
    v, _, note = verify_screenshot(shot(), [sketch(earlier)])
    assert "no earlier screenshot looks the same" in note and v >= 0.85


def test_the_original_is_not_flagged_by_a_later_reuse_and_same_task_is_ignored():
    later = shot(person="gh_b", task="t9", ts=datetime(2026, 10, 9))
    assert "no earlier screenshot" in verify_screenshot(shot(), [sketch(later)])[2]
    same_task_earlier = shot(sha="s2", task="t1", ts=T0)
    assert "no earlier screenshot" in verify_screenshot(shot(), [sketch(same_task_earlier)])[2]


def test_without_ocr_only_reuse_is_checked_at_the_lowest_confidence():
    v, c, note = verify_screenshot(shot(text=None, ocr=False), [])
    assert v == 0.5 and c == 0.3 and "could not be read" in note
    earlier = shot(person="gh_b", task="t0", ts=T0)
    assert verify_screenshot(shot(text=None, ocr=False, sha="s2"), [sketch(earlier)])[0] < 0.2


def test_ocr_that_finds_no_text_scores_low_on_legibility():
    v, _, note = verify_screenshot(shot(text=""), [])
    assert v == 0.0 and "0 word(s)" in note


def test_a_short_task_description_lowers_confidence():
    assert verify_screenshot(shot(task_text="login"), [])[1] < verify_screenshot(shot(), [])[1]


def test_no_screenshots_is_a_gap_not_a_failure():
    v, c, note = verify_screenshots([], [])
    assert v is None and c == 0.0 and "No screenshot evidence" in note


def test_several_screenshots_are_combined_and_capped():
    shots = [shot(sha=f"s{i}", dhash=f"{i:016x}") for i in range(6)]
    assert verify_screenshots(shots, [])[2].startswith("3 screenshot(s)")


def test_thresholds_come_from_the_profile():
    strict = verify_screenshot(shot(), [], {"relevance_low": 0.9, "relevance_high": 0.95})[0]
    assert strict < verify_screenshot(shot(), [])[0]