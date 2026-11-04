"""Thin client for the AI-EVE API. The dashboard never touches the database directly,
so every access rule (roles, ownership, audit log) is enforced by the API."""

import httpx


class ApiError(Exception):
    """Raised with a readable message when the API cannot be reached or says no."""


class ApiClient:
    def __init__(self, base_url: str, api_key: str, transport=None, timeout: float = 15.0):
        self._http = httpx.Client(base_url=base_url.rstrip("/"),
                                  headers={"X-API-Key": api_key},
                                  timeout=timeout, transport=transport)

    def _request(self, method: str, path: str, **kwargs):
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.RequestError as err:
            raise ApiError(f"Cannot reach the API: {err}") from err
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ApiError(f"{response.status_code}: {detail}")
        return response.json()

    def me(self) -> dict:
        return self._request("GET", "/me")

    def scores(self) -> dict:
        return self._request("GET", "/scores")

    def score(self, task_id: str) -> dict:
        return self._request("GET", "/score", params={"task_id": task_id})

    def evidence(self, task_id: str) -> list:
        return self._request("GET", "/evidence", params={"task_id": task_id})

    def override(self, task_id: str, score: float, reason: str) -> dict:
        return self._request("POST", "/override",
                             json={"task_id": task_id, "score": score, "reason": reason})

    def export(self, person_id: str) -> dict:
        return self._request("GET", f"/people/{person_id}/export")

    def tasks(self) -> dict:
        return self._request("GET", "/tasks")

    def deadline(self, task_id: str) -> dict:
        return self._request("GET", "/deadline", params={"task_id": task_id})

    def set_deadline(self, task_id: str, due_at: str, reason: str) -> dict:
        return self._request("POST", "/deadline",
                             json={"task_id": task_id, "due_at": due_at, "reason": reason})

    def people(self) -> dict:
        return self._request("GET", "/summary/people")

    def person_summary(self, person_id: str) -> dict:
        return self._request("GET", f"/people/{person_id}/summary")