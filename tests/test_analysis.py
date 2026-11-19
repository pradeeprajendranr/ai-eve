import csv
import hashlib
import json
import random
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from evaluation import analysis as an
from evaluation import ratings as rt
from evaluation import sampling as sm
from scripts import analyze_ratings as cli
from scripts import make_rehearsal as rehearsal

EVIDENCE_SQL = ("CREATE TABLE evidence (id VARCHAR PRIMARY KEY, person_id VARCHAR, task_id VARCHAR, "
                "evidence_type VARCHAR, source VARCHAR, timestamp DATETIME, payload TEXT, "
                "verification FLOAT, confidence FLOAT, explanation TEXT)")
TASKS_SQL = "CREATE TABLE tasks (task_id VARCHAR PRIMARY KEY, title VARCHAR, description VARCHAR, deadline DATETIME)"
SCORES_SQL = ("CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id VARCHAR, "
              "person_id VARCHAR, score FLOAT, explanation TEXT, profile_version VARCHAR, "
              "created_at DATETIME)")
_n = [0]


def ev(conn, person, task, payload):
    _n[0] += 1
    conn.exec_driver_sql("INSERT INTO evidence (id, person_id, task_id, evidence_type, source, "
                         "timestamp, payload) VALUES (?,?,?,?,?,?,?)",
                         (f"a{_n[0]}", person, task, "code", "github", "2026-10-01", json.dumps(payload)))


def explanation(score, conf):
    if score is None:
        return "No usable evidence: score not computed."
    return f"Task score {score:.2f} (evidence confidence {conf:.2f}).\n- code: v=0.50"


class World:
    """40-60 synthetic merged PRs with a hidden quality, rated by 3 raters."""

    def __init__(self, tmp_path, n=60, signal=True, seed=1):
        self.rng = random.Random(seed)
        self.tmp = tmp_path
        self.db = tmp_path / "snap.db"
        self.q = {}
        engine = create_engine(f"sqlite:///{self.db.as_posix()}")
        with engine.begin() as c:
            c.exec_driver_sql(EVIDENCE_SQL)
            c.exec_driver_sql(SCORES_SQL)
            c.exec_driver_sql(TASKS_SQL)
            for repo in ("o/a", "o/b", "o/c"):
                for i in range(1, n // 3 + 1):
                    task = f"github:{repo}#{i}"
                    q = self.rng.uniform(1, 5)
                    self.q[task] = q
                    ev(c, "gh_author", task, {"kind": "pull_request", "author_is_bot": False,
                                              "changed_lines": self.rng.randint(5, 900)})
                    ev(c, "gh_author", task, {"kind": "merge_status", "merged": True})
                    for _ in range(self.rng.randint(0, 3)):
                        ev(c, "gh_reviewer", task, {"kind": "review", "state": "APPROVED"})
                    for _ in range(self.rng.randint(0, 3)):
                        ev(c, "gh_author", task, {"kind": "check_run",
                                                  "conclusion": self.rng.choice(["success", "failure"])})
                    base = (q - 1) / 4
                    score = min(1, max(0, base + self.rng.gauss(0, 0.12))) if signal else self.rng.random()
                    if self.rng.random() < 0.1:
                        score = None
                    conf = self.rng.uniform(0.1, 0.9)
                    c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, "
                                      "profile_version, created_at) VALUES (?,?,?,?,?,?)",
                                      (task, "gh_author", score, explanation(score, conf),
                                       "developer-v0.4", "2026-11-01"))
        engine.dispose()
        pool = [{"task_id": t, "repo": t.split("#")[0][7:], "number": int(t.split("#")[1]),
                 "url": sm.pr_url(t.split("#")[0][7:], t.split("#")[1])} for t in self.q]
        self.draw = tmp_path / "draw"
        drawn = sm.draw(pool, len(pool), 7)
        sm.write_study(self.draw, drawn, ["A", "B", "C"], 7, {"totals": {}, "per_repo": {}})
        self.key = {}
        with open(self.draw / "key.csv", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                self.key[row["item_id"]] = row["task_id"]
        self.returned = self.draw / "returned"

    def rate(self, drop=None):
        """Raters score each item as quality + noise. `drop` maps rater -> set of item ids left blank."""
        self.returned.mkdir(exist_ok=True)
        for label, template in rt.find_sheets(self.draw).items():
            rows, _, _ = rt.read_sheet(template)
            for row in rows:
                if row["item_id"] in (drop or {}).get(label, set()):
                    continue
                q = self.q[self.key[row["item_id"]]]
                row["score"] = str(min(5, max(1, round(q + self.rng.gauss(0, 0.6)))))
                row["minutes"] = "4"
            with open(self.returned / template.name, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=sm.SHEET_COLUMNS)
                w.writeheader()
                w.writerows([{c: r.get(c, "") for c in sm.SHEET_COLUMNS} for r in rows])
        rt.lock(self.returned, ["A", "B", "C"])

    def conn(self):
        return create_engine(f"sqlite:///{self.db.as_posix()}").connect()


@pytest.fixture()
def good(tmp_path):
    w = World(tmp_path, signal=True)
    w.rate()
    return w


@pytest.fixture()
def null(tmp_path):
    w = World(tmp_path, signal=False)
    w.rate()
    return w


def run(world, **kw):
    with world.conn() as conn:
        return an.analyze(world.draw, world.returned, conn, seed=11, n_boot=300, **kw)


# ----------------------------------------------------------------------- unit pieces

def test_consensus_needs_at_least_half_of_the_raters():
    per = {"A": {"i1": 4, "i2": 4, "i3": None}, "B": {"i1": 2, "i2": None, "i3": None},
           "C": {"i1": None, "i2": None, "i3": 5}}
    assert an.consensus(per, ["i1", "i2", "i3"]) == {"i1": 3.0}          # need 2 of 3 raters
    assert an.consensus({"A": {"x": 3}, "B": {"x": None}}, ["x"]) == {"x": 3.0}   # need 1 of 2


def test_ai_eve_scores_ignore_manager_overrides_and_parse_confidence(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'd.db').as_posix()}")
    with engine.begin() as c:
        c.exec_driver_sql(SCORES_SQL)
        rows = [("t1", 0.40, explanation(0.4, 0.31), "developer-v0.4"),
                ("t1", 0.99, "Manager override", "manager-override"),
                ("t1", 0.45, explanation(0.45, 0.52), "developer-v0.5"),
                ("t2", None, explanation(None, 0), "developer-v0.4"),
                ("t3", 0.9, "Manager override only", "manager-override")]
        for t, s, e, v in rows:
            c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, "
                              "profile_version, created_at) VALUES (?,?,?,?,?,?)", (t, "p", s, e, v, "x"))
    with engine.connect() as conn:
        out = an.ai_eve_scores(conn)
    assert out["t1"] == {"score": 0.45, "confidence": 0.52}               # latest computed row
    assert out["t2"] == {"score": None, "confidence": None}
    assert "t3" not in out                                                # override-only: no AI-EVE score


