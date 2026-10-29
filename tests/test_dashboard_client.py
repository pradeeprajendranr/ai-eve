import json

import httpx
import pytest

from dashboard.client import ApiClient, ApiError


def make(handler):
    return ApiClient("http://api", "secret-key", transport=httpx.MockTransport(handler))


def test_key_is_sent_as_header_and_json_returned():
    seen = {}

    def handler(request):
        seen["key"] = request.headers["x-api-key"]
        return httpx.Response(200, json={"role": "lead", "identity": "lead_1"})

    assert make(handler).me()["role"] == "lead" and seen["key"] == "secret-key"


def test_task_id_with_hash_and_slash_is_encoded_as_query_param():
    seen = {}

    def handler(request):
        seen["task"] = request.url.params["task_id"]
        seen["raw"] = str(request.url)
        return httpx.Response(200, json={"score": 0.8})

    make(handler).score("github:pallets/click#3877")
    assert seen["task"] == "github:pallets/click#3877" and "%23" in seen["raw"]


def test_api_errors_become_readable_messages():
    client = make(lambda r: httpx.Response(401, json={"detail": "Missing or invalid API key."}))
    with pytest.raises(ApiError, match="401: Missing or invalid API key"):
        client.scores()


def test_unreachable_api_is_reported_not_crashed():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ApiError, match="Cannot reach the API"):
        make(handler).me()


def test_override_posts_the_expected_body():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"score": 0.4})

    make(handler).override("t1", 0.4, "Blocked by vendor")
    assert seen["body"] == {"task_id": "t1", "score": 0.4, "reason": "Blocked by vendor"}