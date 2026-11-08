import os

import pytest

from api import teams
from privacy.pseudonyms import SALT_ENV, person_id_for_username

SALT = "a-long-random-secret-value-123"
YAML = """
teams:
  backend:
    leads: [lead_1]
    members: [Alice, bob]
  frontend:
    leads: [lead_2, lead_1]
    members: [carol]
"""


def write(tmp_path, monkeypatch, text=YAML):
    path = tmp_path / "teams.yaml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv(teams.TEAMS_FILE_ENV, str(path))
    return path


def test_no_file_means_no_scoping(monkeypatch, tmp_path):
    monkeypatch.setenv(teams.TEAMS_FILE_ENV, str(tmp_path / "missing.yaml"))
    assert teams.load_teams() is None and teams.lead_scope("lead_1") is None


def test_an_empty_setting_switches_scoping_off(monkeypatch, tmp_path):
    write(tmp_path, monkeypatch)
    monkeypatch.setenv(teams.TEAMS_FILE_ENV, "")
    assert teams.lead_scope("lead_1") is None


def test_usernames_become_pseudonymous_ids_and_the_file_never_reaches_the_database(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch)
    members = teams.load_teams()["backend"]["members"]
    assert members == {person_id_for_username("alice"), person_id_for_username("bob")}
    assert all(m.startswith("gh_") and "alice" not in m for m in members)


def test_a_lead_sees_their_teams_and_the_union_when_they_lead_several(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch)
    assert teams.lead_scope("lead_2") == {person_id_for_username("carol")}
    assert teams.lead_scope("lead_1") == {person_id_for_username(n) for n in ("alice", "bob", "carol")}


def test_a_lead_listed_nowhere_sees_nobody(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch)
    assert teams.lead_scope("lead_9") == set()


def test_the_salt_decides_the_ids_and_a_salt_change_is_picked_up(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch)
    before = teams.lead_scope("lead_2")
    monkeypatch.setenv(SALT_ENV, SALT)
    after = teams.lead_scope("lead_2")
    assert after == {person_id_for_username("carol", salt=SALT)} and after != before


def test_editing_the_file_takes_effect_without_a_restart(tmp_path, monkeypatch):
    path = write(tmp_path, monkeypatch)
    assert teams.lead_scope("lead_2") == {person_id_for_username("carol")}
    path.write_text("teams:\n  frontend:\n    leads: [lead_2]\n    members: [dave]\n", encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))      # make the change visible
    assert teams.lead_scope("lead_2") == {person_id_for_username("dave")}


def test_a_malformed_file_is_reported_clearly(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, "just: some text\n")
    with pytest.raises(ValueError, match="teams:"):
        teams.load_teams()


def test_empty_teams_and_missing_lists_are_tolerated(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, "teams:\n  solo:\n  half:\n    leads: [lead_1]\n")
    assert teams.lead_scope("lead_1") == set()