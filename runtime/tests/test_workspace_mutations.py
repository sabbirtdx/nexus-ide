from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import approve, create_project


def _write(
    client: TestClient,
    project_id: str,
    path: str,
    content: str,
    *,
    expected_sha256: str | None = None,
) -> dict:
    payload: dict = {"path": path, "content": content}
    if expected_sha256 is not None:
        payload["expected_sha256"] = expected_sha256
    response = client.put(
        f"/api/v1/projects/{project_id}/files/content",
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _mkdir(client: TestClient, project_id: str, path: str) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": path},
    )
    assert response.status_code == 201, response.text


def test_create_directory_nested_listing_and_conflicts(client: TestClient) -> None:
    project = create_project(client, "Directory Project")
    project_id = project["id"]

    created = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": "src/utils"},
    )
    assert created.status_code == 201, created.text
    assert created.json() == {"project_id": project_id, "path": "src/utils", "kind": "directory"}

    root_listing = client.get(f"/api/v1/projects/{project_id}/files")
    assert root_listing.status_code == 200
    assert "src" in {entry["path"] for entry in root_listing.json()["entries"]}

    nested = client.get(f"/api/v1/projects/{project_id}/files", params={"path": "src"})
    assert nested.status_code == 200
    assert "src/utils" in {entry["path"] for entry in nested.json()["entries"]}

    duplicate = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": "src/utils"},
    )
    assert duplicate.status_code == 409

    _mkdir(client, project_id, "docs")
    _write(client, project_id, "docs/notes.txt", "notes\n")
    file_collision = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": "docs/notes.txt"},
    )
    assert file_collision.status_code == 409

    traversal = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": "../escape"},
    )
    assert traversal.status_code == 400


