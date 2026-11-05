"""Test setup: tests must not depend on the developer's real .env.

An EMPTY salt is set before anything imports AIEVE's privacy module, so the module's .env loader
(which never overrides a variable that already exists) cannot switch tests to the real salt.
Tests that need a salt set their own with monkeypatch.
"""
import os

os.environ["AIEVE_PSEUDONYM_SALT"] = ""