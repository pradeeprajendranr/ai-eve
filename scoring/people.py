"""Person-level results. Two separate numbers, never one:

  WORK QUALITY       a person's own task scores, averaged with weights for how hard each task was
                     and how sure we are of its score. Shown as a RANGE, and withheld ("not enough
                     evidence") when the person has too few scored tasks.
  TEAM CONTRIBUTION  how much a person helped OTHER people's pull requests get done, from the
                     reviews they gave. Harder PRs and more substantive reviews count for more;
                     the index levels off, so sheer volume cannot dominate.

Nothing here ranks people: close results are not meaningful differences, and the output says so.
Everything is computed from stored scores and evidence metadata, never from text.
"""

import hashlib
import math
import random
import re
from privacy.pseudonyms import ghost_id

DEFAULTS = {
    "min_tasks": 3,                  # scored tasks needed before a work-quality number is shown
    "min_reviewed_prs": 3,           # reviewed PRs needed before a contribution index is shown
    "interval": 0.8,                 # share of bootstrap results inside the shown range
    "bootstrap": 1000,
    "review_scale": 5.0,             # review points at which the contribution index reaches ~63%
    "review_weights": {"approved": 1.0, "changes_requested": 1.2, "commented": 0.5},
    "rubber_stamp_words": 20,        # a review with less text than this counts for less
    "max_difficulty_lines": 1000,    # changed lines at which size difficulty is at its maximum
}
GHOST_ID = ghost_id()                                       # deleted accounts: not a person
_CONFIDENCE = re.compile(r"evidence confidence (\d+(?:\.\d+)?)")


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def settings(user_cfg=None) -> dict:
    cfg = {**DEFAULTS, **(user_cfg or {})}
    cfg["review_weights"] = {**DEFAULTS["review_weights"],
                             **((user_cfg or {}).get("review_weights") or {})}
    return cfg


def parse_confidence(explanation, overridden: bool = False) -> float:
    """How sure the engine was of a task score, read from its explanation text.
    A manager-confirmed score counts fully; an unreadable explanation counts half."""
    if overridden:
        return 1.0
    match = _CONFIDENCE.search(explanation or "")
    return float(match.group(1)) if match else 0.5


def task_difficulty(payloads: list, cfg: dict = None) -> float:
    """A proxy between 0.5 and 2.0 from the size of the change and the rounds of requested
    changes. A weak proxy by nature (lines can be padded), so it is configurable and the
    evaluation should test how much it matters."""
    cfg = settings(cfg)
    pr = next((p for p in payloads if p.get("kind") == "pull_request"), None)
    lines = pr.get("changed_lines") if pr else None
    if lines is None:
        size = 0.5                                   # unknown size: neutral
    else:
        size = _clamp(math.log10(1 + lines) / math.log10(1 + cfg["max_difficulty_lines"]))
    rounds = sum(1 for p in payloads if p.get("kind") == "review" and p.get("state") == "CHANGES_REQUESTED")
    return round(0.5 + 1.0 * size + 0.5 * _clamp(rounds / 3), 3)


def review_weight(payload: dict, cfg: dict = None) -> float:
    """Value of one review: its kind, scaled down when there is hardly any text (a bare 'LGTM')."""
    cfg = settings(cfg)
    base = cfg["review_weights"].get(str(payload.get("state") or "").lower(), 0.0)
    words = payload.get("body_words")
    substance = 0.8 if words is None else 0.6 + 0.4 * _clamp(words / cfg["rubber_stamp_words"])
    return base * substance


