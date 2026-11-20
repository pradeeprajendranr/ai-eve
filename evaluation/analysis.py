"""The pre-registered analysis (H1, H2 and the secondary checks).

Inputs: the draw folder (key.csv), the locked rater sheets, and the frozen snapshot database.
It never changes any file. It refuses to run on ratings that are not locked, unless told to, and
then labels the output as NOT a pre-registered run.

Rules fixed by docs/evaluation_protocol.md:
  * consensus = mean of the raters' FIRST ratings; an item needs ratings from at least half of
    the raters; repeated items are used only for self-consistency;
  * the AI-EVE score is the computed task score, never a manager override;
  * the primary population has a consensus rating AND an AI-EVE score; items AI-EVE cannot score
    are reported as coverage, and a sensitivity analysis ranks them lowest;
  * H1: lower bound of the 95% bootstrap CI of Spearman(AI-EVE, consensus) >= 0.30;
  * H2: 95% paired-bootstrap CI of rho(AI-EVE) - rho(best baseline) excludes 0 in AI-EVE's favour.
"""

import csv
import json
import math
import re
from pathlib import Path

from sqlalchemy import MetaData, Table, select

from evaluation import ratings as rt
from evaluation import stats

OVERRIDE_VERSION = "manager-override"
H1_THRESHOLD = 0.30
FAILING = {"failure", "cancelled", "timed_out", "action_required", "startup_failure"}
_CONF_RE = re.compile(r"evidence confidence ([0-9]*\.?[0-9]+)")
BASELINES = {"B1_log_changed_lines": "log(1 + changed lines)",
             "B2_reviews_by_others": "number of reviews by people other than the author",
             "B3_ci_pass_share": "share of finished CI checks that passed (0 if none)"}
# Baselines computed outside this module (they need the verifier pipeline), passed in as
# {name: {task_id: value}}. A task a baseline cannot score gets 0 (no evidence, no credit).
EXTRA_BASELINES = {"B4_unweighted_checklist":
                   "mean of AI-EVE's own verifier outputs, equal weights, no confidence"}


