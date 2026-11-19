import random

import pytest

from evaluation import ablation as ab

PROFILE = {"version": "developer-v0.4", "min_confidence": 0.3,
           "weights": {"timeliness": 0.30, "code": 0.55, "document": 0.15}}


def fake_score_task(results, profile):
    """A minimal stand-in with the same arithmetic as scoring.engine.score_task."""
    used = [(profile["weights"][n], results[n][0], results[n][1]) for n in profile["weights"]
            if n in results and results[n][0] is not None]
    den = sum(w * c for w, _, c in used)
    return {"score": None if den == 0 else sum(w * c * v for w, v, c in used) / den}


def res(timeliness=None, code=None, document=None, c=0.8):
    def mk(v):
        return (v, c if v is not None else 0.0, "x")

    return {"timeliness": mk(timeliness), "code": mk(code), "document": mk(document)}


def test_variant_names_follow_the_profile_weights():
    assert ab.variant_names(PROFILE) == ["full", "without_timeliness", "without_code", "without_document",
                                         "no_confidence", "B4_unweighted_checklist"]


def test_without_a_type_drops_it_from_the_average():
    r = res(timeliness=1.0, code=0.4)
    assert ab.score_variant(r, PROFILE, "full", fake_score_task) == pytest.approx((0.3 * 1.0 + 0.55 * 0.4) / 0.85)
    assert ab.score_variant(r, PROFILE, "without_timeliness", fake_score_task) == pytest.approx(0.4)
    assert ab.score_variant(r, PROFILE, "without_code", fake_score_task) == pytest.approx(1.0)


def test_removing_the_only_evidence_type_gives_no_score():
    assert ab.score_variant(res(code=0.7), PROFILE, "without_code", fake_score_task) is None


def test_no_confidence_ignores_confidence_but_keeps_weights():
    r = {"timeliness": (1.0, 0.1, "x"), "code": (0.0, 0.9, "x"), "document": (None, 0.0, "gap")}
    full = ab.score_variant(r, PROFILE, "full", fake_score_task)
    flat = ab.score_variant(r, PROFILE, "no_confidence", fake_score_task)
    assert flat == pytest.approx(0.30 / (0.30 + 0.55))          # weights only
    assert full < flat                                           # confidence had favoured the code row


def test_b4_is_the_plain_mean_of_usable_verifiers():
    r = {"timeliness": (1.0, 0.1, "x"), "code": (0.5, 0.9, "x"), "document": (None, 0.0, "gap")}
    assert ab.score_variant(r, PROFILE, "B4_unweighted_checklist", fake_score_task) == pytest.approx(0.75)


def test_unknown_variants_are_rejected():
    for bad in ("without_nothing", "mystery"):
        with pytest.raises(ValueError):
            ab.score_variant(res(code=0.5), PROFILE, bad, fake_score_task)


def test_real_engine_gives_the_same_full_score_as_a_direct_call():
    from scoring.engine import score_task
    r = res(timeliness=0.9, code=0.6, document=0.5)
    assert ab.score_variant(r, PROFILE, "full") == score_task(r, PROFILE)["score"]


def make_items(n=60, seed=3):
    rng = random.Random(seed)
    items = []
    for i in range(n):
        q = rng.uniform(1, 5)
        code = min(1, max(0, (q - 1) / 4 + rng.gauss(0, 0.08)))      # tracks quality
        timeliness = rng.choice([0.4, 0.8, 1.0])                    # unrelated to quality
        items.append({"task": f"t{i}", "consensus": q + rng.gauss(0, 0.3),
                      "results": res(timeliness=timeliness, code=code)})
    return items


def test_removing_the_informative_type_hurts_far_more_than_removing_noise():
    report = ab.run_ablation(make_items(), PROFILE, n_boot=300, seed=1, score_task=fake_score_task)
    v = report["variants"]
    assert report["population"] == 60 and report["tasks_with_evidence_type"] == {
        "timeliness": 60, "code": 60, "document": 0}
    assert v["without_code"]["drop_vs_full"] > 0.4 and v["without_code"]["drop_significant"]
    assert v["without_timeliness"]["drop_vs_full"] < 0.1
    assert v["without_code"]["rho"] < v["full"]["rho"]
    assert "drop_vs_full" not in v["full"]


def test_an_absent_evidence_type_changes_nothing_and_says_so():
    v = ab.run_ablation(make_items(), PROFILE, n_boot=200, seed=1, score_task=fake_score_task)["variants"]
    e = v["without_document"]
    assert e["drop_vs_full"] == 0 and e["drop_lower"] == 0 and e["drop_upper"] == 0
    assert "absent from the sample" in e["note"] and not e["drop_significant"]


def test_items_an_ablated_scorer_cannot_score_are_ranked_lowest_not_dropped():
    items = make_items(20)
    for it in items[:6]:
        it["results"] = res(code=0.5)                   # only code evidence
    report = ab.run_ablation(items, PROFILE, n_boot=200, seed=1, score_task=fake_score_task)
    assert report["variants"]["without_code"]["unscored_items"] == 6
    assert report["population"] == 20                   # the population stays the same


def test_items_the_full_scorer_cannot_score_are_not_in_the_population():
    items = make_items(20)
    items[0]["results"] = res()
    assert ab.run_ablation(items, PROFILE, 100, 1, fake_score_task)["population"] == 19


def test_too_few_items_is_a_clean_error():
    assert "fewer than 5" in ab.run_ablation(make_items(4), PROFILE, 100, 1, fake_score_task)["error"]


def test_constant_scores_give_an_undefined_correlation_not_a_crash():
    items = [{"task": f"t{i}", "consensus": float(i % 5 + 1), "results": res(timeliness=1.0, code=0.5)}
             for i in range(20)]
    v = ab.run_ablation(items, PROFILE, 100, 1, fake_score_task)["variants"]
    assert v["full"]["rho"] is None and "undefined" in v["full"]["note"]


def test_results_are_reproducible_and_summary_is_labelled_exploratory():
    a = ab.run_ablation(make_items(), PROFILE, n_boot=150, seed=9, score_task=fake_score_task)
    assert a == ab.run_ablation(make_items(), PROFILE, n_boot=150, seed=9, score_task=fake_score_task)
    text = ab.summarize(a)
    assert "EXPLORATORY" in text and "without_code" in text and "B4_unweighted_checklist" in text
    assert "(CI includes 0)" in text and ab.summarize({"error": "x"}) == "STOP: x"