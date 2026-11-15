import math

import pytest

from evaluation import stats as st

X = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
Y = [2, 1, 4, 3, 7, 8, 5, 6, 10, 10]
X2 = [1, 2, 2, 3, 3, 3, 4, 5]
Y2 = [3, 1, 2, 2, 5, 4, 4, 5]
R1 = [1, 2, 3, 4, 5, 3, 2, 4, 5, 1, 3, 3]
R2 = [1, 3, 3, 5, 4, 2, 2, 4, 5, 2, 3, 4]
N = None
ALPHA = [[1, 2, 3, 3, 2, 1, 4, 1, 2, N, N, N],
         [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, N, 3],
         [N, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, N],
         [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, N]]
# Reference values were computed with scipy 1.18 (spearmanr, kendalltau), scikit-learn
# (cohen_kappa_score) and the krippendorff package; they are hard-coded on purpose.


def test_average_ranks():
    assert st.ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]
    assert st.ranks([5, 5, 5]) == [2.0, 2.0, 2.0]
    assert st.ranks([3, 1, 2]) == [3.0, 1.0, 2.0]


def test_spearman_matches_reference_values():
    assert st.spearman(X, Y) == pytest.approx(0.8753839828992931, abs=1e-12)
    assert st.spearman(X2, Y2) == pytest.approx(0.6688022522171364, abs=1e-12)     # with ties


def test_kendall_tau_b_matches_reference_values():
    assert st.kendall_tau_b(X, Y) == pytest.approx(0.7191465199607916, abs=1e-12)
    assert st.kendall_tau_b(X2, Y2) == pytest.approx(0.530722777603022, abs=1e-12)  # with ties


def test_perfect_and_reversed_and_constant():
    assert st.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert st.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert math.isnan(st.spearman([1, 2, 3], [5, 5, 5]))
    assert math.isnan(st.kendall_tau_b([1, 2, 3], [5, 5, 5]))
    for bad in ([], [1]):
        with pytest.raises(ValueError):
            st.spearman(bad, bad)
    with pytest.raises(ValueError):
        st.spearman([1, 2, 3], [1, 2])


def test_weighted_kappa_matches_reference():
    assert st.weighted_kappa_quadratic(R1, R2) == pytest.approx(0.8421052631578947, abs=1e-12)
    assert st.weighted_kappa_quadratic(R1, R1) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        st.weighted_kappa_quadratic([], [])


def test_krippendorff_alpha_matches_reference_with_missing_ratings():
    assert st.krippendorff_alpha(ALPHA, "ordinal") == pytest.approx(0.8153875037548814, abs=1e-12)
    assert st.krippendorff_alpha(ALPHA, "interval") == pytest.approx(0.8491071428571428, abs=1e-12)


def test_krippendorff_edge_cases():
    same = [[1, 2, 3, 4], [1, 2, 3, 4]]
    assert st.krippendorff_alpha(same) == pytest.approx(1.0)
    assert math.isnan(st.krippendorff_alpha([[3, 3, 3], [3, 3, 3]]))       # one category only
    assert math.isnan(st.krippendorff_alpha([[1, N, N], [N, 2, N]]))        # nothing pairable
    with pytest.raises(ValueError):
        st.krippendorff_alpha(same, "nominal")


def test_fisher_ci_matches_the_protocol_power_table():
    lo, hi = st.fisher_ci(0.5, 100)
    assert (round(lo, 2), round(hi, 2)) == (0.33, 0.64)
    lo, hi = st.fisher_ci(0.5, 60)
    assert (round(lo, 2), round(hi, 2)) == (0.27, 0.68)


def test_bootstrap_is_deterministic_for_a_seed_and_differs_between_seeds():
    a = st.bootstrap_ci(st.spearman, [X, Y], n_boot=300, seed=1)
    assert a == st.bootstrap_ci(st.spearman, [X, Y], n_boot=300, seed=1)
    assert a != st.bootstrap_ci(st.spearman, [X, Y], n_boot=300, seed=2)


def test_bootstrap_ci_brackets_the_estimate_and_narrows_with_more_data():
    ci = st.bootstrap_ci(st.spearman, [X, Y], n_boot=500, seed=3)
    assert ci["lower"] <= ci["estimate"] <= ci["upper"] and ci["resamples"] + ci["skipped"] == 500
    import random
    rng = random.Random(0)
    big_x = [rng.gauss(0, 1) for _ in range(400)]
    big_y = [v + rng.gauss(0, 1) for v in big_x]
    big = st.bootstrap_ci(st.spearman, [big_x, big_y], n_boot=300, seed=3)
    assert (big["upper"] - big["lower"]) < (ci["upper"] - ci["lower"])


def test_bootstrap_perfect_correlation_gives_a_degenerate_interval():
    x = list(range(30))
    ci = st.bootstrap_ci(st.spearman, [x, x], n_boot=200, seed=1)
    assert ci["lower"] == pytest.approx(1.0) and ci["upper"] == pytest.approx(1.0)


def test_bootstrap_counts_and_drops_undefined_resamples():
    ci = st.bootstrap_ci(st.spearman, [[1, 1, 1, 1, 2], [1, 2, 3, 4, 5]], n_boot=200, seed=1)
    assert ci["skipped"] > 0 and ci["resamples"] == 200 - ci["skipped"]


def test_paired_bootstrap_detects_a_clearly_better_scorer_and_a_tie():
    import random
    rng = random.Random(4)
    ref = [rng.gauss(0, 1) for _ in range(80)]
    good = [v + rng.gauss(0, 0.3) for v in ref]
    poor = [rng.gauss(0, 1) for _ in ref]
    d = st.paired_bootstrap_diff(ref, good, poor, n_boot=400, seed=1)
    assert d["estimate"] > 0.5 and d["lower"] > 0
    assert d == st.paired_bootstrap_diff(ref, good, poor, n_boot=400, seed=1)
    same = st.paired_bootstrap_diff(ref, good, good, n_boot=100, seed=1)
    assert same["estimate"] == 0 and same["lower"] == 0 and same["upper"] == 0
    flipped = st.paired_bootstrap_diff(ref, poor, good, n_boot=400, seed=1)
    assert flipped["estimate"] == pytest.approx(-d["estimate"]) and flipped["upper"] < 0