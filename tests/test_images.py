import httpx

from connectors.images import ALLOWED_HOSTS, extract_image_urls, fetch_image, is_allowed_url

GOOD = "https://github.com/user-attachments/assets/abc-123"
CDN = "https://private-user-images.githubusercontent.com/1/img.png?jwt=x"


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def image_response(body=b"\x89PNG-bytes"):
    return httpx.Response(200, content=body, headers={"content-type": "image/png"})


def test_only_https_github_hosts_are_allowed():
    assert is_allowed_url(GOOD) and is_allowed_url(CDN)
    for bad in ("http://github.com/x.png", "https://evil.example.com/x.png",
                "https://github.com.evil.com/x.png", "https://127.0.0.1/x.png",
                "https://169.254.169.254/latest/meta-data", "file:///etc/passwd", "", None):
        assert not is_allowed_url(bad)
    assert "github.com" in ALLOWED_HOSTS


def test_urls_are_found_in_markdown_and_html_but_only_allowed_hosts_are_kept():
    body = (f"Screenshot: ![login]({GOOD})\nTitled: ![x]({CDN} \"caption\")\n"
            f'<img width="300" alt="a" src="{GOOD}">\n'
            "![tracker](https://evil.example.com/pixel.png)\n![local](http://127.0.0.1/a.png)")
    assert extract_image_urls(body) == [GOOD, CDN]
    assert extract_image_urls(None) == [] and extract_image_urls("no images here") == []


def test_fetch_returns_image_bytes():
    assert fetch_image(GOOD, client(lambda r: image_response(b"abc"))) == b"abc"


def test_fetch_follows_a_redirect_to_another_allowed_host():
    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": CDN})
        return image_response(b"final")

    assert fetch_image(GOOD, client(handler)) == b"final"


def test_fetch_refuses_a_redirect_to_a_disallowed_host():
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/secret"})

    assert fetch_image(GOOD, client(handler)) is None
    assert seen == ["github.com"]                       # the second host was never contacted


def test_fetch_refuses_redirect_loops_non_images_errors_and_oversize():
    loop = client(lambda r: httpx.Response(302, headers={"location": GOOD}))
    assert fetch_image(GOOD, loop) is None
    html = client(lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}))
    assert fetch_image(GOOD, html) is None
    assert fetch_image(GOOD, client(lambda r: httpx.Response(404))) is None
    assert fetch_image(GOOD, client(lambda r: image_response(b"x" * 600)), max_bytes=500) is None

    def boom(request):
        raise httpx.ConnectError("down")

    assert fetch_image(GOOD, client(boom)) is None