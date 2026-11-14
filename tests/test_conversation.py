from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from connectors import conversation as conv
from privacy.pseudonyms import person_id_for_username

T = datetime(2026, 11, 1, 10, 0, 0, tzinfo=timezone.utc)
SECRET = "my-secret-password-hunter2 do not store"


def user(login, bot=False):
    return NS(login=login, type="Bot" if bot else "User")


def comment(cid, login, minutes, body="Looks fine", bot=False, deleted=False):
    return NS(id=cid, user=None if deleted else user(login, bot), body=body,
              created_at=T + timedelta(minutes=minutes))


def thread(number, author, comments, pull=False, title="Add login"):
    return NS(number=number, title=title, user=user(author), created_at=T,
              pull_request=NS(url="x") if pull else None,
              get_comments=lambda: list(comments))


def client_with(*threads):
    repo = NS(get_issues=lambda state, sort, direction: iter(threads))
    return NS(get_repo=lambda name: repo)


def everyone(*_):
    return True


def only(*names):
    allowed = {person_id_for_username(n) for n in names}
    return lambda pid, source, scope, when: pid in allowed


def collect(threads, check=everyone, limit=20):
    return conv.collect_conversation_evidence("o/r", check, client_with(*threads), limit)


def test_consented_comment_is_stored_as_collaboration_metadata():
    tasks, evidence, stats = collect([thread(1, "alice", [comment(10, "bob", 5)])])
    assert tasks == [{"task_id": "github:o/r#1", "title": "Add login"}]
    e = evidence[0]
    assert e.person_id == person_id_for_username("bob")
    assert e.evidence_type.value == "collaboration" and e.source == "github_comments"
    assert e.id == "github:comment:o/r#1:10"
    assert e.payload["kind"] == "comment" and e.payload["to_other"] is True
    assert stats["stored"] == 1


def test_comment_text_is_never_stored_or_returned():
    _, evidence, _ = collect([thread(1, "alice", [comment(10, "bob", 5, body=SECRET)])])
    assert SECRET not in repr(evidence)
    assert evidence[0].payload["words"] == len(SECRET.split())


def test_people_without_consent_are_skipped_and_counted():
    t = thread(1, "alice", [comment(10, "bob", 5), comment(11, "carol", 9)])
    _, evidence, stats = collect([t], check=only("bob"))
    assert [e.person_id for e in evidence] == [person_id_for_username("bob")]
    assert stats["skipped_no_consent"] == 1 and stats["stored"] == 1


def test_thread_with_nobody_consenting_yields_nothing():
    tasks, evidence, stats = collect([thread(1, "alice", [comment(10, "bob", 5)])],
                                     check=lambda *a: False)
    assert tasks == [] and evidence == [] and stats["skipped_no_consent"] == 1


def test_consent_is_checked_against_when_the_comment_was_written():
    seen = []

    def check(pid, source, scope, when):
        seen.append((source, scope, when))
        return when >= T + timedelta(minutes=10)

    _, evidence, stats = collect([thread(1, "alice", [comment(10, "bob", 5),
                                                      comment(11, "bob", 20)])], check=check)
    assert [e.id for e in evidence] == ["github:comment:o/r#1:11"]
    assert stats["skipped_no_consent"] == 1
    assert {(source, scope) for source, scope, _ in seen} == {("github_comments", "chat_metadata")}
    assert [when for _, _, when in seen] == [T + timedelta(minutes=5), T + timedelta(minutes=20)]


def test_bots_and_deleted_accounts_are_skipped():
    t = thread(1, "alice", [comment(10, "dependabot[bot]", 1, bot=True),
                            comment(11, None, 2, deleted=True), comment(12, "bob", 3)])
    _, evidence, stats = collect([t])
    assert [e.id for e in evidence] == ["github:comment:o/r#1:12"]
    assert stats["skipped_bot"] == 1 and stats["skipped_deleted_account"] == 1


def test_to_other_and_response_minutes():
    t = thread(1, "alice", [comment(10, "alice", 4), comment(11, "bob", 10),
                            comment(12, "bob", 12), comment(13, "alice", 30)])
    _, ev, _ = collect([t])
    by = {e.payload["comment_id"]: e.payload for e in ev}
    assert by[10]["to_other"] is False and by[10]["response_minutes"] is None   # own thread
    assert by[11]["to_other"] is True and by[11]["response_minutes"] == 6.0     # after alice@4
    assert by[12]["response_minutes"] is None                                   # self follow-up
    assert by[13]["to_other"] is False and by[13]["response_minutes"] == 18.0   # after bob@12


def test_first_reply_is_timed_from_the_thread_opening():
    _, ev, _ = collect([thread(1, "alice", [comment(10, "bob", 45)])])
    assert ev[0].payload["response_minutes"] == 45.0


def test_comments_are_processed_in_time_order():
    t = thread(1, "alice", [comment(12, "bob", 30), comment(11, "carol", 10)])
    _, ev, _ = collect([t])
    by = {e.payload["comment_id"]: e.payload for e in ev}
    assert by[11]["response_minutes"] == 10.0 and by[12]["response_minutes"] == 20.0


def test_question_and_pull_request_flags():
    t = thread(2, "alice", [comment(10, "bob", 5, body="Why is this needed? Thanks"),
                            comment(11, "carol", 6, body="Fine, see https://x.io/a?b=1")],
               pull=True)
    _, ev, _ = collect([t])
    assert ev[0].payload["has_question"] is True and ev[0].payload["on_pull_request"] is True
    assert ev[1].payload["has_question"] is False         # a URL query is not a question


def test_naive_and_aware_times_can_be_mixed():
    naive = NS(id=10, user=user("bob"), body="ok", created_at=datetime(2026, 11, 1, 10, 30))
    t = NS(number=1, title="t", user=user("alice"), created_at=T, pull_request=None,
           get_comments=lambda: [naive])
    _, ev, _ = collect([t])
    assert ev[0].payload["response_minutes"] == 30.0


def test_comment_cap_per_thread(monkeypatch):
    monkeypatch.setattr(conv, "MAX_COMMENTS_PER_THREAD", 3)
    t = thread(1, "alice", [comment(i, "bob", i) for i in range(10)])
    _, ev, stats = collect([t])
    assert len(ev) == 3 and stats["comments_seen"] == 3


def test_limit_counts_threads():
    threads = [thread(i, "alice", [comment(100 + i, "bob", 1)]) for i in range(1, 6)]
    tasks, ev, stats = collect(threads, limit=2)
    assert stats["threads"] == 2 and len(ev) == 2


def test_ids_are_stable_so_a_rerun_overwrites_instead_of_duplicating():
    t = thread(1, "alice", [comment(10, "bob", 5)])
    ids1 = [e.id for e in collect([t])[1]]
    ids2 = [e.id for e in collect([t])[1]]
    assert ids1 == ids2


def test_task_id_matches_the_github_connector():
    gc = pytest.importorskip("connectors.github_connector")
    assert conv._task_id("o/r", 7) == gc.task_id_for_issue("o/r", 7)