"""Review evidence carries a word count and a bot flag, never the review text."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from connectors import github_connector as gc
from scoring.people import GHOST_ID

T = datetime(2026, 10, 1, tzinfo=timezone.utc)


def client_with_reviews(reviews):
    pull = NS(number=2, title="Add login page", user=NS(login="alice"), state="closed", draft=False,
              created_at=T, updated_at=T, merged_at=T, merged=True, additions=30, deletions=10,
              body="JWT login", head=NS(sha="abc"), get_reviews=lambda: reviews, get_files=lambda: [])
    repo = NS(get_issues=lambda **kw: [], get_pulls=lambda **kw: [pull],
              get_commit=lambda sha: NS(get_check_runs=lambda: []), get_contents=lambda *a, **k: None)
    return NS(get_repo=lambda name: repo)


def collect(monkeypatch, reviews):
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client_with_reviews(reviews))
    return {e.payload["review_id"]: e for e in gc.collect_repo_evidence("o/r", limit=5)[1]
            if e.payload["kind"] == "review"}


def test_review_payload_has_word_count_and_bot_flag_but_not_the_text(monkeypatch):
    out = collect(monkeypatch, [
        NS(id=1, user=NS(login="bob"), submitted_at=T, state="APPROVED",
           body="Looks good but please rename the helper"),
        NS(id=2, user=NS(login="codecov[bot]", type="Bot"), submitted_at=T, state="COMMENTED", body=""),
        NS(id=3, user=None, submitted_at=T, state="APPROVED", body=None),
    ])
    assert out[1].payload["body_words"] == 7 and out[1].payload["reviewer_is_bot"] is False
    assert out[2].payload["body_words"] == 0 and out[2].payload["reviewer_is_bot"] is True
    assert out[3].payload["body_words"] == 0
    assert "rename" not in str(out[1].payload)


def test_reviews_from_older_fakes_without_a_body_still_work(monkeypatch):
    out = collect(monkeypatch, [NS(id=9, user=NS(login="bob"), submitted_at=T, state="APPROVED")])
    assert out[9].payload["body_words"] == 0


def test_the_ghost_id_used_for_people_matches_the_connectors_ghost():
    assert gc.person_id_for_username("ghost") == GHOST_ID