"""Statistics for the evaluation, in pure Python (no scipy/numpy needed at runtime).

Spearman (average ranks), Kendall tau-b, seeded percentile bootstrap, a PAIRED bootstrap for the
difference of two correlations on the same items, quadratic-weighted Cohen's kappa and
Krippendorff's alpha (ordinal or interval, missing ratings allowed). The tests check every
function against hard-coded values computed with independent reference implementations.
"""

import math
import random
from collections import Counter


# ------------------------------------------------------------------------------ ranks

def ranks(values) -> list:
    """Average ranks (1-based). Ties share the mean of the ranks they span."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        mean_rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[order[k]] = mean_rank
        i = j + 1
    return out


def pearson(x, y) -> float:
    n = len(x)
    if n != len(y) or n < 2:
        raise ValueError("need two equal-length samples of at least 2 values")
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx == 0 or syy == 0:
        return float("nan")                              # a constant sample has no correlation
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / math.sqrt(sxx * syy)


def spearman(x, y) -> float:
    return pearson(ranks(x), ranks(y))


def kendall_tau_b(x, y) -> float:
    n = len(x)
    if n != len(y) or n < 2:
        raise ValueError("need two equal-length samples of at least 2 values")
    concordant = discordant = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            sign = (x[i] - x[j]) * (y[i] - y[j])
            if sign > 0:
                concordant += 1
            elif sign < 0:
                discordant += 1

    def tied_pairs(values):
        return sum(c * (c - 1) // 2 for c in Counter(values).values())
    total = n * (n - 1) // 2
    denom = math.sqrt((total - tied_pairs(x)) * (total - tied_pairs(y)))
    return float("nan") if denom == 0 else (concordant - discordant) / denom


def fisher_ci(rho: float, n: int, z: float = 1.96, se_factor: float = 1.06):
    """Approximate CI for a Spearman rho (SE = 1.06 / sqrt(n - 3)). Used for planning only."""
    half = z * se_factor / math.sqrt(n - 3)
    centre = math.atanh(rho)
    return math.tanh(centre - half), math.tanh(centre + half)


# -------------------------------------------------------------------------- bootstrap

def _percentile(sorted_values, q):
    """Linear-interpolated percentile (q in 0..1)."""
    if not sorted_values:
        return float("nan")
    position = q * (len(sorted_values) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def bootstrap_ci(statistic, arrays, n_boot: int = 10000, seed=0, level: float = 0.95) -> dict:
    """Percentile bootstrap over items. `arrays` are equal-length lists resampled together.
    Resamples where the statistic is undefined (nan) are dropped and counted."""
    n = len(arrays[0])
    rng = random.Random(f"aieve-boot:{seed}")
    values, skipped = [], 0
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        v = statistic(*[[a[i] for i in idx] for a in arrays])
        if v != v:
            skipped += 1
        else:
            values.append(v)
    values.sort()
    alpha = (1 - level) / 2
    return {"estimate": statistic(*arrays), "lower": _percentile(values, alpha),
            "upper": _percentile(values, 1 - alpha), "n": n, "resamples": len(values),
            "skipped": skipped}


def paired_bootstrap_diff(reference, a, b, statistic=spearman, n_boot: int = 10000, seed=0,
                          level: float = 0.95) -> dict:
    """CI for statistic(a, reference) - statistic(b, reference), resampling the SAME items for
    both (paired). Use it to compare two scorers against the same human ratings."""
    n = len(reference)
    rng = random.Random(f"aieve-paired:{seed}")
    diffs, skipped = [], 0
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        r = [reference[i] for i in idx]
        d = statistic([a[i] for i in idx], r) - statistic([b[i] for i in idx], r)
        if d != d:
            skipped += 1
        else:
            diffs.append(d)
    diffs.sort()
    alpha = (1 - level) / 2
    return {"estimate": statistic(a, reference) - statistic(b, reference),
            "lower": _percentile(diffs, alpha), "upper": _percentile(diffs, 1 - alpha),
            "n": n, "resamples": len(diffs), "skipped": skipped}


# ------------------------------------------------------------------ rater agreement

def weighted_kappa_quadratic(r1, r2, categories=(1, 2, 3, 4, 5)) -> float:
    """Quadratic-weighted Cohen's kappa for two raters over the same items."""
    if len(r1) != len(r2) or not r1:
        raise ValueError("need two equal-length, non-empty rating lists")
    k = len(categories)
    index = {c: i for i, c in enumerate(categories)}
    n = len(r1)
    observed = [[0.0] * k for _ in range(k)]
    for a, b in zip(r1, r2):
        observed[index[a]][index[b]] += 1
    row = [sum(observed[i]) for i in range(k)]
    col = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            weight = ((i - j) / (k - 1)) ** 2
            num += weight * observed[i][j]
            den += weight * row[i] * col[j] / n
    return float("nan") if den == 0 else 1 - num / den


def krippendorff_alpha(ratings, level: str = "ordinal") -> float:
    """Krippendorff's alpha. `ratings` is a list of raters, each a list over items with None for
    a missing rating. level: 'ordinal' or 'interval'."""
    if level not in ("ordinal", "interval"):
        raise ValueError("level must be 'ordinal' or 'interval'")
    n_items = len(ratings[0])
    units = []
    for j in range(n_items):
        values = [r[j] for r in ratings if r[j] is not None]
        if len(values) >= 2:                              # only units with 2+ ratings are pairable
            units.append(values)
    categories = sorted({v for u in units for v in u})
    if len(categories) < 2:
        return float("nan")
    cindex = {c: i for i, c in enumerate(categories)}
    k = len(categories)
    coincidence = [[0.0] * k for _ in range(k)]
    for values in units:
        m = len(values)
        for a in range(m):
            for b in range(m):
                if a != b:
                    coincidence[cindex[values[a]]][cindex[values[b]]] += 1 / (m - 1)
    n_c = [sum(coincidence[i]) for i in range(k)]
    total = sum(n_c)
    if total <= 1:
        return float("nan")

    def delta2(i, j):
        if level == "interval":
            return (categories[i] - categories[j]) ** 2
        lo, hi = (i, j) if i <= j else (j, i)
        return (sum(n_c[lo:hi + 1]) - (n_c[lo] + n_c[hi]) / 2) ** 2

    observed = sum(coincidence[i][j] * delta2(i, j) for i in range(k) for j in range(k))
    expected = sum(n_c[i] * n_c[j] * delta2(i, j) for i in range(k) for j in range(k)) / (total - 1)
    return float("nan") if expected == 0 else 1 - observed / expected