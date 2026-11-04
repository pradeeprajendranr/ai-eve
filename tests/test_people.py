import pytest

from scoring.people import (GHOST_ID, parse_confidence, review_contributions, review_weight,
                            settings, summarize_people, task_difficulty)


def scored(task_id, owner, score, confidence=0.9, difficulty=1.0, counted=True):
    return {"task_id": task_id, "owner": owner, "score": score, "confidence": confidence,
            "difficulty": difficulty, "counted": counted}


def reviewed(task_id, owner, reviews, difficulty=1.0):
    return {"task_id": task_id, "owner": owner, "difficulty": difficulty, "reviews": reviews}


def review(reviewer, state="APPROVED", words=30, bot=False):
    return {"reviewer": reviewer, "state": state, "body_words": words, "reviewer_is_bot": bot}


def by_id(summaries, person):
    return next(s for s in summaries if s["person_id"] == person)


# ---- confidence and difficulty ----

def test_confidence_is_read_from_the_explanation():
    text = "[LOW EVIDENCE] Task score 0.80 (evidence confidence 0.15).\n- code: ..."
    assert parse_confidence(text) == 0.15
    assert parse_confidence("Task score 0.80 (evidence confidence 0.69).") == 0.69


def test_overrides_count_fully_and_unreadable_text_counts_half():
    assert parse_confidence("Manager override by lead_1: reason. Computed score was 0.40.", True) == 1.0
    assert parse_confidence("something else") == 0.5 and parse_confidence(None) == 0.5


def test_difficulty_grows_with_size_and_review_rounds_and_stays_in_range():
    pr = lambda lines: {"kind": "pull_request", "changed_lines": lines}
    changes = {"kind": "review", "state": "CHANGES_REQUESTED"}
    small, large = task_difficulty([pr(5)]), task_difficulty([pr(900)])
    assert 0.5 <= small < large <= 2.0
    assert task_difficulty([pr(100), changes, changes, changes]) > task_difficulty([pr(100)])
    assert task_difficulty([pr(10 ** 9), changes, changes, changes, changes]) == 2.0
    assert task_difficulty([pr(0)]) == 0.5


def test_unknown_size_is_neutral():
    assert task_difficulty([{"kind": "issue"}]) == 1.0 and task_difficulty([]) == 1.0


# ---- review weights ----

def test_review_kinds_and_rubber_stamps():
    assert review_weight({"state": "CHANGES_REQUESTED", "body_words": 40}) > \
        review_weight({"state": "APPROVED", "body_words": 40}) > \
        review_weight({"state": "COMMENTED", "body_words": 40})
    assert review_weight({"state": "APPROVED", "body_words": 0}) < review_weight({"state": "APPROVED", "body_words": 25})
    assert review_weight({"state": "DISMISSED", "body_words": 40}) == 0
    assert review_weight({"state": "APPROVED"}) == pytest.approx(0.8)          # old data: text length unknown


# ---- review contributions ----

def test_self_reviews_bots_and_deleted_accounts_earn_nothing():
    tasks = [reviewed("t1", "gh_a", [review("gh_a"), review("gh_bot", bot=True), review(GHOST_ID)])]
    assert review_contributions(tasks) == {}


def test_harder_prs_and_multiple_reviews_count_more_but_with_diminishing_returns():
    easy = review_contributions([reviewed("t1", "gh_a", [review("gh_b")], difficulty=0.6)])["gh_b"]["points"]
    hard = review_contributions([reviewed("t1", "gh_a", [review("gh_b")], difficulty=1.8)])["gh_b"]["points"]
    assert hard == pytest.approx(3 * easy)
    one = review_contributions([reviewed("t1", "gh_a", [review("gh_b")])])["gh_b"]
    many = review_contributions([reviewed("t1", "gh_a", [review("gh_b")] * 10)])["gh_b"]
    assert one["points"] < many["points"] < 2 * one["points"] and many["prs"] == 1 and many["reviews"] == 10


def test_contribution_index_needs_enough_reviewed_prs_and_levels_off():
    two = [reviewed(f"t{i}", "gh_a", [review("gh_b")]) for i in range(2)]
    assert by_id(summarize_people([], two), "gh_b")["team_contribution"] is None
    ten = [reviewed(f"t{i}", "gh_a", [review("gh_b")]) for i in range(10)]
    hundred = [reviewed(f"t{i}", "gh_a", [review("gh_b")]) for i in range(100)]
    mid = by_id(summarize_people([], ten), "gh_b")["team_contribution"]
    top = by_id(summarize_people([], hundred), "gh_b")["team_contribution"]
    assert 0.5 < mid < top <= 1.0 and top - mid < 0.4


