"""Screenshot collection with a fake GitHub (no network, no OCR engine)."""
import io
import random
from datetime import datetime, timezone
from types import SimpleNamespace as NS

from github import GithubException
from PIL import Image, ImageDraw

from connectors import github_connector as gc

T = datetime(2026, 10, 1, tzinfo=timezone.utc)
URL = "https://github.com/user-attachments/assets/aaa-111"
URL2 = "https://github.com/user-attachments/assets/bbb-222"


def png_bytes(seed, size=(800, 500)):
    rng = random.Random(seed)
    img = Image.new("RGB", size, (250, 250, 250))
    d = ImageDraw.Draw(img)
    for _ in range(20):
        x, y = rng.randint(0, size[0] - 120), rng.randint(0, size[1] - 60)
        d.rectangle([x, y, x + 80, y + 40], fill=tuple(rng.randint(0, 255) for _ in range(3)))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def make_client(*, pr_body="", files=(), contents=None, issue=None):
    contents = contents or {}

    def get_contents(path, ref=None):
        item = contents[path]
        if isinstance(item, Exception):
            raise item
        return NS(size=len(item), decoded_content=item)

    pull = NS(number=2, title="Add login page", user=NS(login="alice"), state="closed",
              draft=False, created_at=T, updated_at=T, merged_at=T, merged=True,
              additions=30, deletions=10, body=pr_body, head=NS(sha="abc123"),
              get_reviews=lambda: [], get_files=lambda: list(files))
    repo = NS(get_issues=lambda **kw: [issue] if issue else [], get_pulls=lambda **kw: [pull],
              get_commit=lambda sha: NS(get_check_runs=lambda: []), get_contents=get_contents)
    return NS(get_repo=lambda name: repo)


def f(name, status="added"):
    return NS(filename=name, status=status, additions=0, deletions=0)


def collect(monkeypatch, client, images=None, ocr_text=None):
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: client)
    monkeypatch.setattr(gc, "fetch_image", lambda url: (images or {}).get(url))
    monkeypatch.setattr(gc, "read_text", (lambda data: ocr_text) if ocr_text is not None else (lambda data: None))
    return [e for e in gc.collect_repo_evidence("o/r", limit=5)[1] if e.payload["kind"] == "screenshot"]


def test_images_in_the_description_become_screenshot_evidence_without_image_or_text(monkeypatch):
    body = f"Login works now ![login]({URL})"
    shots = collect(monkeypatch, make_client(pr_body=body), {URL: png_bytes(1)},
                    ocr_text="Login Email Password Sign in secret-token-123")
    assert len(shots) == 1
    s = shots[0]
    assert s.evidence_type.value == "screenshot" and s.person_id.startswith("gh_")
    assert s.payload["source"] == "description" and s.payload["ocr_words"] >= 5
    assert len(s.payload["dhash"]) == 16 and s.payload["task_words"] > 0
    assert "secret-token" not in str(s.payload) and "alice" not in str(s.payload)


def test_committed_image_files_are_collected_and_other_files_ignored(monkeypatch):
    client = make_client(files=[f("docs/login.png"), f("src/app.py"), f("gone.png", "removed")],
                         contents={"docs/login.png": png_bytes(2)})
    shots = collect(monkeypatch, client)
    assert [s.payload["path"] for s in shots] == ["docs/login.png"]
    assert shots[0].payload["source"] == "file" and shots[0].payload["ocr_available"] is False


def test_duplicates_tiny_images_and_non_images_are_skipped(monkeypatch):
    tiny = io.BytesIO()
    Image.new("RGB", (30, 30), (5, 5, 5)).save(tiny, "PNG")
    body = f"![a]({URL}) ![b]({URL2}) ![c](https://github.com/user-attachments/assets/ccc)"
    images = {URL: png_bytes(3), URL2: png_bytes(3),                      # identical picture twice
              "https://github.com/user-attachments/assets/ccc": tiny.getvalue()}
    assert len(collect(monkeypatch, make_client(pr_body=body), images)) == 1
    assert collect(monkeypatch, make_client(pr_body=f"![a]({URL})"), {URL: b"not an image"}) == []


def test_unreadable_committed_images_do_not_stop_the_sync(monkeypatch):
    client = make_client(files=[f("a.png"), f("b.png")],
                         contents={"a.png": GithubException(404, {}, {}), "b.png": png_bytes(4)})
    assert [s.payload["path"] for s in collect(monkeypatch, client)] == ["b.png"]


def test_oversized_committed_images_are_skipped(monkeypatch):
    client = make_client(files=[f("big.png")], contents={"big.png": b"x" * (gc.MAX_IMAGE_FILE_BYTES + 1)})
    assert collect(monkeypatch, client) == []


def test_at_most_five_screenshots_per_task(monkeypatch):
    names = [f"s{i}.png" for i in range(8)]
    client = make_client(files=[f(n) for n in names],
                         contents={n: png_bytes(10 + i) for i, n in enumerate(names)})
    assert len(collect(monkeypatch, client)) == gc.MAX_SHOTS_PER_TASK


def test_a_plain_issue_contributes_screenshots_but_a_pr_shaped_issue_does_not(monkeypatch):
    plain = NS(number=7, title="Bug report", user=NS(login="bob"), state="open", created_at=T,
               closed_at=None, milestone=None, labels=[], pull_request=None, body=f"![x]({URL})")
    pr_shaped = NS(number=2, title="Add login page", user=NS(login="alice"), state="closed",
                   created_at=T, closed_at=None, milestone=None, labels=[],
                   pull_request=NS(url="x"), body=f"![x]({URL2})")
    calls = []
    monkeypatch.setattr(gc, "get_github_client",
                        lambda token=None: make_client(issue=plain))
    monkeypatch.setattr(gc, "fetch_image", lambda url: calls.append(url) or png_bytes(20))
    monkeypatch.setattr(gc, "read_text", lambda data: None)
    gc.collect_repo_evidence("o/r", limit=5)
    assert calls == [URL]
    calls.clear()
    monkeypatch.setattr(gc, "get_github_client", lambda token=None: make_client(issue=pr_shaped))
    gc.collect_repo_evidence("o/r", limit=5)
    assert URL2 not in calls