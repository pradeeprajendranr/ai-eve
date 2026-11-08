"""Test setup: tests must not depend on the developer's real .env or config files.

- An EMPTY pseudonym salt is set before anything imports AIEVE's privacy module, so its .env loader
  (which never overrides a variable that already exists) cannot switch tests to the real salt.
- An EMPTY teams file setting turns team scoping off, so a real config/teams.yaml cannot change
  what the tests see. Scoping tests point AIEVE_TEAMS_FILE at their own file.
- The login lockout starts every test empty.
"""
import os

os.environ["AIEVE_PSEUDONYM_SALT"] = ""
os.environ["AIEVE_TEAMS_FILE"] = ""

import pytest


@pytest.fixture(autouse=True)
def _reset_login_lockout():
    try:
        from api import main
    except Exception:            # the API is not needed by every test
        yield
        return
    main.limiter.reset()
    yield