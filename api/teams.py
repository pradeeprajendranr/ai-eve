"""Team scoping: which people a team lead may see.

Read from config/teams.yaml (see config/teams.example.yaml). Usernames in the file are turned into
pseudonymous IDs with the current salt, so the database never needs to hold them. No file means
no scoping (every lead sees everyone); a file means a lead sees ONLY the members of the teams
they lead, and a lead listed nowhere sees nobody. Admins are never scoped.
"""

import os
from pathlib import Path

import yaml

from privacy.pseudonyms import get_salt, person_id_for_username, salt_fingerprint

TEAMS_FILE_ENV = "AIEVE_TEAMS_FILE"
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "teams.yaml"

_cache = {"key": None, "teams": None}


def teams_path():
    """The teams file, or None when scoping is switched off. An env value that is set but empty
    turns scoping off (the test suite relies on this)."""
    configured = os.environ.get(TEAMS_FILE_ENV)
    if configured is not None:
        return Path(configured) if configured.strip() else None
    return DEFAULT_PATH


def load_teams():
    """{team: {'leads': {identities}, 'members': {person_ids}}}, or None when there is no file."""
    path = teams_path()
    if path is None or not path.exists():
        return None
    salt = get_salt()
    key = (str(path), path.stat().st_mtime_ns, salt_fingerprint(salt) if salt else None)
    if _cache["key"] == key:
        return _cache["teams"]
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = data.get("teams") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        raise ValueError(f"{path} must contain a 'teams:' mapping (see config/teams.example.yaml).")
    teams = {}
    for name, spec in raw.items():
        spec = spec or {}
        teams[str(name)] = {
            "leads": {str(x) for x in spec.get("leads") or []},
            "members": {person_id_for_username(str(u)) for u in spec.get("members") or []},
        }
    _cache.update(key=key, teams=teams)
    return teams


def lead_scope(identity: str):
    """The person IDs a lead may see, or None for 'no restriction' (no teams file)."""
    teams = load_teams()
    if teams is None:
        return None
    scope = set()
    for team in teams.values():
        if identity in team["leads"]:
            scope |= team["members"]
    return scope