def test_someone_who_only_reviews_still_appears():
    tasks = [reviewed(f"t{i}", "gh_a", [review("gh_b")]) for i in range(3)]
    s = by_id(summarize_people([], tasks), "gh_b")
    assert s["tasks_total"] == 0 and s["work_quality"] is None and s["team_status"] == "ok"


# ---- work quality ----

def test_too_few_scored_tasks_means_no_number():
    s = by_id(summarize_people([scored("t1", "gh_a", 0.9), scored("t2", "gh_a", 0.8)], []), "gh_a")
    assert s["work_quality"] is None and s["work_interval"] is None
    assert "2 of 3" in s["work_status"] and s["breakdown"] == []


def test_enough_tasks_gives_a_number_inside_its_range():
    tasks = [scored(f"t{i}", "gh_a", s) for i, s in enumerate([0.9, 0.8, 0.7, 0.6])]
    s = by_id(summarize_people(tasks, []), "gh_a")
    lo, hi = s["work_interval"]
    assert s["work_quality"] == pytest.approx(0.75) and lo <= s["work_quality"] <= hi
    assert s["work_status"] == "ok" and s["tasks_counted"] == 4


def test_the_range_is_repeatable():
    tasks = [scored(f"t{i}", "gh_a", s) for i, s in enumerate([0.9, 0.5, 0.7, 0.3, 0.8])]
    assert summarize_people(tasks, [])[0]["work_interval"] == summarize_people(tasks, [])[0]["work_interval"]


def test_a_hard_task_counts_more_than_an_easy_one():
    easy_good = [scored("t1", "gh_a", 0.9, difficulty=0.5), scored("t2", "gh_a", 0.9, difficulty=0.5),
                 scored("t3", "gh_a", 0.3, difficulty=2.0)]
    flat = [scored(t["task_id"], "gh_a", t["score"]) for t in easy_good]
    assert by_id(summarize_people(easy_good, []), "gh_a")["work_quality"] < \
        by_id(summarize_people(flat, []), "gh_a")["work_quality"]


def test_low_confidence_tasks_count_less():
    tasks = [scored("t1", "gh_a", 0.9), scored("t2", "gh_a", 0.9), scored("t3", "gh_a", 0.1, confidence=0.1)]
    flat = [scored("t1", "gh_a", 0.9), scored("t2", "gh_a", 0.9), scored("t3", "gh_a", 0.1)]
    assert by_id(summarize_people(tasks, []), "gh_a")["work_quality"] > \
        by_id(summarize_people(flat, []), "gh_a")["work_quality"]


def test_uncounted_tasks_are_excluded_but_still_listed_in_the_total():
    tasks = [scored(f"t{i}", "gh_a", 0.8) for i in range(3)] + [scored("t9", "gh_a", 0.1, counted=False)]
    s = by_id(summarize_people(tasks, []), "gh_a")
    assert s["tasks_counted"] == 3 and s["tasks_total"] == 4 and s["work_quality"] == pytest.approx(0.8)


def test_breakdown_shares_add_up_and_the_ghost_account_is_not_a_person():
    tasks = [scored(f"t{i}", "gh_a", 0.8, difficulty=1 + i / 2) for i in range(3)]
    s = by_id(summarize_people(tasks + [scored("tg", GHOST_ID, 0.5)], []), "gh_a")
    assert sum(b["weight_share"] for b in s["breakdown"]) == pytest.approx(1.0, abs=0.01)
    assert all(p["person_id"] != GHOST_ID for p in summarize_people(tasks + [scored("tg", GHOST_ID, 0.5)], []))


def test_people_are_ordered_by_amount_of_evidence_not_by_result():
    many_bad = [scored(f"a{i}", "gh_a", 0.1) for i in range(4)]
    few_good = [scored(f"b{i}", "gh_b", 0.99) for i in range(3)]
    assert [s["person_id"] for s in summarize_people(many_bad + few_good, [])] == ["gh_a", "gh_b"]


def test_settings_merge_with_defaults():
    cfg = settings({"min_tasks": 5, "review_weights": {"approved": 2.0}})
    assert cfg["min_tasks"] == 5 and cfg["review_weights"]["approved"] == 2.0
    assert cfg["review_weights"]["commented"] == 0.5 and cfg["bootstrap"] == 1000