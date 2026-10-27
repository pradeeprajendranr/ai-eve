"""Combine verifier results into one explainable task score.

Task score = sum(w*c*v) / sum(w*c), over evidence types that have a result.
Gaps (v is None) are left out of the average and listed, never counted as zero.
"""

from pathlib import Path

import yaml

PROFILE_DIR = Path(__file__).parent / "profiles"


def load_profile(name: str = "developer") -> dict:
    """Load a scoring profile (weights live in YAML, never in code)."""
    with open(PROFILE_DIR / f"{name}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def score_task(results: dict, profile: dict) -> dict:
    """results maps evidence type -> (verification, confidence, explanation)."""
    weights = profile["weights"]
    total_w = sum(weights.values())

    used, gaps = [], []
    for name, w in weights.items():
        v, c, note = results.get(name, (None, 0.0, "no verifier result"))
        if v is None:
            gaps.append((name, note))
        else:
            used.append((name, w, v, c, note))

    den = sum(w * c for _, w, _, c, _ in used)
    confidence = round(den / total_w, 3) if total_w else 0.0
    min_conf = profile.get("min_confidence", 0.3)

    if den == 0:
        lines = ["No usable evidence: score not computed."]
        lines += [f"- {n}: GAP ({note})" for n, note in gaps]
        return {"score": None, "confidence": confidence, "low_evidence": True,
                "gaps": [n for n, _ in gaps], "explanation": "\n".join(lines),
                "profile_version": profile.get("version")}

    score = sum(w * c * v for _, w, v, c, _ in used) / den
    lines = [f"Task score {score:.2f} (evidence confidence {confidence:.2f})."]
    for name, w, v, c, note in used:
        share = w * c / den
        lines.append(f"- {name}: v={v:.2f}, c={c:.2f}, weight={w}, "
                     f"{share:.0%} of the score. {note}")
    for name, note in gaps:
        lines.append(f"- {name}: GAP, left out of the average. {note}")

    return {"score": round(score, 3), "confidence": confidence,
            "low_evidence": confidence < min_conf,
            "gaps": [n for n, _ in gaps], "explanation": "\n".join(lines),
            "profile_version": profile.get("version")}