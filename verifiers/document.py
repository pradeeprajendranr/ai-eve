"""Verify documentation evidence: substance, relevance to the task, copying, freshness.

Works only on the stored features (see textkit/features.py), never on document text.
A task with no documents is a GAP, not a failure: not every task needs a document.

How one document is scored:
  credit     = weighted average of RELEVANCE to the task and FRESHNESS (was it really changed)
  conditions = SUBSTANCE (real content, not empty or filler) and ORIGINALITY (not a copy of an
               earlier document) scale that credit down. They are conditions, not extra credit:
               an empty or copied document cannot earn marks for being recently changed.
"""

from textkit.features import cosine, jaccard_estimate

DEFAULTS = {
    "min_words": 100,          # words needed for full length credit
    "relevance_low": 0.05,     # similarity at or below this = unrelated (0)
    "relevance_high": 0.30,    # similarity at or above this = clearly on topic (1)
    "copy_suspect": 0.50,      # overlap above this starts to lower the copy score
    "copy_certain": 0.90,      # overlap at or above this = copied (0)
    "min_added_lines": 10,     # lines added or changed for full freshness credit
    "max_docs": 3,             # documents counted per task (largest changes first)
}
WEIGHTS = {"relevance": 0.6, "freshness": 0.4}      # the two signals that earn credit


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _substance(p: dict, cfg: dict):
    """Length multiplied by content quality, so 200 words of filler is NOT substantial."""
    words = p.get("word_count", 0)
    if words < 5:
        return 0.0, f"essentially empty ({words} words)"
    v_len = _clamp(words / cfg["min_words"])
    v_var = _clamp((p.get("unique_ratio", 0.0) - 0.15) / 0.30)      # repetitive filler scores low
    hits = p.get("placeholder_hits", 0)
    v_ph = max(0.0, 1.0 - 0.25 * hits)
    structured = p.get("headings", 0) + p.get("list_items", 0) + p.get("code_blocks", 0) > 0
    v_struct = 1.0 if structured else 0.7
    quality = 0.45 * v_var + 0.35 * v_ph + 0.20 * v_struct
    return v_len * quality, (f"{words} words, variety {p.get('unique_ratio', 0):.2f}, "
                             f"{hits} placeholder(s)")


def _relevance(p: dict, cfg: dict):
    sim = cosine(p.get("vector"), p.get("task_vector"))
    if sim is None:
        return None
    sim = max(sim, 0.0)
    span = cfg["relevance_high"] - cfg["relevance_low"]
    return _clamp((sim - cfg["relevance_low"]) / span), f"similarity to the task {sim:.2f}"


def _copy(doc: dict, index: list, cfg: dict):
    """Compare with EARLIER documents at other paths (so edits to the same file never count)."""
    p = doc["payload"]
    best, best_same_author = 0.0, False
    for other in index:
        if other["path"] == p.get("path") or not other["timestamp"] < doc["timestamp"]:
            continue
        if p.get("sha256") and other.get("sha256") == p["sha256"]:
            overlap = 1.0
        else:
            overlap = jaccard_estimate(p.get("minhash"), other.get("minhash")) or 0.0
        if overlap > best:
            best, best_same_author = overlap, other["person_id"] == doc["person_id"]
    lo, hi = cfg["copy_suspect"], cfg["copy_certain"]
    v = 1.0 if best <= lo else 0.0 if best >= hi else 1.0 - (best - lo) / (hi - lo)
    if best_same_author:
        v = 1.0 - 0.5 * (1.0 - v)             # reusing your own template is a milder issue
    if best <= lo:
        return v, "no earlier document is similar"
    whose = "the same author's" if best_same_author else "another author's"
    return v, f"{best:.0%} overlap with an earlier document ({whose})"


def _freshness(p: dict, cfg: dict):
    added = p.get("additions", 0) or 0
    return _clamp(added / cfg["min_added_lines"]), f"{added} line(s) added or changed"


def verify_document(doc: dict, index: list, cfg: dict = None):
    """doc = {'person_id', 'timestamp', 'payload'}; index = every known document sketch.
    Returns (verification 0-1, confidence 0-1, explanation)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    p = doc["payload"]
    signals = {
        "substance": _substance(p, cfg),
        "relevance": _relevance(p, cfg),
        "copy": _copy(doc, index, cfg),
        "freshness": _freshness(p, cfg),
    }
    credit = {k: signals[k] for k in WEIGHTS if signals[k] is not None}
    credit_w = sum(WEIGHTS[k] for k in credit)
    v = sum(WEIGHTS[k] * s[0] for k, s in credit.items()) / credit_w
    v *= 0.1 + 0.9 * signals["substance"][0]      # condition: real content
    v *= 0.3 + 0.7 * signals["copy"][0]           # condition: original work
    c = 0.3 + 0.6 * credit_w / sum(WEIGHTS.values())
    if "relevance" in credit and p.get("task_words", 0) < 8:
        c -= 0.1                                  # a very short task description is a weak yardstick
    parts = [f"{k} {s[0]:.2f} ({s[1]})" for k, s in signals.items() if s is not None]
    if signals["relevance"] is None:
        parts.append("relevance unknown (no task text)")
    return round(v, 2), round(c, 2), "; ".join(parts)


def verify_documents(docs: list, index: list, cfg: dict = None):
    """One result for a task from all its documents. No documents = an evidence gap."""
    cfg = {**DEFAULTS, **(cfg or {})}
    if not docs:
        return None, 0.0, "No document evidence for this task."
    chosen = sorted(docs, key=lambda d: -(d["payload"].get("additions", 0) or 0))[:cfg["max_docs"]]
    results = [(d["payload"].get("path", "?"), *verify_document(d, index, cfg)) for d in chosen]
    v = sum(r[1] for r in results) / len(results)
    c = sum(r[2] for r in results) / len(results)
    lines = [f"{path}: v={rv:.2f}, c={rc:.2f} ({note})" for path, rv, rc, note in results]
    return round(v, 2), round(c, 2), f"{len(results)} document(s). " + " | ".join(lines)