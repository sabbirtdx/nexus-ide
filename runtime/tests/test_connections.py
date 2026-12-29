from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override

from .conftest import approve

TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4P5q6R7s8"


def _github_handler(
    *,
    user_status: int = 200,
    user_payload: dict | None = None,
    repos_payload: list | None = None,
):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.github.com"
        if request.url.path == "/user":
            if user_status != 200:
                return httpx.Response(user_status, json={"message": "Bad credentials"})
            return httpx.Response(200, json=user_payload or {})
        if request.url.path == "/user/repos":
            return httpx.Response(200, json=repos_payload or [])
        return httpx.Response(404, json={"message": "not found"})

    return handler


def test_connections_catalog_is_honest_about_missing_integrations(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/connections")
    assert response.status_code == 200
    body = response.json()
    by_id = {item["id"]: item for item in body["connections"]}
    assert by_id["github"]["state"] == "IMPLEMENTED WITH APPROVAL-GATED WRITES"
    assert by_id["github"]["connected"] is False
    assert by_id["local_workspace"]["state"] == "IMPLEMENTED"
    for missing in ("vercel", "netlify", "docker", "slack"):
        assert by_id[missing]["state"] == "NOT IMPLEMENTED"
    assert body["github"]["connected"] is False
    assert body["github"]["read_only"] is False
    assert body["github"]["write_actions"] == ["create_branch", "commit_file", "create_pull_request"]
    assert body["github"]["requirements"]["kind"] == "credential_delete"
    assert "push" in " ".join(body["notes"]).lower()
    text = json.dumps(body)
    assert "api_key" not in text or "token" in text.lower()


def test_github_connect_rejects_invalid_tokens(client: TestClient) -> None:
    response = client.post("/api/v1/connections/github/connect", json={"token": "  spaced token  "})
    assert response.status_code == 400
    assert "valid" in response.json()["detail"].lower()


def test_github_connect_failure_is_reported_without_storing_credential(
    client: TestClient,
) -> None:
    set_transport_override(httpx.MockTransport(_github_handler(user_status=401)))

    response = client.post("/api/v1/connections/github/connect", json={"token": TOKEN})
    assert response.status_code == 502
    assert "401" in response.json()["detail"]

    overview = client.get("/api/v1/connections")
    assert overview.json()["github"]["connected"] is False

    test = client.post("/api/v1/connections/github/test")
    assert test.status_code == 400
    assert "not connected" in test.json()["detail"].lower()


def test_github_connect_test_repos_and_disconnect_with_approval(
    client: TestClient,
) -> None:
    repos = [
        {
            "full_name": "octocat/hello-world",
            "description": "Demo repository",
            "private": False,
            "html_url": "https://github.com/octocat/hello-world",
            "default_branch": "main",
            "updated_at": "2026-01-01T00:00:00Z",
        }
    ]
    set_transport_override(
        httpx.MockTransport(
            _github_handler(
                user_payload={
                    "login": "octocat",
                    "name": "The Octocat",
                    "html_url": "https://github.com/octocat",
                    "public_repos": 1,
                },
                repos_payload=repos,
            )
        )
    )

    connected = client.post("/api/v1/connections/github/connect", json={"token": TOKEN})
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["connected"] is True
    assert body["login"] == "octocat"
    assert body["key_hint"]
    assert TOKEN not in json.dumps(body)

    overview = client.get("/api/v1/connections")
    github = overview.json()["github"]
    assert github["connected"] is True
    assert github["key_hint"]
    assert TOKEN not in json.dumps(overview.json())

    tested = client.post("/api/v1/connections/github/test")
    assert tested.status_code == 200
    assert tested.json()["ok"] is True
    assert tested.json()["login"] == "octocat"

    listed = client.get("/api/v1/connections/github/repos")
    assert listed.status_code == 200
    repos_body = listed.json()
    assert repos_body["count"] == 1
    assert repos_body["repos"][0]["full_name"] == "octocat/hello-world"
    assert repos_body["read_only"] is True
    assert "read-only" in repos_body["note"]

    audit = client.get("/api/v1/security/audit/export")
    assert audit.status_code == 200
    assert TOKEN not in audit.text
    assert "ghp_" not in audit.text

    no_approval = client.delete("/api/v1/connections/github")
    assert no_approval.status_code == 403
    assert "credential_delete" in no_approval.json()["detail"]

    approval_id = approve(client, "credential_delete", "github", {"integration": "github"})
    disconnected = client.delete(
        "/api/v1/connections/github", params={"approval_id": approval_id}
    )
    assert disconnected.status_code == 200, disconnected.text
    assert disconnected.json()["disconnected"] is True
    assert disconnected.json()["credential_removed"] is True

    after = client.get("/api/v1/connections")
    assert after.json()["github"]["connected"] is False

    test_after = client.post("/api/v1/connections/github/test")
    assert test_after.status_code == 400
