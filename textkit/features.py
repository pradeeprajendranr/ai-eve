"""Turn a document's text into privacy-preserving features.

Only these features are stored, never the text itself:
  - statistics (length, structure, placeholder hits)
  - a content hash (exact-duplicate detection)
  - a MinHash sketch of word 5-grams (near-duplicate / copy detection)
  - a hashed bag-of-words vector (topical similarity with the task text)
All hashing is deterministic (blake2b), so features are comparable across runs and machines.
(Python's built-in hash() is randomized per run and must not be used here.)
"""

import hashlib
import math
import re
from collections import Counter

TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset("""a about above after again all also am an and any are as at be because been
before being below between both but by can could did do does doing down during each few for from
further had has have having he her here hers him his how i if in into is it its just me more most my
no nor not of off on once only or other our out over own same she should so some such than that the
their them then there these they this those through to too under until up very was we were what when
where which while who whom why will with you your""".split())

PLACEHOLDERS = ("lorem ipsum", "tbd", "todo", "your text here", "coming soon",
                "placeholder", "fill in", "to be written", "to be done")

_P = (1 << 61) - 1          # prime for the MinHash permutations
MINHASH_SIZE = 64
SHINGLE_WORDS = 5
VECTOR_DIMS = 1024
VECTOR_KEEP = 256           # keep only the strongest terms, so stored vectors stay small
MAX_TOKENS = 20000          # cap work on very long documents


def _h64(text: str) -> int:
    return int.from_bytes(hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest(), "big")


_COEFFS = [((_h64(f"a{i}") % (_P - 1)) + 1, _h64(f"b{i}") % _P) for i in range(MINHASH_SIZE)]


def tokenize(text: str) -> list:
    return TOKEN_RE.findall((text or "").lower())[:MAX_TOKENS]


def minhash(tokens: list):
    """MinHash signature of word 5-grams, or None when the text is too short to compare."""
    if len(tokens) < SHINGLE_WORDS:
        return None
    shingles = {_h64(" ".join(tokens[i:i + SHINGLE_WORDS]))
                for i in range(len(tokens) - SHINGLE_WORDS + 1)}
    return [min((a * x + b) % _P for x in shingles) for a, b in _COEFFS]


def jaccard_estimate(sig_a, sig_b):
    """Estimated overlap (0-1) of two documents from their sketches, or None if unavailable."""
    if not sig_a or not sig_b or len(sig_a) != len(sig_b):
        return None
    return sum(x == y for x, y in zip(sig_a, sig_b)) / len(sig_a)


def hashed_vector(tokens: list):
    """Sparse, L2-normalised bag of words and word pairs, as {'i': [...], 'w': [...]}."""
    words = [t for t in tokens if t not in STOPWORDS and len(t) > 1]
    terms = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
    weights = {}
    for term, count in Counter(terms).items():
        h = _h64(term)
        sign = 1.0 if (h >> 63) & 1 else -1.0          # signed hashing: collisions cancel out
        idx = h % VECTOR_DIMS
        weights[idx] = weights.get(idx, 0.0) + sign * (1.0 + math.log(count))
    top = sorted(weights.items(), key=lambda kv: -abs(kv[1]))[:VECTOR_KEEP]
    norm = math.sqrt(sum(w * w for _, w in top)) or 1.0
    return {"i": [i for i, _ in top], "w": [round(w / norm, 4) for _, w in top]}


def cosine(vec_a, vec_b):
    """Cosine similarity of two stored vectors, or None if either is missing or empty."""
    if not vec_a or not vec_b or not vec_a.get("i") or not vec_b.get("i"):
        return None
    a = dict(zip(vec_a["i"], vec_a["w"]))
    dot = sum(a.get(i, 0.0) * w for i, w in zip(vec_b["i"], vec_b["w"]))
    na = math.sqrt(sum(w * w for w in vec_a["w"]))
    nb = math.sqrt(sum(w * w for w in vec_b["w"]))
    return dot / (na * nb) if na and nb else None


def build_features(text: str) -> dict:
    """Everything the document verifier needs, with the text itself discarded."""
    text = text or ""
    tokens = tokenize(text)
    head = tokens[:200]                      # type-token ratio on a fixed window
    lowered = text.lower()
    return {
        "sha256": hashlib.sha256(" ".join(tokens).encode("utf-8")).hexdigest(),
        "word_count": len(tokens),
        "unique_ratio": round(len(set(head)) / len(head), 3) if head else 0.0,
        "headings": len(re.findall(r"(?m)^\s{0,3}#{1,6}\s+\S", text)),
        "list_items": len(re.findall(r"(?m)^\s*(?:[-*+]|\d+[.)])\s+\S", text)),
        "code_blocks": text.count("```") // 2,
        "placeholder_hits": sum(len(re.findall(r"\b" + re.escape(p) + r"\b", lowered))
                                for p in PLACEHOLDERS),
        "minhash": minhash(tokens),
        "vector": hashed_vector(tokens),
    }


def task_features(text: str) -> dict:
    """The task's own text (PR title and description) as a vector, for the relevance check."""
    tokens = tokenize(text)
    return {"task_vector": hashed_vector(tokens), "task_words": len(tokens)}