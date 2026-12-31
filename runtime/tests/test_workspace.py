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
    response = client.post("/api/v1/projects", json={"name": "Workspace Test"})
    assert response.status_code == 201
    return response.json()


def test_list_and_read_project_text_file(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / "src").mkdir()
    (root / "src" / "hello.py").write_text("print('hello')\n", encoding="utf-8")

    listing = client.get(f"/api/v1/projects/{project['id']}/files")
    assert listing.status_code == 200
    assert listing.json()["entries"][0]["kind"] == "directory"

    nested = client.get(f"/api/v1/projects/{project['id']}/files", params={"path": "src"})
    assert nested.status_code == 200
    assert nested.json()["entries"][0]["path"] == "src/hello.py"

    content = client.get(
        f"/api/v1/projects/{project['id']}/files/content",
        params={"path": "src/hello.py"},
    )
    assert content.status_code == 200
    assert content.json()["content"] == "print('hello')\n"


def test_workspace_api_rejects_parent_path_traversal(client: TestClient) -> None:
    project = create_project(client)
    response = client.get(
        f"/api/v1/projects/{project['id']}/files/content",
        params={"path": "../../etc/passwd"},
    )
    assert response.status_code == 400


def test_workspace_api_hides_environment_files(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / ".env").write_text("SECRET=value", encoding="utf-8")
    (root / ".env.local").write_text("SECRET=value", encoding="utf-8")
    (root / ".gitignore").write_text("node_modules", encoding="utf-8")

    response = client.get(f"/api/v1/projects/{project['id']}/files")
    names = {item["name"] for item in response.json()["entries"]}

    assert ".env" not in names
    assert ".env.local" not in names
    assert ".gitignore" in names


def test_workspace_api_rejects_large_text_preview(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / "large.txt").write_text("x" * (1_048_577), encoding="utf-8")

    response = client.get(
        f"/api/v1/projects/{project['id']}/files/content",
        params={"path": "large.txt"},
    )
    assert response.status_code == 413


def test_workspace_api_does_not_follow_symlinks(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    try:
        (root / "linked.txt").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    listing = client.get(f"/api/v1/projects/{project['id']}/files")
    assert "linked.txt" not in {item["name"] for item in listing.json()["entries"]}

    content = client.get(
        f"/api/v1/projects/{project['id']}/files/content",
        params={"path": "linked.txt"},
    )
    assert content.status_code == 400


def test_project_workspace_directories_are_private_on_posix(client: TestClient, tmp_path: Path) -> None:
    import os
    import stat

    if os.name == "nt":
        pytest.skip("POSIX permission modes are not used on Windows.")

    project = create_project(client)
    workspace_root = tmp_path / "workspaces"
    project_root = workspace_root / project["id"]

    assert stat.S_IMODE(workspace_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(project_root.stat().st_mode) == 0o700

    os.chmod(workspace_root, 0o755)
    os.chmod(project_root, 0o755)
    response = client.get(f"/api/v1/projects/{project['id']}/files")
    assert response.status_code == 200
    assert stat.S_IMODE(workspace_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(project_root.stat().st_mode) == 0o700



def test_atomic_workspace_rewrite_removes_group_and_other_permissions(tmp_path: Path) -> None:
    import hashlib
    import os
    import stat

    if os.name == "nt" or not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("POSIX descriptor-based permission enforcement is required.")

    from app.workspace.secure_fs import atomic_write

    root = tmp_path / "private-workspace"
    root.mkdir(mode=0o700)
    target = root / "shared.txt"
    target.write_text("before", encoding="utf-8")
    os.chmod(target, 0o644)
    before_hash = hashlib.sha256(b"before").hexdigest()

    created, digest = atomic_write(root, ["shared.txt"], b"after", before_hash)

    assert created is False
    assert digest == hashlib.sha256(b"after").hexdigest()
    assert target.read_text(encoding="utf-8") == "after"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_atomic_workspace_rewrite_preserves_owner_execute_only(tmp_path: Path) -> None:
    import hashlib
    import os
    import stat

    if os.name == "nt" or not hasattr(os, "O_NOFOLLOW"):
        pytest.skip("POSIX descriptor-based permission enforcement is required.")

    from app.workspace.secure_fs import atomic_write

    root = tmp_path / "private-workspace"
    root.mkdir(mode=0o700)
    target = root / "tool.sh"
    target.write_text("#!/bin/sh\\necho safe\\n", encoding="utf-8")
    os.chmod(target, 0o755)
    before = target.read_bytes()
    before_hash = hashlib.sha256(before).hexdigest()

    atomic_write(root, ["tool.sh"], b"#!/bin/sh\\necho updated\\n", before_hash)

    assert stat.S_IMODE(target.stat().st_mode) == 0o700


def test_project_root_symlink_is_rejected(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client)
    project_root = tmp_path / "workspaces" / project["id"]
    outside = tmp_path / "outside-project"
    outside.mkdir()
    (outside / "private.txt").write_text("outside", encoding="utf-8")

    project_root.rmdir()
    try:
        project_root.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    response = client.get(f"/api/v1/projects/{project['id']}/files")
    assert response.status_code == 400
    assert "symbolic link" in response.json()["detail"].lower()


def test_workspace_bounded_reader_rejects_files_over_limit(tmp_path: Path) -> None:
    from app.workspace.service import (
        WorkspaceFileTooLargeError,
        _read_bounded_bytes,
    )

    target = tmp_path / "oversized.txt"
    target.write_bytes(b"x" * 100)
    with pytest.raises(WorkspaceFileTooLargeError):
        _read_bounded_bytes(target, 10)
