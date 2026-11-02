"""Fetch screenshots referenced in issue and PR descriptions, safely.

Descriptions are written by users, so their links are untrusted. Only GitHub's own hosts are
fetched (otherwise a link could make this server probe internal addresses), redirects are
re-checked at every hop, and size and content type are limited.
"""

import re
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_HOSTS = {
    "github.com",
    "user-images.githubusercontent.com",
    "private-user-images.githubusercontent.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
}
MAX_IMAGE_BYTES = 5_000_000

_MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_HTML_IMAGE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)


def is_allowed_url(url: str) -> bool:
    parts = urlparse(url or "")
    return parts.scheme == "https" and (parts.hostname or "").lower() in ALLOWED_HOSTS


def extract_image_urls(body) -> list:
    """Image links in a description (markdown and <img> tags), in order, GitHub hosts only."""
    found = []
    for pattern in (_MARKDOWN_IMAGE, _HTML_IMAGE):
        for match in pattern.finditer(body or ""):
            url = match.group(1)
            if is_allowed_url(url) and url not in found:
                found.append(url)
    return found


def fetch_image(url: str, client=None, max_bytes: int = MAX_IMAGE_BYTES, max_hops: int = 3):
    """Image bytes, or None if the link is not allowed, not an image, too large, or fails."""
    own_client = client is None
    client = client or httpx.Client(timeout=10.0, follow_redirects=False)
    try:
        for _ in range(max_hops + 1):
            if not is_allowed_url(url):
                return None
            try:
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code != 200:
                        return None
                    if not response.headers.get("content-type", "").lower().startswith("image/"):
                        return None
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > max_bytes:
                            return None
                    return bytes(data)
            except httpx.HTTPError:
                return None
        return None
    finally:
        if own_client:
            client.close()