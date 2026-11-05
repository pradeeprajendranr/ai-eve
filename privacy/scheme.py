"""Guard against mixing pseudonym schemes, and the one-time rebuild when the scheme changes.

If some person IDs were made with one salt (or none) and others with another, every person
would be split into two identities. The database therefore remembers which scheme built it
(in the audit log) and the sync refuses to run under a different one.
"""

import json

from sqlalchemy import MetaData, Table, delete, inspect, select

from privacy.pseudonyms import get_salt, salt_fingerprint
from scoring import store


class SchemeMismatch(RuntimeError):
    """The configured pseudonym scheme differs from the one the database was built with."""


LEGACY = ("The database already holds person IDs made WITHOUT a secret salt, but a salt is now "
          "configured. Mixing them would split every person into two identities. Either remove "
          "AIEVE_PSEUDONYM_SALT from .env to keep the old IDs, or run "
          "`python scripts/rebuild_pseudonyms.py --yes` to re-create the data under the salt "
          "(a backup is made first).")
CHANGED = ("AIEVE_PSEUDONYM_SALT does not match the one this database was built with (it was "
           "changed, added or removed). Restore the original value, or run "
           "`python scripts/rebuild_pseudonyms.py --yes` to start over under the current setting.")


def current_scheme() -> dict:
    salt = get_salt()
    return {"salted": bool(salt), "fingerprint": salt_fingerprint(salt) if salt else None}


def _tables(session, *names):
    metadata, conn = MetaData(), session.connection()
    return [Table(name, metadata, autoload_with=conn) for name in names]


def _recorded(session):
    (audit,) = _tables(session, "audit_log")
    row = session.execute(select(audit).where(audit.c.action == "pseudonym_scheme")
                          .order_by(audit.c.id.desc()).limit(1)).mappings().first()
    if row is None:
        return None
    details = row["details"]
    return json.loads(details) if isinstance(details, str) else details


def _record(session, scheme: dict, actor: str = "system"):
    (audit,) = _tables(session, "audit_log")
    store._audit(session, audit, actor, "pseudonym_scheme", "all", scheme)


def check_scheme(session, actor: str = "system") -> str:
    """Returns 'initialized' (first run) or 'ok'; raises SchemeMismatch otherwise."""
    scheme = current_scheme()
    recorded = _recorded(session)
    if recorded is None:
        (evidence,) = _tables(session, "evidence")
        has_data = session.execute(select(evidence.c.id).limit(1)).first() is not None
        if has_data and scheme["salted"]:
            raise SchemeMismatch(LEGACY)              # old data was made without a salt
        _record(session, scheme, actor)
        session.commit()
        return "initialized"
    if recorded.get("salted") == scheme["salted"] and recorded.get("fingerprint") == scheme["fingerprint"]:
        return "ok"
    raise SchemeMismatch(CHANGED)


def rebuild(session, actor: str = "system") -> dict:
    """Throw away everything derived from person IDs so it can be collected again under the
    current salt. Kept: tasks (and their manager deadlines), manager overrides, the audit log.
    Returns what was removed. The caller should back the database up first."""
    if not get_salt():
        raise ValueError("Set AIEVE_PSEUDONYM_SALT in .env first; rebuilding without a salt changes nothing.")
    evidence, people, scores = _tables(session, "evidence", "people", "scores")
    counts = {"evidence": session.execute(delete(evidence)).rowcount,
              "scores": session.execute(delete(scores).where(scores.c.profile_version != store.OVERRIDE_VERSION)).rowcount,
              "people": session.execute(delete(people)).rowcount}
    if inspect(session.connection()).has_table("person_identity_map"):
        (identity,) = _tables(session, "person_identity_map")
        counts["person_identity_map"] = session.execute(delete(identity)).rowcount
    (audit,) = _tables(session, "audit_log")
    store._audit(session, audit, actor, "rebuild_pseudonyms", "all", counts)
    _record(session, current_scheme(), actor)
    session.commit()
    return counts