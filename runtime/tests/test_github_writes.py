from __future__ import annotations

import base64
import hashlib
import json

import httpx
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override

from .conftest import approve

TOKEN = "ghp_" + "W9x8Y7z6V5u4T3s2R1q0P9o8N7m6L5k4J3h2"
REPO = "octocat/hello-world"
BASE_SHA = "a" * 40
NEW_SHA = "b" * 40
FILE_SHA = "c" * 40
COMMIT_SHA = "d" * 40


def _write_handler():
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        if path == "/user":
            return httpx.Response(
                200,
                json={"login": "octocat", "name": "The Octocat", "html_url": "https://github.com/octocat", "public_repos": 1},
            )
        if path == f"/repos/{REPO}/git/ref/heads/main" and method == "GET":
            return httpx.Response(200, json={"ref": "refs/heads/main", "object": {"sha": BASE_SHA}})
        if path == f"/repos/{REPO}/git/refs" and method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            assert body["ref"].startswith("refs/heads/")
            assert body["sha"] == BASE_SHA
            return httpx.Response(201, json={"ref": body["ref"], "object": {"sha": NEW_SHA}})
        if path.startswith(f"/repos/{REPO}/contents/") and method == "PUT":
            body = json.loads(request.content.decode("utf-8"))
            decoded = base64.b64decode(body["content"])
            assert b"hello nexus" in decoded
            assert body["branch"] == "feature/write-tests"
            return httpx.Response(
                200,
                json={
                    "content": {"sha": FILE_SHA},
                    "commit": {"sha": COMMIT_SHA, "html_url": f"https://github.com/{REPO}/commit/{COMMIT_SHA}"},
                },
            )
        if path == f"/repos/{REPO}/pulls" and method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            assert body["head"] == "feature/write-tests"
            return httpx.Response(
                201,
                json={"number": 7, "html_url": f"https://github.com/{REPO}/pull/7", "state": "open"},
            )
        return httpx.Response(404, json={"message": "not found"})

    return handler


def _connect(client: TestClient) -> None:
    set_transport_override(httpx.MockTransport(_write_handler()))
    connected = client.post("/api/v1/connections/github/connect", json={"token": TOKEN})
    assert connected.status_code == 200, connected.text


def test_github_branch_create_requires_exact_approval(client: TestClient) -> None:
    _connect(client)
    payload = {"action": "create_branch", "repo": REPO, "branch": "feature/write-tests", "base": "main"}

    missing = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/write-tests", "base": "main"},
    )
    assert missing.status_code == 403
    detail = missing.json()["detail"]
    assert "github_write" in detail
    assert "feature/write-tests" in detail

    wrong_payload = approve(
        client, "github_write", REPO, {"action": "create_branch", "repo": REPO, "branch": "other", "base": "main"}
    )
    mismatched = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/write-tests", "base": "main", "approval_id": wrong_payload},
    )
    assert mismatched.status_code == 403

    approval_id = approve(client, "github_write", REPO, payload)
    created = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/write-tests", "base": "main", "approval_id": approval_id},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["action"] == "create_branch"
    assert body["sha"] == BASE_SHA
    assert body["ref"] == "refs/heads/feature/write-tests"

    replay = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/write-tests", "base": "main", "approval_id": approval_id},
    )
    assert replay.status_code == 403

    audit = client.get("/api/v1/security/audit/export")
    assert "connection.github.write" in audit.text
    assert TOKEN not in audit.text
    assert "ghp_" not in audit.text


