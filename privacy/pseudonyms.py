"""Pseudonymous person IDs.

A plain hash of a public GitHub username can be reversed by anyone who guesses usernames and
hashes them. A KEYED hash (HMAC-SHA256) with a secret salt cannot be reversed without the salt.

  - Keep the salt secret (it lives only in .env, which is never committed).
  - Keep a copy somewhere safe. If it is lost, new data can no longer be linked to old IDs.
  - Changing it changes every ID; see privacy/scheme.py for the guard and the rebuild.
"""

import hashlib
import hmac
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")            # never overrides a variable that is already set

SALT_ENV = "AIEVE_PSEUDONYM_SALT"
MIN_SALT_LENGTH = 16


def get_salt():
    """The configured salt, or None. A salt that is too short defeats the purpose, so it is refused."""
    salt = os.getenv(SALT_ENV, "").strip()
    if not salt:
        return None
    if len(salt) < MIN_SALT_LENGTH:
        raise ValueError(f"{SALT_ENV} must be at least {MIN_SALT_LENGTH} characters. Generate one with: "
                         "python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    return salt


def is_salted() -> bool:
    return get_salt() is not None


def person_id_for_username(username: str, salt=None) -> str:
    """Stable pseudonymous ID for a username (case-insensitive). With a salt it is a keyed hash;
    without one it is the old plain hash (kept only so existing data keeps working)."""
    salt = get_salt() if salt is None else salt
    data = username.casefold().encode("utf-8")
    if salt:
        digest = hmac.new(salt.encode("utf-8"), data, hashlib.sha256).hexdigest()
    else:
        digest = hashlib.sha256(data).hexdigest()
    return "gh_" + digest


def ghost_id() -> str:
    """The ID that stands for deleted accounts (not a real person)."""
    return person_id_for_username("ghost")


def salt_fingerprint(salt: str) -> str:
    """A short value that identifies WHICH salt was used without revealing it."""
    return hmac.new(salt.encode("utf-8"), b"aieve-salt-check", hashlib.sha256).hexdigest()[:12]