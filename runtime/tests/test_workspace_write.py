import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client


def create_project(client: TestClient) -> dict:
    response = client.post("/api/v1/projects", json={"name": "Editor Test"})
    assert response.status_code == 201
    return response.json()


def test_create_new_file_requires_existing_parent(client: TestClient) -> None:
    project = create_project(client)
    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "src/main.py", "content": "print('first')\n"},
    )
    assert response.status_code == 404


def test_create_and_update_file_with_hash_precondition(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / "src").mkdir()
    initial = "print('first')\n"
    target = root / "src" / "main.py"
    target.write_text(initial, encoding="utf-8")
    initial_hash = hashlib.sha256(initial.encode("utf-8")).hexdigest()

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={
            "path": "src/main.py",
            "content": "print('updated')\n",
            "expected_sha256": initial_hash,
        },
    )

    assert response.status_code == 200
    assert response.json()["created"] is False
    assert target.read_text(encoding="utf-8") == "print('updated')\n"


def test_update_rejects_stale_hash_without_overwriting(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    original = "user change\n"
    target = root / "main.txt"
    target.write_text(original, encoding="utf-8")

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={
            "path": "main.txt",
            "content": "AI overwrite\n",
            "expected_sha256": "0" * 64,
        },
    )

    assert response.status_code == 409
    assert target.read_text(encoding="utf-8") == original


def test_update_existing_file_requires_expected_hash(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    target = tmp_path / "workspaces" / project["id"] / "main.txt"
    target.write_text("keep me", encoding="utf-8")

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "main.txt", "content": "replace me"},
    )

    assert response.status_code == 409
    assert target.read_text(encoding="utf-8") == "keep me"


def test_write_rejects_secret_and_traversal_paths(client: TestClient) -> None:
    project = create_project(client)
    for path in (".env", "../outside.txt", "src/../../outside.txt"):
        response = client.put(
            f"/api/v1/projects/{project['id']}/files/content",
            json={"path": path, "content": "not allowed"},
        )
        assert response.status_code == 400

def test_create_new_file_in_existing_directory(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / "src").mkdir()

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "src/new.py", "content": "print('new')\n"},
    )

    assert response.status_code == 200
    assert response.json()["created"] is True
    assert (root / "src" / "new.py").read_text(encoding="utf-8") == "print('new')\n"


def test_write_rejects_symlink_target_without_touching_outside_file(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    outside = tmp_path / "outside.txt"
    outside.write_text("outside remains unchanged", encoding="utf-8")
    try:
        (root / "linked.txt").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "linked.txt", "content": "must not replace target"},
    )

    assert response.status_code == 400
    assert outside.read_text(encoding="utf-8") == "outside remains unchanged"


def test_write_rejects_symlink_parent_directory(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (root / "linked-dir").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    response = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "linked-dir/new.txt", "content": "must not escape"},
    )

    assert response.status_code == 400
    assert not (outside / "new.txt").exists()


def test_save_endpoint_allows_only_local_frontend_origin(client: TestClient) -> None:
    allowed = client.options(
        "/api/v1/projects/00000000-0000-4000-8000-000000000000/files/content",
        headers={
            "origin": "http://127.0.0.1:5173",
            "access-control-request-method": "PUT",
            "access-control-request-headers": "content-type",
        },
    )
    denied = client.options(
        "/api/v1/projects/00000000-0000-4000-8000-000000000000/files/content",
        headers={
            "origin": "https://untrusted.example",
            "access-control-request-method": "PUT",
            "access-control-request-headers": "content-type",
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert denied.status_code == 400
