"""Document collection with a fake GitHub (no network)."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest
from github import GithubException

from connectors import github_connector as gc

T = datetime(2026, 10, 1, tzinfo=timezone.utc)
DOC_TEXT = ("# Login design\nThe login page lets users sign in with an email address and a "
            "password and the server issues a JWT token after the credentials are checked.\n")


def make_client(files, contents, get_files_error=None):
    def get_files():
        if get_files_error:
            raise get_files_error
        return files

    pull = NS(number=2, title="Add login page", user=NS(login="alice"), state="closed",
              draft=False, created_at=T, updated_at=T, merged_at=T, merged=True,
              additions=30, deletions=10, body="JWT login", head=NS(sha="abc123"),
              get_reviews=lambda: [], get_files=get_files)

    def get_contents(path, ref=None):
        item = contents[path]
        if isinstance(item, Exception):
            raise item
        return NS(size=len(item), decoded_content=item)

    repo = NS(get_issues=lambda **kw: [], get_pulls=lambda **kw: [pull],
              get_commit=lambda sha: NS(get_check_runs=lambda: []),
              get_contents=get_contents)
    return NS(get_repo=lambda name: repo)


def f(name, status="added", additions=12, deletions=0):
    return NS(filename=name, status=status, additions=additions, deletions=deletions)


def collect(monkeypatch, client):
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client)
    return [e for e in gc.collect_repo_evidence("o/r", limit=5)[1] if e.payload["kind"] == "document"]


def test_documentation_files_become_document_evidence_without_the_text(monkeypatch):
    client = make_client([f("docs/login.md"), f("src/app.py"), f("notes.TXT")],
                         {"docs/login.md": DOC_TEXT.encode(), "notes.TXT": b"some plain notes here for the team"})
    docs = collect(monkeypatch, client)
    assert sorted(d.payload["path"] for d in docs) == ["docs/login.md", "notes.TXT"]
    d = next(x for x in docs if x.payload["path"] == "docs/login.md")
    assert d.evidence_type.value == "document" and d.person_id.startswith("gh_")
    assert d.payload["word_count"] > 10 and d.payload["task_words"] > 0
    assert d.payload["additions"] == 12 and d.payload["status"] == "added"
    assert "credentials" not in str(d.payload) and "alice" not in str(d.payload)


def test_removed_oversized_and_unreadable_files_are_skipped(monkeypatch):
    big = b"x " * (gc.MAX_DOC_BYTES // 2 + 10)
    client = make_client(
        [f("gone.md", status="removed"), f("big.md"), f("secret.md"), f("ok.md")],
        {"big.md": big, "secret.md": GithubException(404, {}, {}), "ok.md": DOC_TEXT.encode()})
    assert [d.payload["path"] for d in collect(monkeypatch, client)] == ["ok.md"]


def test_a_github_error_listing_files_does_not_stop_the_sync(monkeypatch):
    client = make_client([], {}, get_files_error=GithubException(500, {}, {}))
    assert collect(monkeypatch, client) == []


def test_at_most_five_documents_per_pull_request(monkeypatch):
    names = [f"d{i}.md" for i in range(8)]
    client = make_client([f(n) for n in names], {n: DOC_TEXT.encode() for n in names})
    assert len(collect(monkeypatch, client)) == gc.MAX_DOCS_PER_PR


def test_invalid_utf8_is_tolerated(monkeypatch):
    client = make_client([f("odd.md")], {"odd.md": b"hello \xff\xfe world of documentation text here"})
    assert len(collect(monkeypatch, client)) == 1