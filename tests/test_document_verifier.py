from datetime import datetime

import pytest

from textkit.features import build_features, task_features
from verifiers.document import verify_document, verify_documents

TASK = ("Add login page with JWT authentication\nUsers can sign in with email and password. "
        "The server returns a JWT token that expires after one hour.")
GOOD = """# Login design
## Overview
The login page lets users sign in with an email address and a password. After the credentials are checked the server issues a JWT token.
## Token handling
- The JWT token expires after one hour
- A refresh endpoint issues a new token
- Passwords are hashed before they are compared
The login form validates the email format before sending the request to the authentication endpoint. Errors are shown beside each field and the form never reveals whether the email or the password was wrong. A successful sign in stores the token in memory and redirects to the dashboard."""
BUDGET = ("# Budget plan\nThe quarterly marketing budget covers advertising spend, event sponsorship "
          "and agency fees. Finance reviews the forecast every month and approves changes in writing. "
          "Each campaign has an owner who reports spend against the plan every week and explains any "
          "difference to the finance team before the next review meeting takes place.")
T0 = datetime(2026, 10, 1)
T1 = datetime(2026, 10, 5)


def doc(text, path="docs/a.md", person="gh_a", ts=T1, additions=40, task_text=TASK):
    payload = {"kind": "document", "path": path, "status": "added", "additions": additions,
               "deletions": 0, **build_features(text), **task_features(task_text)}
    return {"person_id": person, "timestamp": ts, "payload": payload}


def sketch(d, task_id="other"):
    p = d["payload"]
    return {"task_id": task_id, "person_id": d["person_id"], "path": p["path"],
            "timestamp": d["timestamp"], "sha256": p["sha256"], "minhash": p["minhash"]}


def test_a_good_relevant_original_document_scores_high_with_good_confidence():
    v, c, note = verify_document(doc(GOOD), [])
    assert v >= 0.9 and c >= 0.85 and "relevance" in note


def test_empty_document_scores_zero_on_substance():
    v, _, note = verify_document(doc(""), [])
    assert v < 0.15 and "essentially empty" in note


def test_lorem_ipsum_filler_scores_low():
    v, _, _ = verify_document(doc("lorem ipsum dolor sit amet " * 40), [])
    assert v < 0.2


def test_original_and_recent_does_not_rescue_a_document_with_no_content():
    empty = verify_document(doc("   ", additions=40), [])[0]
    real = verify_document(doc(GOOD, additions=40), [])[0]
    assert empty < 0.15 and real > 0.9


def test_unrelated_document_loses_on_relevance():
    on_topic = verify_document(doc(GOOD), [])[0]
    off_topic = verify_document(doc(BUDGET), [])[0]
    assert off_topic < on_topic - 0.2


def test_a_copy_of_an_earlier_document_by_someone_else_is_penalised():
    earlier = doc(GOOD, path="docs/original.md", person="gh_b", ts=T0)
    copy = doc(GOOD, path="docs/mine.md", person="gh_a", ts=T1)
    v_copy, _, note = verify_document(copy, [sketch(earlier)])
    v_clean, _, _ = verify_document(copy, [])
    assert v_copy < v_clean - 0.15 and "another author's" in note


def test_reusing_your_own_earlier_document_is_a_milder_penalty():
    earlier = doc(GOOD, path="docs/original.md", person="gh_a", ts=T0)
    copy = doc(GOOD, path="docs/mine.md", person="gh_a", ts=T1)
    mine = verify_document(copy, [sketch(earlier)])[0]
    theirs = verify_document(copy, [sketch({**earlier, "person_id": "gh_b"})])[0]
    assert theirs < mine < verify_document(copy, [])[0]


def test_the_original_is_not_flagged_by_a_later_copy():
    original = doc(GOOD, path="docs/original.md", ts=T0)
    later_copy = doc(GOOD, path="docs/copy.md", person="gh_b", ts=T1)
    v, _, note = verify_document(original, [sketch(later_copy)])
    assert "no earlier document is similar" in note


def test_editing_the_same_file_again_is_not_copying():
    earlier = doc(GOOD, path="docs/design.md", ts=T0)
    update = doc(GOOD + " Added a short paragraph about logout.", path="docs/design.md", ts=T1)
    assert "no earlier document" in verify_document(update, [sketch(earlier)])[2]


def test_a_touched_but_unchanged_file_has_little_freshness():
    v_fresh = verify_document(doc(GOOD, additions=40), [])[0]
    v_stale = verify_document(doc(GOOD, additions=0), [])[0]
    assert v_stale < v_fresh


def test_missing_task_text_makes_relevance_unknown_and_lowers_confidence():
    full = verify_document(doc(GOOD), [])
    no_task = doc(GOOD)
    no_task["payload"].pop("task_vector")
    v, c, note = verify_document(no_task, [])
    assert "relevance unknown" in note and c < full[1]


def test_a_very_short_task_description_lowers_confidence():
    short = verify_document(doc(GOOD, task_text="login page"), [])
    assert short[1] < verify_document(doc(GOOD), [])[1]


def test_no_documents_is_a_gap_not_a_failure():
    v, c, note = verify_documents([], [])
    assert v is None and c == 0.0 and "No document evidence" in note


def test_several_documents_are_combined_and_listed_by_path():
    docs = [doc(GOOD, path="docs/a.md"), doc(BUDGET, path="docs/b.md")]
    v, c, note = verify_documents(docs, [])
    lo, hi = sorted([verify_document(d, [])[0] for d in docs])
    assert lo < v < hi and "docs/a.md" in note and "docs/b.md" in note


def test_only_the_largest_changes_are_counted():
    docs = [doc(GOOD, path=f"docs/{i}.md", additions=10 + i) for i in range(6)]
    assert verify_documents(docs, [])[2].startswith("3 document(s)")


def test_thresholds_come_from_the_profile():
    strict = verify_documents([doc(GOOD)], [], {"relevance_low": 0.9, "relevance_high": 0.95})[0]
    assert strict < verify_documents([doc(GOOD)], [])[0]


def test_an_exact_copy_of_someone_elses_document_keeps_little_credit():
    earlier = doc(GOOD, path="docs/original.md", person="gh_b", ts=T0)
    copy = doc(GOOD, path="docs/mine.md", person="gh_a", ts=T1)
    assert verify_document(copy, [sketch(earlier)])[0] < 0.35