"""Verify screenshot evidence: is it readable, related to the task, and not a reused picture?

Works only on stored features (see textkit/imagekit.py), never on images or on text read
from them. A task with no screenshots is a GAP, not a failure.

A screenshot cannot prove the work was done, only that a related picture was attached, so its
confidence is capped at 0.7. How one screenshot is scored:
  credit    = weighted average of RELEVANCE (does the text on screen match the task?) and
              LEGIBILITY (is there readable text at all?)
  condition = ORIGINALITY (not the same picture as an earlier screenshot on another task)
              scales the credit down. A blank image earns nothing.
If OCR was not available, the text signals are unknown: the credit is a neutral 0.5 at the
lowest confidence, and only reuse is really checked.
"""

from textkit.features import cosine
from textkit.imagekit import hamming

DEFAULTS = {
    "relevance_low": 0.03,     # similarity of on-screen text to the task at or below this = unrelated
    "relevance_high": 0.20,    # at or above this = clearly related
    "min_words": 8,            # words of readable text for full legibility credit
    "reuse_close": 6,          # perceptual-hash difference (of 64 bits) at or below this = same picture
    "reuse_far": 12,           # at or above this = a different picture
    "max_shots": 3,            # screenshots counted per task
}
WEIGHTS = {"relevance": 0.7, "legibility": 0.3}


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _legibility(p: dict, cfg: dict):
    words = p.get("ocr_words")
    if words is None:
        return None
    return _clamp(words / cfg["min_words"]), f"{words} word(s) read from the image"


def _relevance(p: dict, cfg: dict):
    if (p.get("ocr_words") or 0) < 3:
        return None
    sim = cosine(p.get("vector"), p.get("task_vector"))
    if sim is None:
        return None
    sim = max(sim, 0.0)
    span = cfg["relevance_high"] - cfg["relevance_low"]
    return _clamp((sim - cfg["relevance_low"]) / span), f"on-screen text matches the task {sim:.2f}"


def _reuse(shot: dict, index: list, cfg: dict):
    """Compare with EARLIER screenshots attached to OTHER tasks."""
    p = shot["payload"]
    best, same_author = 64, False
    for other in index:
        if other["task_id"] == shot["task_id"] or not other["timestamp"] < shot["timestamp"]:
            continue
        if p.get("sha256") and other.get("sha256") == p["sha256"]:
            distance = 0
        elif p.get("dhash") and other.get("dhash"):
            distance = hamming(p["dhash"], other["dhash"])
        else:
            continue
        if distance < best:
            best, same_author = distance, other["person_id"] == shot["person_id"]
    close, far = cfg["reuse_close"], cfg["reuse_far"]
    v = _clamp((best - close) / (far - close))
    if same_author:
        v = 1.0 - 0.5 * (1.0 - v)             # reusing your own screenshot is a milder issue
    if best >= far:
        return v, "no earlier screenshot looks the same"
    whose = "the same author's" if same_author else "another author's"
    return v, f"looks like an earlier screenshot on another task ({whose}, {best}/64 bits differ)"


def verify_screenshot(shot: dict, index: list, cfg: dict = None):
    """shot = {'task_id', 'person_id', 'timestamp', 'payload'}.
    Returns (verification 0-1, confidence 0-1, explanation)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    p = shot["payload"]
    if p.get("blank"):
        return 0.0, 0.8, "blank or near-uniform image: nothing to verify"

    signals = {"relevance": _relevance(p, cfg), "legibility": _legibility(p, cfg)}
    credit = {k: s for k, s in signals.items() if s is not None}
    reuse = _reuse(shot, index, cfg)
    parts = [f"{k} {s[0]:.2f} ({s[1]})" for k, s in credit.items()]
    if credit:
        credit_w = sum(WEIGHTS[k] for k in credit)
        v = sum(WEIGHTS[k] * s[0] for k, s in credit.items()) / credit_w
        c = 0.3 + 0.4 * credit_w                                  # never above 0.7
        if "relevance" in credit and p.get("task_words", 0) < 8:
            c -= 0.1                                              # short task text: weak yardstick
    else:
        v, c = 0.5, 0.3
        parts.append("text could not be read, so only reuse was checked")
    v *= 0.3 + 0.7 * reuse[0]                                     # condition: original picture
    parts.append(f"reuse {reuse[0]:.2f} ({reuse[1]})")
    return round(v, 2), round(c, 2), "; ".join(parts)


def verify_screenshots(shots: list, index: list, cfg: dict = None):
    """One result for a task from all its screenshots. No screenshots = an evidence gap."""
    cfg = {**DEFAULTS, **(cfg or {})}
    if not shots:
        return None, 0.0, "No screenshot evidence for this task."
    chosen = shots[:cfg["max_shots"]]
    results = [verify_screenshot(s, index, cfg) for s in chosen]
    v = sum(r[0] for r in results) / len(results)
    c = sum(r[1] for r in results) / len(results)
    lines = [f"#{i + 1}: v={r[0]:.2f}, c={r[1]:.2f} ({r[2]})" for i, r in enumerate(results)]
    return round(v, 2), round(c, 2), f"{len(results)} screenshot(s). " + " | ".join(lines)