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


def test_project_list_starts_empty(client: TestClient) -> None:
    response = client.get("/api/v1/projects")

    assert response.status_code == 200
    assert response.json() == []


def test_create_project_persists_metadata_and_workspace(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        "/api/v1/projects",
        json={"name": "  Sample Project  ", "description": "  Local workspace  "},
    )

    assert response.status_code == 201
    project = response.json()
    assert project["name"] == "Sample Project"
    assert project["description"] == "Local workspace"
    assert project["workspace_path"] == project["id"]
    assert (tmp_path / "workspaces" / project["id"]).is_dir()

    listed = client.get("/api/v1/projects")
    assert len(listed.json()) == 1
    assert listed.json()[0]["id"] == project["id"]


def test_get_project_returns_404_for_unknown_id(client: TestClient) -> None:
    response = client.get("/api/v1/projects/00000000-0000-4000-8000-000000000000")

    assert response.status_code == 404


def test_project_name_must_not_be_blank(client: TestClient) -> None:
    response = client.post("/api/v1/projects", json={"name": "   "})

    assert response.status_code == 422


def test_invalid_project_identifier_is_rejected(client: TestClient) -> None:
    response = client.get("/api/v1/projects/../../etc/passwd")

    assert response.status_code in {404, 422}

def test_local_frontend_can_preflight_project_creation(client: TestClient) -> None:
    response = client.options(
        "/api/v1/projects",
        headers={
            "origin": "http://127.0.0.1:5173",
            "access-control-request-method": "POST",
            "access-control-request-headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