def review_contributions(reviewed_tasks: list, cfg: dict = None) -> dict:
    """reviewed_tasks: [{task_id, owner, difficulty, reviews: [{reviewer, state, body_words,
    reviewer_is_bot}]}]. Self-reviews, bots and deleted accounts earn nothing. Several reviews
    by one person on one PR count once in full plus a little for follow-ups."""
    cfg = settings(cfg)
    out = {}
    for task in reviewed_tasks:
        by_reviewer = {}
        for review in task["reviews"]:
            who = review["reviewer"]
            if who == task["owner"] or who == GHOST_ID or review.get("reviewer_is_bot"):
                continue
            by_reviewer.setdefault(who, []).append(review_weight(review, cfg))
        for who, weights in by_reviewer.items():
            weights = sorted((w for w in weights if w > 0), reverse=True)
            if not weights:
                continue
            points = (weights[0] + 0.2 * sum(weights[1:3])) * task["difficulty"]
            entry = out.setdefault(who, {"points": 0.0, "prs": 0, "reviews": 0, "breakdown": []})
            entry["points"] += points
            entry["prs"] += 1
            entry["reviews"] += len(weights)
            entry["breakdown"].append({"task_id": task["task_id"], "points": round(points, 3),
                                       "difficulty": task["difficulty"]})
    return out


def _interval(scores: list, weights: list, cfg: dict, person_id: str):
    """Bootstrap range of the weighted mean (repeatable: seeded from the person's id)."""
    seed = int.from_bytes(hashlib.blake2b(person_id.encode(), digest_size=8).digest(), "big")
    rng = random.Random(seed)
    n = len(scores)
    estimates = []
    for _ in range(cfg["bootstrap"]):
        picks = rng.choices(range(n), k=n)
        total = sum(weights[i] for i in picks)
        estimates.append(sum(weights[i] * scores[i] for i in picks) / total)
    estimates.sort()
    tail = (1 - cfg["interval"]) / 2
    return (round(estimates[int(tail * (len(estimates) - 1))], 3),
            round(estimates[int((1 - tail) * (len(estimates) - 1))], 3))


def summarize_people(scored_tasks: list, reviewed_tasks: list, cfg: dict = None) -> list:
    """scored_tasks: [{task_id, owner, score, confidence, difficulty, counted}].
    Returns one summary per person, ordered by how much evidence there is (not by result)."""
    cfg = settings(cfg)
    contributions = review_contributions(reviewed_tasks, cfg)
    people = {t["owner"] for t in scored_tasks if t["owner"]} | set(contributions)
    people.discard(GHOST_ID)

    summaries = []
    for person in people:
        own = [t for t in scored_tasks if t["owner"] == person]
        counted = [t for t in own if t["counted"]]
        weights = [t["difficulty"] * max(t["confidence"], 0.05) for t in counted]
        scores = [t["score"] for t in counted]

        quality, interval, breakdown = None, None, []
        if len(counted) >= cfg["min_tasks"]:
            quality = round(sum(w * s for w, s in zip(weights, scores)) / sum(weights), 3)
            interval = _interval(scores, weights, cfg, person)
            total = sum(weights)
            breakdown = sorted(
                ({"task_id": t["task_id"], "score": t["score"], "difficulty": t["difficulty"],
                  "confidence": round(t["confidence"], 2), "weight_share": round(w / total, 3)}
                 for t, w in zip(counted, weights)), key=lambda b: -b["weight_share"])

        given = contributions.get(person, {"points": 0.0, "prs": 0, "reviews": 0, "breakdown": []})
        enough_reviews = given["prs"] >= cfg["min_reviewed_prs"]
        summaries.append({
            "person_id": person,
            "tasks_counted": len(counted),
            "tasks_total": len(own),
            "work_quality": quality,
            "work_interval": list(interval) if interval else None,
            "work_status": "ok" if quality is not None else
                           f"not enough evidence ({len(counted)} of {cfg['min_tasks']} scored tasks needed)",
            "prs_reviewed": given["prs"],
            "reviews_given": given["reviews"],
            "review_points": round(given["points"], 2),
            "team_contribution": round(1 - math.exp(-given["points"] / cfg["review_scale"]), 3)
                                 if enough_reviews else None,
            "team_status": "ok" if enough_reviews else
                           f"not enough evidence ({given['prs']} of {cfg['min_reviewed_prs']} reviewed PRs needed)",
            "breakdown": breakdown,
            "review_breakdown": sorted(given["breakdown"], key=lambda b: -b["points"]),
        })
    return sorted(summaries, key=lambda s: (-s["tasks_counted"], -s["prs_reviewed"], s["person_id"]))