def test_search_returns_content_and_path_matches(client: TestClient) -> None:
    project = create_project(client, "Search Project")
    project_id = project["id"]
    _mkdir(client, project_id, "docs")
    _write(client, project_id, "docs/guide.md", "# Guide\nhello nexus searcher\nthird line\n")
    _write(client, project_id, "notes.txt", "unrelated text\n")

    response = client.get(
        f"/api/v1/projects/{project_id}/files/search",
        params={"q": "nexus"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["query"] == "nexus"
    content_hits = [match for match in body["matches"] if match["kind"] == "content"]
    assert content_hits
    assert content_hits[0]["path"] == "docs/guide.md"
    assert content_hits[0]["line"] == 2
    assert "nexus" in content_hits[0]["text"]
    assert body["scanned_files"] >= 2

    path_response = client.get(
        f"/api/v1/projects/{project_id}/files/search",
        params={"q": "guide"},
    )
    assert path_response.status_code == 200
    path_hits = [match for match in path_response.json()["matches"] if match["kind"] == "path"]
    assert path_hits
    assert path_hits[0]["path"] == "docs/guide.md"
    assert path_hits[0]["line"] == 0

    short = client.get(
        f"/api/v1/projects/{project_id}/files/search",
        params={"q": "x"},
    )
    assert short.status_code == 422

    missing = client.get(
        "/api/v1/projects/00000000-0000-4000-8000-000000000000/files/search",
        params={"q": "nexus"},
    )
    assert missing.status_code == 404


def test_delete_requires_exact_approval_and_preserves_file_on_conflict(
    client: TestClient,
) -> None:
    project = create_project(client, "Delete Project")
    project_id = project["id"]
    _mkdir(client, project_id, "docs")
    written = _write(client, project_id, "docs/old.md", "delete me\n")
    sha = written["sha256"]
    delete_url = f"/api/v1/projects/{project_id}/files/delete"
    content_url = f"/api/v1/projects/{project_id}/files/content"

    missing_approval = client.post(
        delete_url,
        json={"path": "docs/old.md", "expected_sha256": sha, "approval_id": ""},
    )
    assert missing_approval.status_code == 422

    wrong_payload = approve(
        client,
        "file_delete",
        project_id,
        {"path": "docs/old.md", "expected_sha256": "0" * 64},
    )
    denied = client.post(
        delete_url,
        json={"path": "docs/old.md", "expected_sha256": sha, "approval_id": wrong_payload},
    )
    assert denied.status_code == 403
    assert client.get(content_url, params={"path": "docs/old.md"}).status_code == 200

    wrong_kind = approve(
        client,
        "file_rename",
        project_id,
        {"path": "docs/old.md", "expected_sha256": sha},
    )
    kind_mismatch = client.post(
        delete_url,
        json={"path": "docs/old.md", "expected_sha256": sha, "approval_id": wrong_kind},
    )
    assert kind_mismatch.status_code == 403

    approval = approve(
        client,
        "file_delete",
        project_id,
        {"path": "docs/old.md", "expected_sha256": sha},
    )
    deleted = client.post(
        delete_url,
        json={"path": "docs/old.md", "expected_sha256": sha.upper(), "approval_id": approval},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert deleted.json()["path"] == "docs/old.md"
    assert client.get(content_url, params={"path": "docs/old.md"}).status_code == 404

    replay = client.post(
        delete_url,
        json={"path": "docs/old.md", "expected_sha256": sha, "approval_id": approval},
    )
    assert replay.status_code == 403


def test_delete_with_stale_hash_consumes_approval_but_keeps_file(
    client: TestClient,
) -> None:
    project = create_project(client, "Stale Delete Project")
    project_id = project["id"]
    first = _write(client, project_id, "keep.txt", "version one\n")
    stale_sha = first["sha256"]
    _write(
        client,
        project_id,
        "keep.txt",
        "version two\n",
        expected_sha256=stale_sha,
    )  # file changed after the stale view was taken

    approval = approve(
        client,
        "file_delete",
        project_id,
        {"path": "keep.txt", "expected_sha256": stale_sha},
    )
    response = client.post(
        f"/api/v1/projects/{project_id}/files/delete",
        json={"path": "keep.txt", "expected_sha256": stale_sha, "approval_id": approval},
    )
    assert response.status_code == 409

    content = client.get(
        f"/api/v1/projects/{project_id}/files/content",
        params={"path": "keep.txt"},
    )
    assert content.status_code == 200
    assert content.json()["content"] == "version two\n"


def test_rename_moves_file_with_approval_and_blocks_existing_destination(
    client: TestClient,
) -> None:
    project = create_project(client, "Rename Project")
    project_id = project["id"]
    _mkdir(client, project_id, "docs")
    written = _write(client, project_id, "docs/a.txt", "rename payload\n")
    sha = written["sha256"]
    rename_url = f"/api/v1/projects/{project_id}/files/rename"
    content_url = f"/api/v1/projects/{project_id}/files/content"

    wrong_payload = approve(
        client,
        "file_rename",
        project_id,
        {"from_path": "docs/a.txt", "to_path": "docs/other.txt", "expected_sha256": sha},
    )
    denied = client.post(
        rename_url,
        json={
            "from_path": "docs/a.txt",
            "to_path": "docs/b.txt",
            "expected_sha256": sha,
            "approval_id": wrong_payload,
        },
    )
    assert denied.status_code == 403

    approval = approve(
        client,
        "file_rename",
        project_id,
        {"from_path": "docs/a.txt", "to_path": "docs/b.txt", "expected_sha256": sha},
    )
    renamed = client.post(
        rename_url,
        json={
            "from_path": "docs/a.txt",
            "to_path": "docs/b.txt",
            "expected_sha256": sha,
            "approval_id": approval,
        },
    )
    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert body["renamed"] is True
    assert body["from_path"] == "docs/a.txt"
    assert body["path"] == "docs/b.txt"
    assert body["sha256"] == sha

    assert client.get(content_url, params={"path": "docs/a.txt"}).status_code == 404
    moved = client.get(content_url, params={"path": "docs/b.txt"})
    assert moved.status_code == 200
    assert moved.json()["content"] == "rename payload\n"

    replay = client.post(
        rename_url,
        json={
            "from_path": "docs/a.txt",
            "to_path": "docs/b.txt",
            "expected_sha256": sha,
            "approval_id": approval,
        },
    )
    assert replay.status_code == 403

    _write(client, project_id, "docs/existing.txt", "occupied\n")
    blocked_approval = approve(
        client,
        "file_rename",
        project_id,
        {"from_path": "docs/b.txt", "to_path": "docs/existing.txt", "expected_sha256": sha},
    )
    blocked = client.post(
        rename_url,
        json={
            "from_path": "docs/b.txt",
            "to_path": "docs/existing.txt",
            "expected_sha256": sha,
            "approval_id": blocked_approval,
        },
    )
    assert blocked.status_code == 409
    assert client.get(content_url, params={"path": "docs/b.txt"}).status_code == 200
    assert client.get(content_url, params={"path": "docs/existing.txt"}).json()["content"] == "occupied\n"
