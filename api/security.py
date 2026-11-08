"""API key handling: optional hashed storage and lockout after repeated wrong keys.

Hashed keys: put `sha256~<hex>` in .env instead of the key itself (scripts/hash_keys.py makes it).
Then a leaked .env does not reveal working keys. Plain keys keep working, so you can switch over
one key at a time. Lockout: a client that presents a wrong key too often is refused for a while,
which stops guessing. (Behind a reverse proxy every client may share one address; then do the
lockout at the proxy as well.)
"""

import hashlib
import hmac
import time

HASH_PREFIX = "sha256~"


def hash_key(key: str) -> str:
    return HASH_PREFIX + hashlib.sha256(key.encode("utf-8")).hexdigest()


def key_matches(stored: str, presented: str) -> bool:
    """Compare a presented key with a stored one (plain or hashed) in constant time."""
    if stored.startswith(HASH_PREFIX):
        return hmac.compare_digest(stored[len(HASH_PREFIX):],
                                   hashlib.sha256(presented.encode("utf-8")).hexdigest())
    return hmac.compare_digest(stored.encode("utf-8"), presented.encode("utf-8"))


class FailureLimiter:
    """Refuses a client after `max_failures` wrong keys within `window_seconds`."""

    def __init__(self, max_failures: int = 10, window_seconds: float = 300.0, clock=time.monotonic):
        self.max_failures, self.window, self.clock = max_failures, window_seconds, clock
        self._failures = {}

    def _recent(self, client: str) -> list:
        now = self.clock()
        recent = [t for t in self._failures.get(client, []) if now - t < self.window]
        self._failures[client] = recent
        return recent

    def blocked(self, client: str) -> bool:
        return len(self._recent(client)) >= self.max_failures

    def record_failure(self, client: str) -> None:
        self._recent(client).append(self.clock())

    def record_success(self, client: str) -> None:
        self._failures.pop(client, None)

    def reset(self) -> None:
        self._failures.clear()