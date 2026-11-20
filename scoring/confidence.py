"""Read a task score's confidence and low-evidence flag.

Since the "scores confidence" migration these are real columns on the scores table. Rows written
before it have NULL there, and a database that was never migrated has no such columns at all, so
every reader falls back to the explanation text exactly as before. The explanation text itself is
unchanged (it still starts with "[LOW EVIDENCE]" when the evidence was thin), so anything that reads
the text, such as the API and the dashboard, keeps working.
"""

LOW_PREFIX = "[LOW EVIDENCE]"


def is_low_evidence(row) -> bool:
    """The stored flag when there is one, else the prefix of the explanation."""
    stored = row.get("low_evidence")
    if stored is not None:
        return bool(stored)
    return (row.get("explanation") or "").startswith(LOW_PREFIX)


def read_confidence(row, overridden: bool, parse_text) -> float:
    """The stored confidence when there is one, else `parse_text(explanation, overridden)`.
    A manager-confirmed score always goes through `parse_text`, which counts it fully."""
    if overridden:
        return parse_text(row.get("explanation"), True)
    stored = row.get("confidence")
    if stored is not None:
        return float(stored)
    return parse_text(row.get("explanation"), False)