def test_baseline_values_and_hard_subset():
    f = {"changed_lines": 99, "reviews_by_others": 2, "checks": ["success", "failure", "success"],
         "merged": True}
    b = an.baseline_values(f)
    assert b["B1_log_changed_lines"] == pytest.approx(4.60517, abs=1e-5)
    assert b["B2_reviews_by_others"] == 2.0 and b["B3_ci_pass_share"] == pytest.approx(2 / 3)
    assert an.baseline_values({**f, "checks": []})["B3_ci_pass_share"] == 0.0
    assert an.is_hard(f) and an.is_hard({**f, "checks": []})
    assert not an.is_hard({**f, "checks": ["success"]}) and not an.is_hard({**f, "merged": False})


# ------------------------------------------------------------------------ main result

def test_a_real_signal_supports_h1_and_h2(good):
    r = run(good)
    assert r["pre_registered_run"] and not r["rehearsal"]
    assert r["items"]["drawn"] == 60 and r["items"]["with_consensus"] == 60
    assert 0.8 <= r["items"]["coverage"] <= 1.0 and r["items"]["ai_eve_scored"] < 60
    assert r["H1"]["supported"] and r["H1"]["lower"] >= 0.30 and r["H1"]["rho"] > 0.7
    assert r["H2"]["supported"] and r["H2"]["lower"] > 0 and r["H2"]["best_baseline"] in an.BASELINES
    assert r["reliability"]["krippendorff_alpha_ordinal"] > 0.667
    assert set(r["self_consistency"]) == {"A", "B", "C"}
    assert all(v["weighted_kappa"] is not None for v in r["self_consistency"].values())
    json.dumps(r)                                                         # serialisable


def test_no_signal_gives_not_supported_and_the_summary_says_so(null):
    r = run(null)
    assert not r["H1"]["supported"] and not r["H2"]["supported"]
    text = an.summarize(r)
    assert "H1 (primary)" in text and "NOT SUPPORTED" in text and "EXPLORATORY" in text


def test_results_are_reproducible(good):
    assert run(good) == run(good)


def test_a_manager_override_cannot_change_the_result(good):
    before = run(good)
    task = next(iter(good.q))
    engine = create_engine(f"sqlite:///{good.db.as_posix()}")
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO scores (task_id, person_id, score, explanation, profile_version, "
                          "created_at) VALUES (?,?,?,?,?,?)",
                          (task, "gh_author", 0.0, "Manager override", "manager-override", "2026-11-02"))
    engine.dispose()
    assert run(good) == before


def test_exploratory_sections_are_present_and_small_groups_get_no_interval(good):
    e = run(good)["exploratory"]
    assert {"high_confidence", "low_confidence", "hard_subset", "per_repository",
            "confidence_split_at"} <= set(e)
    assert set(e["per_repository"]) == {"o/a", "o/b", "o/c"}
    for report in e["per_repository"].values():
        assert report["n"] < 20 and report["lower"] is None and "point estimate only" in report["note"]


def test_sensitivity_includes_the_unscored_items(good):
    r = run(good)
    assert r["sensitivity_unscored_ranked_lowest"]["n"] == 60 > r["H1"]["n"]