def test_github_commit_file_binds_content_hash(client: TestClient) -> None:
    _connect(client)
    content = "hello nexus from tests\n"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    fields = {
        "action": "commit_file",
        "repo": REPO,
        "path": "docs/notes.md",
        "branch": "feature/write-tests",
        "message": "Add notes",
        "content_sha256": digest,
        "sha": None,
    }

    stale = approve(
        client,
        "github_write",
        REPO,
        {**fields, "content_sha256": "0" * 64},
    )
    mismatched = client.post(
        "/api/v1/connections/github/commits",
        json={
            "repo": REPO,
            "path": "docs/notes.md",
            "message": "Add notes",
            "content": content,
            "branch": "feature/write-tests",
            "approval_id": stale,
        },
    )
    assert mismatched.status_code == 403

    approval_id = approve(client, "github_write", REPO, fields)
    changed_target = client.post(
        "/api/v1/connections/github/commits",
        json={
            "repo": REPO,
            "path": "docs/notes.md",
            "message": "Add notes",
            "content": content,
            "branch": "feature/write-tests",
            "sha": FILE_SHA,
            "approval_id": approval_id,
        },
    )
    assert changed_target.status_code == 403
    assert "payload no longer matches" in changed_target.json()["detail"].lower()

    committed = client.post(
        "/api/v1/connections/github/commits",
        json={
            "repo": REPO,
            "path": "docs/notes.md",
            "message": "Add notes",
            "content": content,
            "branch": "feature/write-tests",
            "approval_id": approval_id,
        },
    )
    assert committed.status_code == 200, committed.text
    body = committed.json()
    assert body["commit_sha"] == COMMIT_SHA
    assert body["file_sha"] == FILE_SHA
    assert body["content_sha256"] == digest


def test_github_create_pull_request_with_approval(client: TestClient) -> None:
    _connect(client)
    payload = {
        "action": "create_pull_request",
        "repo": REPO,
        "title": "Add notes",
        "head": "feature/write-tests",
        "base": "main",
        "body": "Automated test PR.",
    }

    missing = client.post(
        "/api/v1/connections/github/pulls",
        json={"repo": REPO, "title": "Add notes", "head": "feature/write-tests", "base": "main", "body": "Automated test PR."},
    )
    assert missing.status_code == 403
    assert "github_write" in missing.json()["detail"]

    approval_id = approve(client, "github_write", REPO, payload)
    created = client.post(
        "/api/v1/connections/github/pulls",
        json={
            "repo": REPO,
            "title": "Add notes",
            "head": "feature/write-tests",
            "base": "main",
            "body": "Automated test PR.",
            "approval_id": approval_id,
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["number"] == 7
    assert body["state"] == "open"
    assert body["html_url"].endswith("/pull/7")


def test_github_write_validation_rejects_bad_input(client: TestClient) -> None:
    _connect(client)
    cases = [
        ("/api/v1/connections/github/branches", {"repo": "not-a-repo", "branch": "x", "base": "main"}, "owner/name", 400),
        ("/api/v1/connections/github/branches", {"repo": REPO, "branch": "bad..branch", "base": "main"}, "..", 400),
        ("/api/v1/connections/github/commits", {"repo": REPO, "path": "../etc/passwd", "message": "m", "content": "c", "branch": "main"}, "..", 400),
        # Schema-level length cap is enforced by pydantic before the service layer.
        ("/api/v1/connections/github/pulls", {"repo": REPO, "title": "t", "head": "h", "base": "main", "body": "b" * 4001}, "max_length", 422),
    ]
    for path, payload, expected, status in cases:
        response = client.post(path, json=payload)
        assert response.status_code == status, (path, response.text)
        assert expected in response.text, (path, response.text)


def test_github_write_requires_connected_token(client: TestClient) -> None:
    response = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/x", "base": "main"},
    )
    assert response.status_code == 400
    assert "not connected" in response.json()["detail"].lower()


def test_github_write_surfaces_github_validation_errors(client: TestClient) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "octocat"})
        if request.url.path == f"/repos/{REPO}/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": BASE_SHA}})
        if request.url.path == f"/repos/{REPO}/git/refs":
            return httpx.Response(422, json={"message": "Reference already exists", "errors": [{"code": "already_exists"}]})
        return httpx.Response(404, json={"message": "not found"})

    set_transport_override(httpx.MockTransport(handler))
    connected = client.post("/api/v1/connections/github/connect", json={"token": TOKEN})
    assert connected.status_code == 200, connected.text

    payload = {"action": "create_branch", "repo": REPO, "branch": "feature/dup", "base": "main"}
    approval_id = approve(client, "github_write", REPO, payload)
    response = client.post(
        "/api/v1/connections/github/branches",
        json={"repo": REPO, "branch": "feature/dup", "base": "main", "approval_id": approval_id},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "422" in detail
    assert "already exists" in detail