def _payload(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


# ------------------------------------------------------------------------------ inputs

def load_key(draw_dir):
    """Return (main: {item_id: task_id}, repeats: {repeat_item_id: original_item_id})."""
    main, repeats = {}, {}
    with open(Path(draw_dir) / "key.csv", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["repeat_of"]:
                repeats[row["item_id"]] = row["repeat_of"]
            else:
                main[row["item_id"]] = row["task_id"]
    return main, repeats


def verify_lock(returned_dir) -> list:
    """Return a list of problems (empty means the lock exists and every hash still matches)."""
    lock_file = Path(returned_dir) / "ratings_locked.json"
    if not lock_file.exists():
        return ["ratings are not locked (run check_ratings.py --lock first)"]
    record = json.loads(lock_file.read_text(encoding="utf-8"))
    problems = []
    for name, digest in record["files"].items():
        path = Path(returned_dir) / name
        if not path.exists():
            problems.append(f"{name} is missing")
        elif rt.sha256(path) != digest:
            problems.append(f"{name} changed after it was locked")
    return problems


def load_ratings(returned_dir) -> dict:
    """{rater_label: {item_id: score or None}} from the returned sheets."""
    out = {}
    for label, path in rt.find_sheets(returned_dir).items():
        rows, _, _ = rt.read_sheet(path)
        scores = {}
        for row in rows:
            if row.get("item_id"):
                scores[row["item_id"]] = rt.parse_score(row.get("score", ""))
        out[label] = scores
    return out


def consensus(per_rater: dict, main_items) -> dict:
    """Mean of first ratings. An item needs ratings from at least half of the raters."""
    need = math.ceil(len(per_rater) / 2)
    result = {}
    for item in main_items:
        values = [s[item] for s in per_rater.values() if s.get(item) is not None]
        if len(values) >= need and values:
            result[item] = sum(values) / len(values)
    return result


def ai_eve_scores(conn) -> dict:
    """{task_id: {"score": float or None, "confidence": float or None}}. Manager overrides are
    ignored: a human edit is not an AI-EVE score. The latest computed row per task is used.
    Confidence comes from the stored column when the database has it, else from the explanation."""
    scores = Table("scores", MetaData(), autoload_with=conn)
    has_column = "confidence" in scores.c
    columns = [scores.c.id, scores.c.task_id, scores.c.score, scores.c.explanation,
               scores.c.profile_version]
    if has_column:
        columns.append(scores.c.confidence)
    out = {}
    for row in conn.execute(select(*columns).order_by(scores.c.id)):
        if row.profile_version == OVERRIDE_VERSION:
            continue
        stored = row.confidence if has_column else None
        if stored is not None:
            confidence = float(stored)
        else:
            match = _CONF_RE.search(row.explanation or "")
            confidence = float(match.group(1)) if match else None
        out[row.task_id] = {"score": row.score, "confidence": confidence}
    return out


def pr_facts(conn) -> dict:
    """Per task: changed lines, reviews by others, CI conclusions, merged flag."""
    evidence = Table("evidence", MetaData(), autoload_with=conn)
    facts = {}
    author = {}
    rows = list(conn.execute(select(evidence.c.task_id, evidence.c.person_id, evidence.c.payload)))
    for task_id, person_id, raw in rows:
        p = _payload(raw)
        f = facts.setdefault(task_id, {"changed_lines": 0, "reviews_by_others": 0,
                                       "checks": [], "merged": False})
        if p.get("kind") == "pull_request":
            author[task_id] = person_id
            f["changed_lines"] = p.get("changed_lines") or 0
    for task_id, person_id, raw in rows:
        p = _payload(raw)
        f = facts[task_id]
        kind = p.get("kind")
        if kind == "review" and person_id != author.get(task_id):
            f["reviews_by_others"] += 1
        elif kind == "check_run" and p.get("conclusion") is not None:
            f["checks"].append(p["conclusion"])
        elif kind == "merge_status" and p.get("merged"):
            f["merged"] = True
    return facts


def baseline_values(f: dict) -> dict:
    checks = f["checks"]
    return {"B1_log_changed_lines": math.log1p(f["changed_lines"]),
            "B2_reviews_by_others": float(f["reviews_by_others"]),
            "B3_ci_pass_share": (sum(c == "success" for c in checks) / len(checks)) if checks else 0.0}


def is_hard(f: dict) -> bool:
    """Merged PR with failing or missing CI (the exploratory hard subset)."""
    return f["merged"] and (not f["checks"] or any(c in FAILING for c in f["checks"]))


# -------------------------------------------------------------------------- the analysis

def _rho_report(a, b, n_boot, seed, min_n_for_ci=20):
    if len(a) < 3:
        return {"n": len(a), "rho": None, "lower": None, "upper": None}
    rho = stats.spearman(a, b)
    if len(a) < min_n_for_ci or rho != rho:
        return {"n": len(a), "rho": None if rho != rho else round(rho, 3), "lower": None,
                "upper": None, "note": f"n < {min_n_for_ci}: point estimate only"}
    ci = stats.bootstrap_ci(stats.spearman, [a, b], n_boot, seed)
    return {"n": len(a), "rho": round(ci["estimate"], 3), "lower": round(ci["lower"], 3),
            "upper": round(ci["upper"], 3)}


def analyze(draw_dir, returned_dir, conn, seed, n_boot=10000, require_lock=True,
            extra_baselines=None) -> dict:
    info_path = Path(draw_dir) / "sampling_info.json"
    info = json.loads(info_path.read_text(encoding="utf-8")) if info_path.exists() else {}
    lock_problems = verify_lock(returned_dir)
    if lock_problems and require_lock:
        raise ValueError("; ".join(lock_problems))

    main, _ = load_key(draw_dir)
    per_rater = load_ratings(returned_dir)
    cons = consensus(per_rater, main)
    ai = ai_eve_scores(conn)
    facts = pr_facts(conn)

    rows = []
    for item, task in main.items():
        if item not in cons:
            continue
        a = ai.get(task, {"score": None, "confidence": None})
        rows.append({"item": item, "task": task, "consensus": cons[item], "ai": a["score"],
                     "conf": a["confidence"], "facts": facts.get(task)})
    scored = [r for r in rows if r["ai"] is not None and r["facts"] is not None]

    result = {
        "pre_registered_run": not lock_problems,
        "rehearsal": bool(info.get("rehearsal")),
        "lock_problems": lock_problems,
        "seed": seed, "resamples": n_boot,
        "items": {"drawn": len(main), "with_consensus": len(rows),
                  "dropped_too_few_ratings": len(main) - len(rows),
                  "ai_eve_scored": len(scored),
                  "coverage": round(len(scored) / len(rows), 3) if rows else None},
    }
    if len(scored) < 5:
        result["error"] = "fewer than 5 items with both a consensus rating and an AI-EVE score"
        return result
    cons_v = [r["consensus"] for r in scored]
    ai_v = [r["ai"] for r in scored]

    # H1
    h1 = stats.bootstrap_ci(stats.spearman, [ai_v, cons_v], n_boot, seed)
    result["H1"] = {"rho": round(h1["estimate"], 3), "lower": round(h1["lower"], 3),
                    "upper": round(h1["upper"], 3), "n": h1["n"], "threshold": H1_THRESHOLD,
                    "supported": h1["lower"] >= H1_THRESHOLD,
                    "kendall_tau_b": round(stats.kendall_tau_b(ai_v, cons_v), 3)}

    # H2 (best baseline is chosen on the same items, deliberately conservative)
    base = {}
    for name in BASELINES:
        values = [baseline_values(r["facts"])[name] for r in scored]
        rho = stats.spearman(values, cons_v)
        base[name] = {"values": values, "rho": rho}
    for name, mapping in (extra_baselines or {}).items():
        values = [mapping[r["task"]] if mapping.get(r["task"]) is not None else 0.0 for r in scored]
        base[name] = {"values": values, "rho": stats.spearman(values, cons_v)}
    usable = {n: b for n, b in base.items() if b["rho"] == b["rho"]}
    h2 = {"baselines": {n: {"rho": None if b["rho"] != b["rho"] else round(b["rho"], 3),
                            "description": BASELINES.get(n) or EXTRA_BASELINES.get(n, n)}
                         for n, b in base.items()}}
    if usable:
        best = max(usable, key=lambda n: usable[n]["rho"])
        diff = stats.paired_bootstrap_diff(cons_v, ai_v, usable[best]["values"], n_boot=n_boot, seed=seed)
        h2.update({"best_baseline": best, "difference": round(diff["estimate"], 3),
                   "lower": round(diff["lower"], 3), "upper": round(diff["upper"], 3),
                   "supported": diff["lower"] > 0})
        h2["all_differences"] = {
            n: round(stats.spearman(ai_v, cons_v) - b["rho"], 3) for n, b in usable.items()}
    else:
        h2.update({"supported": False, "note": "no usable baseline (all constant)"})
    result["H2"] = h2

    # Reliability
    main_ids = list(main)
    matrix = [[s.get(i) for i in main_ids] for s in per_rater.values()]
    alpha = stats.krippendorff_alpha(matrix, "ordinal")
    result["reliability"] = {
        "krippendorff_alpha_ordinal": None if alpha != alpha else round(alpha, 3),
        "interpretation": ("not computable" if alpha != alpha else "reliable" if alpha >= 0.80
                           else "tentative" if alpha >= 0.667 else "low: report as a ceiling"),
        "raters": sorted(per_rater)}
    _, repeats = load_key(draw_dir)
    kappas = {}
    for label, s in per_rater.items():
        pairs = [(s.get(orig), s.get(rep)) for rep, orig in repeats.items()
                 if s.get(orig) is not None and s.get(rep) is not None]
        if len(pairs) >= 5:
            k = stats.weighted_kappa_quadratic([p[0] for p in pairs], [p[1] for p in pairs])
            kappas[label] = {"pairs": len(pairs), "weighted_kappa": None if k != k else round(k, 3)}
        else:
            kappas[label] = {"pairs": len(pairs), "weighted_kappa": None}
    result["self_consistency"] = kappas

    # Sensitivity: AI-EVE cannot-score items ranked lowest
    sens = [r for r in rows if r["facts"] is not None]
    sens_ai = [r["ai"] if r["ai"] is not None else -1.0 for r in sens]
    sens_cons = [r["consensus"] for r in sens]
    result["sensitivity_unscored_ranked_lowest"] = _rho_report(sens_ai, sens_cons, n_boot, seed)

    # Exploratory
    exploratory = {}
    confs = [r["conf"] for r in scored if r["conf"] is not None]
    if len(confs) == len(scored) and confs:
        cut = sorted(confs)[len(confs) // 2]
        for label, pick in (("high_confidence", lambda r: r["conf"] >= cut),
                            ("low_confidence", lambda r: r["conf"] < cut)):
            sub = [r for r in scored if pick(r)]
            exploratory[label] = _rho_report([r["ai"] for r in sub], [r["consensus"] for r in sub],
                                             n_boot, seed)
        exploratory["confidence_split_at"] = cut
    hard = [r for r in scored if is_hard(r["facts"])]
    exploratory["hard_subset"] = _rho_report([r["ai"] for r in hard], [r["consensus"] for r in hard],
                                             n_boot, seed)
    per_repo = {}
    for repo in sorted({r["task"].split("#")[0].replace("github:", "") for r in scored}):
        sub = [r for r in scored if r["task"].split("#")[0].replace("github:", "") == repo]
        per_repo[repo] = _rho_report([r["ai"] for r in sub], [r["consensus"] for r in sub],
                                     n_boot, seed)
    exploratory["per_repository"] = per_repo
    result["exploratory"] = exploratory
    return result


def summarize(result: dict) -> str:
    """A plain-text summary. Primary results first, exploratory ones clearly labelled."""
    lines = []
    if result.get("rehearsal"):
        lines.append("*** REHEARSAL ON SYNTHETIC DATA. These numbers mean nothing. ***")
    if not result["pre_registered_run"]:
        lines.append("*** NOT A PRE-REGISTERED RUN: ratings are not locked. ***")
    i = result["items"]
    lines.append(f"Items: {i['drawn']} drawn, {i['with_consensus']} with a consensus rating, "
                 f"{i['ai_eve_scored']} also scored by AI-EVE (coverage {i['coverage']}).")
    if "error" in result:
        lines.append("STOP: " + result["error"])
        return "\n".join(lines)
    h1, h2 = result["H1"], result["H2"]
    lines.append(f"H1 (primary): Spearman rho {h1['rho']} [95% CI {h1['lower']}, {h1['upper']}], "
                 f"n={h1['n']}. Needs lower bound >= {h1['threshold']}: "
                 f"{'SUPPORTED' if h1['supported'] else 'NOT SUPPORTED'}.")
    if "best_baseline" in h2:
        lines.append(f"H2 (primary): best baseline {h2['best_baseline']}; difference "
                     f"{h2['difference']} [95% CI {h2['lower']}, {h2['upper']}]: "
                     f"{'SUPPORTED' if h2['supported'] else 'NOT SUPPORTED'}.")
    else:
        lines.append("H2 (primary): NOT SUPPORTED (" + h2["note"] + ").")
    rel = result["reliability"]
    lines.append(f"Rater reliability: alpha {rel['krippendorff_alpha_ordinal']} ({rel['interpretation']}).")
    lines.append("--- everything below is EXPLORATORY ---")
    s = result["sensitivity_unscored_ranked_lowest"]
    lines.append(f"Sensitivity (unscored ranked lowest): rho {s['rho']} [{s['lower']}, {s['upper']}], n={s['n']}")
    for name, r in result["exploratory"].items():
        if isinstance(r, dict) and "rho" in r:
            lines.append(f"{name}: rho {r['rho']} [{r['lower']}, {r['upper']}], n={r['n']}")
    return "\n".join(lines)