def test_items_with_too_few_ratings_are_dropped_and_counted(tmp_path):
    w = World(tmp_path)
    items = [i for i in w.key][:4]
    w.rate(drop={"A": set(items), "B": set(items)})                       # only C rated them
    r = run(w)
    assert r["items"]["dropped_too_few_ratings"] == 4 and r["items"]["with_consensus"] == 56


# ------------------------------------------------------------------ safety and locking

def test_unlocked_or_tampered_ratings_are_refused(tmp_path):
    w = World(tmp_path)
    w.rate()
    (w.returned / "ratings_locked.json").unlink()
    with pytest.raises(ValueError, match="not locked"):
        run(w)
    r = run(w, require_lock=False)
    assert r["pre_registered_run"] is False and "NOT A PRE-REGISTERED RUN" in an.summarize(r)


def test_a_sheet_changed_after_locking_is_detected(good):
    sheet = good.returned / "rater_A.csv"
    sheet.write_text(sheet.read_text(encoding="utf-8-sig") + "\n", encoding="utf-8-sig")
    with pytest.raises(ValueError, match="rater_A.csv changed after it was locked"):
        run(good)


def test_too_few_items_is_a_clean_error(tmp_path):
    w = World(tmp_path, n=3)
    w.rate()
    r = run(w)
    assert "fewer than 5 items" in r["error"] and "STOP" in an.summarize(r)


# ----------------------------------------------------------------------- the scripts

def test_analyze_script_writes_a_result_and_never_overwrites(good, capsys):
    args = [str(good.draw), "--db", str(good.db), "--seed", "11", "--resamples", "200"]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "H1 (primary)" in out and (good.draw / "analysis_result.json").exists()
    assert cli.main(args) == 1 and "never overwritten" in capsys.readouterr().out
    assert cli.main(args + ["--out", "second.json"]) == 0


def test_analyze_script_stops_cleanly_on_bad_inputs(good, tmp_path, capsys):
    assert cli.main([str(tmp_path / "nope"), "--db", str(good.db), "--seed", "1"]) == 1
    (good.returned / "ratings_locked.json").unlink()
    assert cli.main([str(good.draw), "--db", str(good.db), "--seed", "1"]) == 1
    assert capsys.readouterr().out.count("STOP:") == 2


def digest_tree(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def test_rehearsal_copy_is_labelled_locked_and_leaves_the_real_draw_untouched(tmp_path, capsys):
    w = World(tmp_path)                       # a real draw with NO ratings yet
    before = digest_tree(w.draw)
    assert rehearsal.main([str(w.draw), "--seed", "3"]) == 0
    assert digest_tree(w.draw) == before
    target = w.draw.parent / "draw-REHEARSAL"
    assert json.loads((target / "sampling_info.json").read_text())["rehearsal"] is True
    assert an.verify_lock(target / "returned") == []
    assert rehearsal.main([str(w.draw)]) == 1                              # never overwrites
    with w.conn() as conn:
        r = an.analyze(target, target / "returned", conn, seed=1, n_boot=200)
    text = an.summarize(r)
    assert text.startswith("*** REHEARSAL ON SYNTHETIC DATA")
    assert not r["H1"]["supported"]            # fake ratings are unrelated to AI-EVE scores here


# ------------------------------------------------------------- baseline B4 (extra baselines)

def test_an_extra_baseline_that_tracks_the_ratings_becomes_the_best_baseline_and_blocks_h2(good):
    key = {task: good.q[task] for task in good.q}
    near_perfect = {task: q + 0.001 * i for i, (task, q) in enumerate(key.items())}   # almost the truth
    with good.conn() as conn:
        r = an.analyze(good.draw, good.returned, conn, seed=11, n_boot=300,
                       extra_baselines={"B4_unweighted_checklist": near_perfect})
    h2 = r["H2"]
    assert "B4_unweighted_checklist" in h2["baselines"] and h2["best_baseline"] == "B4_unweighted_checklist"
    assert h2["baselines"]["B4_unweighted_checklist"]["description"].startswith("mean of AI-EVE")
    assert not h2["supported"]                           # a competitor this good cannot be beaten


def test_missing_extra_baseline_values_count_as_zero_not_as_a_crash(good):
    with good.conn() as conn:
        r = an.analyze(good.draw, good.returned, conn, seed=11, n_boot=200,
                       extra_baselines={"B4_unweighted_checklist": {}})     # nothing scorable at all
    assert r["H2"]["baselines"]["B4_unweighted_checklist"]["rho"] is None    # constant -> undefined, ignored
    assert r["H2"]["best_baseline"] in an.BASELINES


def test_without_extra_baselines_results_are_unchanged(good):
    assert set(run(good)["H2"]["baselines"]) == set(an.BASELINES)


def test_the_analyze_script_computes_b4_through_the_real_pipeline(good, capsys):
    args = [str(good.draw), "--db", str(good.db), "--seed", "11", "--resamples", "150"]
    assert cli.main(args) == 0
    result = json.loads((good.draw / "analysis_result.json").read_text())
    assert set(result["H2"]["baselines"]) == set(an.BASELINES) | {"B4_unweighted_checklist"}