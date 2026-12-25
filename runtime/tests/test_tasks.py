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


def test_task_requires_approval_and_persists_events(client: TestClient) -> None:
    created = client.post(
        "/api/v1/tasks",
        json={"title": "Build a page", "prompt": "Create a responsive landing page."},
    )
    assert created.status_code == 201
    task = created.json()
    assert task["status"] == "awaiting_approval"

    detail = client.get(f"/api/v1/tasks/{task['id']}")
    assert detail.status_code == 200
    assert [event["event_type"] for event in detail.json()["events"]] == ["created"]


def test_approve_moves_task_to_queue_but_does_not_execute_it(client: TestClient) -> None:
    task = client.post(
        "/api/v1/tasks",
        json={"title": "Review code", "prompt": "Review the project."},
    ).json()

    approved = client.post(f"/api/v1/tasks/{task['id']}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "queued"


def test_cancel_task_is_persisted_and_terminal(client: TestClient) -> None:
    task = client.post(
        "/api/v1/tasks",
        json={"title": "Cancel me", "prompt": "Do not execute this."},
    ).json()

    cancelled = client.post(f"/api/v1/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    retry = client.post(f"/api/v1/tasks/{task['id']}/approve")
    assert retry.status_code == 409


def test_task_rejects_unknown_project(client: TestClient) -> None:
    response = client.post(
        "/api/v1/tasks",
        json={
            "title": "Invalid project",
            "prompt": "This should not be stored.",
            "project_id": "00000000-0000-4000-8000-000000000000",
        },
    )
    assert response.status_code == 404


def test_task_rejects_blank_prompt_and_overlong_input(client: TestClient) -> None:
    blank = client.post(
        "/api/v1/tasks",
        json={"title": "   ", "prompt": "   "},
    )
    too_long = client.post(
        "/api/v1/tasks",
        json={"title": "Large", "prompt": "x" * 20_001},
    )
    assert blank.status_code == 422
    assert too_long.status_code == 422


def test_task_list_is_bounded_and_newest_first(client: TestClient) -> None:
    for name in ("First", "Second", "Third"):
        response = client.post(
            "/api/v1/tasks",
            json={"title": name, "prompt": f"Prompt for {name}"},
        )
        assert response.status_code == 201

    listed = client.get("/api/v1/tasks", params={"limit": 2})
    assert listed.status_code == 200
    assert len(listed.json()) == 2
    assert listed.json()[0]["title"] == "Third"
