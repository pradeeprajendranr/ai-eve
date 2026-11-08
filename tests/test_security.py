import logging

import pytest
from fastapi.testclient import TestClient

from api import main
from api.security import HASH_PREFIX, FailureLimiter, hash_key, key_matches

KEY = "a-long-random-api-key-0123456789"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# ---- hashed keys ----

def test_a_hashed_key_has_a_fixed_shape_and_hides_the_key():
    hashed = hash_key(KEY)
    assert hashed.startswith(HASH_PREFIX) and len(hashed) == len(HASH_PREFIX) + 64 and KEY not in hashed
    assert hash_key(KEY) == hashed and hash_key(KEY + "x") != hashed


def test_plain_and_hashed_keys_both_verify_and_wrong_keys_do_not():
    assert key_matches(KEY, KEY) and not key_matches(KEY, KEY + "x") and not key_matches(KEY, "")
    assert key_matches(hash_key(KEY), KEY) and not key_matches(hash_key(KEY), KEY + "x")
    assert not key_matches(hash_key(KEY), hash_key(KEY))              # presenting the hash itself must fail


# ---- lockout ----

def test_a_client_is_blocked_after_too_many_failures_and_others_are_not():
    limiter = FailureLimiter(max_failures=3, window_seconds=60, clock=Clock())
    for _ in range(2):
        limiter.record_failure("a")
    assert not limiter.blocked("a")
    limiter.record_failure("a")
    assert limiter.blocked("a") and not limiter.blocked("b")


def test_the_block_expires_and_a_success_clears_the_count():
    clock = Clock()
    limiter = FailureLimiter(max_failures=2, window_seconds=60, clock=clock)
    limiter.record_failure("a"); limiter.record_failure("a")
    assert limiter.blocked("a")
    clock.now += 61
    assert not limiter.blocked("a")
    limiter.record_failure("a"); limiter.record_success("a"); limiter.record_failure("a")
    assert not limiter.blocked("a")
    limiter.record_failure("a")
    limiter.reset()
    assert not limiter.blocked("a")


# ---- through the API ----

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AIEVE_API_KEYS", f"{hash_key(KEY)}:lead:lead_1,plainkey-0123456789abcdef:admin:root")
    return TestClient(main.app)


def test_a_hashed_key_logs_in_and_the_hash_itself_does_not(client):
    assert client.get("/me", headers={"X-API-Key": KEY}).json() == {"role": "lead", "identity": "lead_1"}
    assert client.get("/me", headers={"X-API-Key": hash_key(KEY)}).status_code == 401


def test_plain_keys_keep_working_alongside_hashed_ones(client):
    assert client.get("/me", headers={"X-API-Key": "plainkey-0123456789abcdef"}).json()["role"] == "admin"


def test_repeated_wrong_keys_lock_the_client_out_even_for_the_right_key(client, caplog):
    with caplog.at_level(logging.WARNING, logger="aieve.api"):
        for _ in range(main.limiter.max_failures):
            assert client.get("/me", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/me", headers={"X-API-Key": KEY}).status_code == 429
    assert "lockout" in caplog.text
    main.limiter.reset()
    assert client.get("/me", headers={"X-API-Key": KEY}).status_code == 200


def test_requests_without_any_key_do_not_count_toward_the_lockout(client):
    for _ in range(main.limiter.max_failures + 5):
        assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"X-API-Key": KEY}).status_code == 200


def test_a_successful_login_clears_earlier_failures(client):
    for _ in range(main.limiter.max_failures - 1):
        client.get("/me", headers={"X-API-Key": "wrong"})
    assert client.get("/me", headers={"X-API-Key": KEY}).status_code == 200
    for _ in range(main.limiter.max_failures - 1):
        assert client.get("/me", headers={"X-API-Key": "wrong"}).status_code == 401