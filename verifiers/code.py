# Weights per signal (later: move to scoring/profiles/developer.yaml)
WEIGHTS = {"merged": 0.35, "approved": 0.25, "ci_passed": 0.20,
           "linked": 0.10, "nontrivial": 0.10}


def _approved(p):
    """True/False if review info exists, None if unknown."""
    if p.get("approved") is not None:
        return bool(p["approved"])
    if "reviews" in p:  # list of strings or dicts like {"state": "APPROVED"}
        states = [r.get("state") if isinstance(r, dict) else r for r in p["reviews"]]
        return "APPROVED" in states
    return None


def _ci(p):
    """True/False if CI result is final, None if missing or pending."""
    s = p.get("ci_state")
    if s == "success":
        return True
    if s in ("failure", "error"):
        return False
    return None


def verify_code(payload, min_lines=5):
    """Return (verification 0-1 or None, confidence 0-1, explanation)."""
    # Open and unmerged = still in progress: no verdict yet (a gap, not a failure)
    if payload.get("state") == "open" and not payload.get("merged"):
        return None, 0.0, "In progress: pull request is still open, so no verdict yet."
        # Closed without merging (duplicate, abandoned, superseded): not evidence of poor work
    if payload.get("state") == "closed" and payload.get("merged") is False:
        return None, 0.0, "Closed without merging: not counted as a failure."
    signals = {
        "merged": payload.get("merged"),
        "approved": _approved(payload),
        "ci_passed": _ci(payload),
        "linked": bool(payload["linked_issue"]) if "linked_issue" in payload else None,
        "nontrivial": (payload["changed_lines"] >= min_lines)
                      if payload.get("changed_lines") is not None else None,
    }

    # Unknown signals are skipped, not counted as failures
    known = {k: v for k, v in signals.items() if v is not None}
    if not known:
        return None, 0.0, "Evidence gap: no code signals available."

    known_w = sum(WEIGHTS[k] for k in known)
    passed_w = sum(WEIGHTS[k] for k, v in known.items() if v)
    v = round(passed_w / known_w, 2)
    c = round(0.3 + 0.6 * known_w / sum(WEIGHTS.values()), 2)  # more data = more confidence

    passed = [k for k, val in known.items() if val]
    failed = [k for k, val in known.items() if not val]
    unknown = [k for k, val in signals.items() if val is None]
    note = f"Passed: {passed or 'none'}. Failed: {failed or 'none'}."
    if unknown:
        note += f" Unknown: {unknown}."
    return v, c, note