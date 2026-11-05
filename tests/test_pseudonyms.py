import hashlib

import pytest

from connectors import github_connector as gc
from privacy.pseudonyms import (MIN_SALT_LENGTH, SALT_ENV, get_salt, ghost_id, is_salted,
                                person_id_for_username, salt_fingerprint)

SALT = "a-long-random-secret-value-123"


def test_without_a_salt_the_id_is_a_plain_hash_that_guessing_can_reverse():
    # This is the weakness the salt fixes: anyone can hash candidate usernames and compare.
    assert person_id_for_username("octocat", salt="") == "gh_" + hashlib.sha256(b"octocat").hexdigest()
    assert not is_salted()


def test_with_a_salt_a_plain_hash_of_the_username_no_longer_matches():
    salted = person_id_for_username("octocat", salt=SALT)
    assert salted != person_id_for_username("octocat", salt="")
    assert salted != "gh_" + hashlib.sha256(b"octocat").hexdigest()
    assert salted.startswith("gh_") and len(salted) == 3 + 64


def test_salted_ids_are_stable_case_insensitive_and_depend_on_the_salt():
    assert person_id_for_username("Octocat", salt=SALT) == person_id_for_username("octocat", salt=SALT)
    assert person_id_for_username("octocat", salt=SALT) != person_id_for_username("monalisa", salt=SALT)
    assert person_id_for_username("octocat", salt=SALT) != person_id_for_username("octocat", salt=SALT + "x")


def test_the_salt_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv(SALT_ENV, SALT)
    assert is_salted() and person_id_for_username("octocat") == person_id_for_username("octocat", salt=SALT)
    monkeypatch.setenv(SALT_ENV, "")
    assert get_salt() is None


def test_a_weak_salt_is_refused(monkeypatch):
    monkeypatch.setenv(SALT_ENV, "x" * (MIN_SALT_LENGTH - 1))
    with pytest.raises(ValueError, match="at least"):
        get_salt()
    with pytest.raises(ValueError):
        person_id_for_username("octocat")


def test_the_fingerprint_identifies_the_salt_without_revealing_it():
    fp = salt_fingerprint(SALT)
    assert len(fp) == 12 and SALT not in fp and fp != salt_fingerprint(SALT + "x")
    assert fp == salt_fingerprint(SALT)


def test_the_ghost_account_follows_the_scheme(monkeypatch):
    assert ghost_id() == "gh_" + hashlib.sha256(b"ghost").hexdigest()
    monkeypatch.setenv(SALT_ENV, SALT)
    assert ghost_id() == person_id_for_username("ghost", salt=SALT) != "gh_" + hashlib.sha256(b"ghost").hexdigest()


def test_the_connector_uses_the_salt(monkeypatch):
    plain = gc.person_id_for_username("alice")
    monkeypatch.setenv(SALT_ENV, SALT)
    assert gc.person_id_for_username("alice") != plain
    assert gc.person_id_for_username("alice") == person_id_for_username("alice", salt=SALT)