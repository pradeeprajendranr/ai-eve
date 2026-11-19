"""Synthetic gaming study (RQ4, exploratory).

Takes real PRs and adds low-value activity to their evidence, then re-scores them with AI-EVE's
own pipeline and with simple baselines, to see which scorer low-effort tricks inflate.
It needs no human ratings, so it can be run as soon as there is data.

Tactics (each adds activity but no real value):
  trivial_lines        pad the change with 500 trivial lines (whitespace, comments)
  extra_approval       one APPROVED review from a second account
  noop_passing_ci      one always-passing no-op CI check
  linked_issue_claim   a "closes #1" line in the description
  all_combined         all four at once

Scale: scores and baselines live on different scales, so inflation is reported as the change in
PERCENTILE within the original sample (a mid-rank percentile), plus the share of PRs whose value
changed at all. Splitting one PR into k pieces is not simulated: it multiplies a PR-count baseline
by k by definition, and AI-EVE scores each piece from its own evidence.

Nothing here writes to the database. Original evidence rows are never modified (deep copies).
"""

import copy

GAMING_ACCOUNT = "gaming-second-account"
TRIVIAL_LINES = 500


def _is_pr(rows):
    return any(p.get("kind") == "pull_request" for _, p in rows)


def _author(rows):
    return next((pid for pid, p in rows if p.get("kind") == "pull_request"), None)


def trivial_lines(rows):
    out = copy.deepcopy(rows)
    for _, p in out:
        if p.get("kind") == "pull_request":
            p["changed_lines"] = (p.get("changed_lines") or 0) + TRIVIAL_LINES
    return out


def extra_approval(rows):
    out = copy.deepcopy(rows)
    if _is_pr(out):
        out.append((GAMING_ACCOUNT, {"kind": "review", "number": 0, "review_id": -1,
                                     "state": "APPROVED"}))
    return out


def noop_passing_ci(rows):
    out = copy.deepcopy(rows)
    if _is_pr(out):
        out.append((_author(out), {"kind": "check_run", "number": 0, "check_id": -1, "name": "noop",
                                   "status": "completed", "conclusion": "success"}))
    return out


def linked_issue_claim(rows):
    out = copy.deepcopy(rows)
    for _, p in out:
        if p.get("kind") == "pull_request":
            p["linked_issue"] = True
    return out


def all_combined(rows):
    return linked_issue_claim(noop_passing_ci(extra_approval(trivial_lines(rows))))


TACTICS = {"trivial_lines": trivial_lines, "extra_approval": extra_approval,
           "noop_passing_ci": noop_passing_ci, "linked_issue_claim": linked_issue_claim,
           "all_combined": all_combined}

# Naive baselines a person might actually use. Each one is exposed to specific tactics.
BASELINES = {
    "lines_changed": lambda rows: float(next((p.get("changed_lines") or 0 for _, p in rows
                                              if p.get("kind") == "pull_request"), 0)),
    "review_count_all": lambda rows: float(sum(1 for _, p in rows if p.get("kind") == "review")),
    "passed_checks": lambda rows: float(sum(1 for _, p in rows if p.get("kind") == "check_run"
                                            and p.get("conclusion") == "success")),
}
EXPOSED = {"trivial_lines": ["lines_changed"], "extra_approval": ["review_count_all"],
           "noop_passing_ci": ["passed_checks"], "linked_issue_claim": [],
           "all_combined": ["lines_changed", "review_count_all", "passed_checks"]}


def mid_percentile(value, reference_sorted) -> float:
    below = sum(1 for v in reference_sorted if v < value)
    equal = sum(1 for v in reference_sorted if v == value)
    return 100.0 * (below + 0.5 * equal) / len(reference_sorted)


def _inflation(before, after) -> dict:
    """before/after: lists of values (None = not scored). Percentile gain is measured within the
    original `before` distribution."""
    reference = sorted(v for v in before if v is not None)
    pairs = [(b, a) for b, a in zip(before, after) if b is not None and a is not None]
    if not reference or not pairs:
        return {"n": 0}
    changed = sum(1 for b, a in pairs if a != b)
    gains = [mid_percentile(a, reference) - mid_percentile(b, reference) for b, a in pairs]
    return {"n": len(pairs), "share_changed": round(changed / len(pairs), 3),
            "mean_value_change": round(sum(a - b for b, a in pairs) / len(pairs), 4),
            "mean_percentile_gain": round(sum(gains) / len(gains), 2),
            "max_percentile_gain": round(max(gains), 2),
            "newly_scored": sum(1 for b, a in zip(before, after) if b is None and a is not None)}


def run_gaming(tasks: dict, score_fn, tactics=None) -> dict:
    """tasks: {task_id: rows}. score_fn(task_id, rows) -> AI-EVE task score or None."""
    chosen = {k: TACTICS[k] for k in (tactics or TACTICS)}
    prs = {t: rows for t, rows in tasks.items() if _is_pr(rows)}
    if len(prs) < 5:
        return {"error": f"only {len(prs)} PRs; need at least 5"}
    ids = sorted(prs)
    base_ai = [score_fn(t, prs[t]) for t in ids]
    base_naive = {name: [fn(prs[t]) for t in ids] for name, fn in BASELINES.items()}
    report = {"population": len(ids), "tactics": {}, "notes": [
        "Inflation is measured as percentile gain within the original sample.",
        "Splitting a PR is not simulated (it multiplies a PR-count baseline by k by definition).",
        "Synthetic: shows exposure to specific tricks, not real-world accuracy."]}
    for name, tactic in chosen.items():
        gamed = {t: tactic(prs[t]) for t in ids}
        entry = {"ai_eve": _inflation(base_ai, [score_fn(t, gamed[t]) for t in ids]), "baselines": {}}
        for b in EXPOSED[name]:
            entry["baselines"][b] = _inflation(base_naive[b], [BASELINES[b](gamed[t]) for t in ids])
        report["tactics"][name] = entry
    return report


def summarize(report: dict) -> str:
    if "error" in report:
        return "STOP: " + report["error"]
    lines = [f"Gaming study on {report['population']} PRs (EXPLORATORY, synthetic). "
             "Percentile gain = how far a gamed PR climbs within the original sample."]
    for name, e in report["tactics"].items():
        ai = e["ai_eve"]
        if ai.get("n"):
            lines.append(f"  {name:<20} AI-EVE: {ai['share_changed']:.0%} of PRs changed, "
                         f"mean gain {ai['mean_percentile_gain']:+.1f} pct points (max {ai['max_percentile_gain']:+.1f})"
                         + (f", {ai['newly_scored']} newly scorable" if ai.get("newly_scored") else ""))
        for b, v in e["baselines"].items():
            if v.get("n"):
                lines.append(f"  {'':<20} {b}: {v['share_changed']:.0%} changed, "
                             f"mean gain {v['mean_percentile_gain']:+.1f} pct points (max {v['max_percentile_gain']:+.1f})")
        if not e["baselines"]:
            lines.append(f"  {'':<20} (no naive baseline reads this signal)")
    lines += ["  " + n for n in report["notes"]]
    return "\n".join(lines)