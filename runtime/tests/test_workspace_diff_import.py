from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import create_project


def _write(client: TestClient, project_id: str, path: str, content: str) -> None:
    response = client.put(
        f"/api/v1/projects/{project_id}/files/content",
        json={"path": path, "content": content},
    )
    assert response.status_code == 200, response.text


def _mkdir(client: TestClient, project_id: str, path: str) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/files/directory",
        json={"path": path},
    )
    assert response.status_code == 201, response.text


def test_diff_between_two_files(client: TestClient) -> None:
    project = create_project(client, "Diff Project")
    project_id = project["id"]
    _mkdir(client, project_id, "docs")
    _write(client, project_id, "docs/a.txt", "one\ntwo\n")
    _write(client, project_id, "docs/b.txt", "one\nTWO\n")

    response = client.get(
        f"/api/v1/projects/{project_id}/files/diff",
        params={"from_path": "docs/a.txt", "to_path": "docs/b.txt"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lines_added"] == 1
    assert body["lines_removed"] == 1
    assert "-two" in body["diff"]
    assert "+TWO" in body["diff"]

    same = client.get(
        f"/api/v1/projects/{project_id}/files/diff",
        params={"from_path": "docs/a.txt", "to_path": "docs/a.txt"},
    )
    assert same.status_code == 200
    assert same.json()["lines_added"] == 0
    assert same.json()["lines_removed"] == 0
    assert same.json()["diff"] == []

    missing = client.get(
        f"/api/v1/projects/{project_id}/files/diff",
        params={"from_path": "docs/missing.txt", "to_path": "docs/a.txt"},
    )
    assert missing.status_code == 404


def test_import_copies_text_files_and_skips_binary(
    client: TestClient,
    tmp_path: Path,
) -> None:
    project = create_project(client, "Import Project")
    project_id = project["id"]
    source = tmp_path / "src"
    (source / "docs").mkdir(parents=True)
    (source / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    (source / "docs" / "notes.txt").write_text("note\n", encoding="utf-8")
    (source / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (source / "binary.txt").write_bytes(b"\xff\xfe\x00not-utf8")

    response = client.post(
        f"/api/v1/projects/{project_id}/files/import",
        json={"source_path": str(source)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 2
    assert body["skipped"] == []

    listing = client.get(f"/api/v1/projects/{project_id}/files").json()
    paths = {entry["path"] for entry in listing["entries"]}
    assert "hello.py" in paths
    assert "docs" in paths
    assert "image.png" not in paths
    assert "binary.txt" not in paths

    notes = client.get(
        f"/api/v1/projects/{project_id}/files/content",
        params={"path": "docs/notes.txt"},
    )
    assert notes.status_code == 200
    assert notes.json()["content"] == "note\n"

    missing_source = client.post(
        f"/api/v1/projects/{project_id}/files/import",
        json={"source_path": str(tmp_path / "nope")},
    )
    assert missing_source.status_code == 400


def test_import_skips_files_that_already_exist(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client, "Import Conflict Project")
    project_id = project["id"]
    source = tmp_path / "src"
    source.mkdir()
    (source / "hello.py").write_text("print('hi')\n", encoding="utf-8")

    existing = client.put(
        f"/api/v1/projects/{project_id}/files/content",
        json={"path": "hello.py", "content": "print('original')\n"},
    )
    assert existing.status_code == 200

    response = client.post(
        f"/api/v1/projects/{project_id}/files/import",
        json={"source_path": str(source)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 0
    assert body["skipped"] == ["hello.py"]

    content = client.get(
        f"/api/v1/projects/{project_id}/files/content",
        params={"path": "hello.py"},
    )
    assert content.json()["content"] == "print('original')\n"


def test_imported_files_use_private_permissions_on_posix(client: TestClient, tmp_path: Path) -> None:
    import os
    import stat

    if os.name == "nt":
        return

    project = create_project(client, "Private Import Project")
    source = tmp_path / "private-source"
    source.mkdir()
    (source / "private.txt").write_text("private content", encoding="utf-8")

    response = client.post(
        f"/api/v1/projects/{project['id']}/files/import",
        json={"source_path": str(source)},
    )
    assert response.status_code == 200, response.text
    imported = tmp_path / "workspaces" / project["id"] / "private.txt"
    assert stat.S_IMODE(imported.stat().st_mode) == 0o600


def test_import_rejects_symlink_source_directory(client: TestClient, tmp_path: Path) -> None:
    import pytest

    project = create_project(client, "Symlink Import Project")
    source = tmp_path / "actual-source"
    source.mkdir()
    link = tmp_path / "source-link"
    try:
        link.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    response = client.post(
        f"/api/v1/projects/{project['id']}/files/import",
        json={"source_path": str(link)},
    )
    assert response.status_code == 400
