from textkit.features import (build_features, cosine, jaccard_estimate, minhash, task_features,
                              tokenize)

TASK = ("Add login page with JWT authentication\nUsers can sign in with email and password. "
        "The server returns a JWT token that expires after one hour.")
RELEVANT = """# Login design
## Overview
The login page lets users sign in with an email address and a password. After the credentials are checked the server issues a JWT token.
## Token handling
- The JWT token expires after one hour
- A refresh endpoint issues a new token
- Passwords are hashed before they are compared
The login form validates the email format before sending the request to the authentication endpoint."""
UNRELATED = ("# Budget plan\nThe quarterly marketing budget covers advertising spend, event "
             "sponsorship and agency fees. Finance reviews the forecast every month.")


def test_features_are_deterministic_across_calls():
    assert build_features(RELEVANT) == build_features(RELEVANT)


def test_no_document_text_is_stored_in_the_features():
    blob = str(build_features(RELEVANT)) + str(task_features(TASK))
    for phrase in ("credentials", "refresh endpoint", "sign in with"):
        assert phrase not in blob


def test_statistics():
    f = build_features(RELEVANT)
    assert f["headings"] == 3 and f["list_items"] == 3 and f["code_blocks"] == 0
    assert f["word_count"] > 50 and 0 < f["unique_ratio"] <= 1


def test_placeholders_and_filler_are_detected():
    f = build_features("lorem ipsum dolor sit amet " * 30)
    assert f["placeholder_hits"] == 30 and f["unique_ratio"] < 0.1


def test_code_blocks_counted():
    assert build_features("text\n```python\nx=1\n```\nmore")["code_blocks"] == 1


def test_relevant_document_is_closer_to_the_task_than_an_unrelated_one():
    tv = task_features(TASK)["task_vector"]
    rel = cosine(build_features(RELEVANT)["vector"], tv)
    unrel = cosine(build_features(UNRELATED)["vector"], tv)
    assert rel > 0.3 and unrel < 0.05


def test_cosine_handles_missing_vectors():
    assert cosine(None, {"i": [1], "w": [1.0]}) is None
    assert cosine({"i": [], "w": []}, {"i": [1], "w": [1.0]}) is None


def test_copy_sketch_identical_near_and_unrelated():
    a = build_features(RELEVANT)
    near = build_features(RELEVANT.replace("one hour", "two hours").replace("Overview", "Summary"))
    other = build_features(UNRELATED)
    assert jaccard_estimate(a["minhash"], build_features(RELEVANT)["minhash"]) == 1.0
    assert 0.5 < jaccard_estimate(a["minhash"], near["minhash"]) < 1.0
    assert jaccard_estimate(a["minhash"], other["minhash"]) < 0.1
    assert a["sha256"] != near["sha256"]


def test_short_text_has_no_sketch():
    assert minhash(tokenize("too short")) is None
    assert jaccard_estimate(None, [1, 2]) is None


def test_whitespace_and_case_do_not_change_the_content_hash():
    assert build_features("Hello   World, again and AGAIN.")["sha256"] == \
        build_features("hello world again and again")["sha256"]