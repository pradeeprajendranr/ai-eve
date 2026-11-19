"""Ablation (RQ3) and the confidence-layer comparison (RQ4).

For each evidence type, re-score every task WITHOUT that type and measure how much agreement
with the consensus rating drops, using the paired bootstrap (the same resampled items for the
full and the ablated scorer). Two more variants answer the confidence question:
  no_confidence            profile weights, but every usable verifier counts at confidence 1
  B4_unweighted_checklist  equal weights, no confidence (baseline B4 in the protocol)

All of this is EXPLORATORY. Items an ablated scorer cannot score at all are ranked lowest
(score -1), the same rule as the sensitivity analysis, so the comparison stays paired on the
same items. Scores come from scoring.engine.score_task, the same code the real scores use.
"""

from evaluation import stats

UNSCORED = -1.0


def _bump_confidence_to_one(results: dict) -> dict:
    return {k: (v[0], 1.0 if v[0] is not None else 0.0, v[2]) for k, v in results.items()}


def variant_names(profile: dict) -> list:
    return (["full"] + [f"without_{t}" for t in profile["weights"]]
            + ["no_confidence", "B4_unweighted_checklist"])


def score_variant(results: dict, profile: dict, variant: str, score_task=None):
    """Score one task under a variant. Returns a float, or None if nothing can be scored."""
    if score_task is None:
        from scoring.engine import score_task
    weights = profile["weights"]
    if variant == "full":
        return score_task(results, profile)["score"]
    if variant.startswith("without_"):
        kept = {k: w for k, w in weights.items() if k != variant[len("without_"):]}
        if len(kept) == len(weights):
            raise ValueError(f"unknown evidence type in {variant!r}")
        if not kept:
            return None
        return score_task(results, {**profile, "weights": kept})["score"]
    if variant == "no_confidence":
        return score_task(_bump_confidence_to_one(results), profile)["score"]
    if variant == "B4_unweighted_checklist":
        equal = {k: 1.0 for k in weights}
        return score_task(_bump_confidence_to_one(results), {**profile, "weights": equal})["score"]
    raise ValueError(f"unknown variant {variant!r}")


def _rho(scores, consensus):
    rho = stats.spearman(scores, consensus)
    return None if rho != rho else rho


def run_ablation(items: list, profile: dict, n_boot: int = 10000, seed=0, score_task=None) -> dict:
    """items: [{"task": id, "consensus": float, "results": {type: (v, c, note)}}].
    The population is the items the FULL scorer can score, so every comparison is paired."""
    names = variant_names(profile)
    table = {n: [score_variant(it["results"], profile, n, score_task) for it in items] for n in names}
    keep = [i for i, s in enumerate(table["full"]) if s is not None]
    if len(keep) < 5:
        return {"error": "fewer than 5 items that the full scorer can score"}
    consensus = [items[i]["consensus"] for i in keep]
    full = [table["full"][i] for i in keep]
    present = {t: sum(1 for i in keep if items[i]["results"].get(t, (None,))[0] is not None)
               for t in profile["weights"]}
    report = {"population": len(keep), "tasks_with_evidence_type": present, "variants": {}}
    for name in names:
        scores = [table[name][i] if table[name][i] is not None else UNSCORED for i in keep]
        unscored = sum(1 for i in keep if table[name][i] is None)
        entry = {"unscored_items": unscored}
        rho = _rho(scores, consensus)
        if rho is None:
            entry.update({"rho": None, "note": "constant scores: correlation undefined"})
            report["variants"][name] = entry
            continue
        ci = stats.bootstrap_ci(stats.spearman, [scores, consensus], n_boot, seed)
        entry.update({"rho": round(ci["estimate"], 3), "lower": round(ci["lower"], 3),
                      "upper": round(ci["upper"], 3)})
        if name != "full":
            diff = stats.paired_bootstrap_diff(consensus, full, scores, n_boot=n_boot, seed=seed)
            entry.update({"drop_vs_full": round(diff["estimate"], 3),
                          "drop_lower": round(diff["lower"], 3), "drop_upper": round(diff["upper"], 3),
                          "drop_significant": diff["lower"] > 0 or diff["upper"] < 0})
            if name.startswith("without_") and present.get(name[len("without_"):]) == 0:
                entry["note"] = "this evidence type is absent from the sample, so removing it changes nothing"
        report["variants"][name] = entry
    return report


def summarize(report: dict) -> str:
    if "error" in report:
        return "STOP: " + report["error"]
    lines = [f"Ablation on {report['population']} tasks (EXPLORATORY). Evidence present: "
             + ", ".join(f"{t} {n}" for t, n in report["tasks_with_evidence_type"].items())]
    for name, e in report["variants"].items():
        if e.get("rho") is None:
            lines.append(f"  {name:<26} undefined ({e.get('note')})")
            continue
        tail = ""
        if "drop_vs_full" in e:
            tail = (f"  drop {e['drop_vs_full']:+.3f} [{e['drop_lower']:+.3f}, {e['drop_upper']:+.3f}]"
                    + ("" if e["drop_significant"] else " (CI includes 0)"))
        if e["unscored_items"]:
            tail += f"  ({e['unscored_items']} items unscorable)"
        lines.append(f"  {name:<26} rho {e['rho']:.3f} [{e['lower']:.3f}, {e['upper']:.3f}]{tail}")
        if e.get("note"):
            lines.append(f"      note: {e['note']}")
    return "\n".join(lines)