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


def test_task_execution_requires_approval_and_uses_local_route(client, monkeypatch):
    from app.tasks import routes as task_routes

    async def local_route(*, task_type):
        assert task_type == "chat"
        return {"provider": "ollama", "model": "qwen-local"}

    scheduled = []
    monkeypatch.setattr(task_routes, "route_local_model", local_route)
    monkeypatch.setattr(
        task_routes,
        "launch_task",
        lambda task_id, provider, model: scheduled.append((task_id, provider, model)),
    )

    task = client.post(
        "/api/v1/tasks",
        json={"title": "Local answer", "prompt": "Explain a local task."},
    ).json()
    blocked = client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert blocked.status_code == 409

    client.post(f"/api/v1/tasks/{task['id']}/approve")
    started = client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert started.status_code == 202
    assert started.json()["status"] == "running"
    assert started.json()["execution_provider"] == "ollama"
    assert scheduled == [(task["id"], "ollama", "qwen-local")]


def test_task_execution_fails_cleanly_when_no_local_model_exists(client, monkeypatch):
    from app.tasks import routes as task_routes

    async def no_route(*, task_type):
        raise LookupError("No local models are available.")

    monkeypatch.setattr(task_routes, "route_local_model", no_route)
    task = client.post(
        "/api/v1/tasks",
        json={"title": "No model", "prompt": "Run locally."},
    ).json()
    client.post(f"/api/v1/tasks/{task['id']}/approve")
    response = client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert response.status_code == 409
    assert client.get(f"/api/v1/tasks/{task['id']}").json()["status"] == "queued"


def test_task_result_is_persisted_and_cannot_override_cancelled_state(client):
    from app.tasks.service import approve_task, cancel_task, finish_task, start_task

    task = client.post(
        "/api/v1/tasks",
        json={"title": "Result test", "prompt": "Return a result."},
    ).json()
    approve_task(task["id"])
    start_task(task["id"], "ollama", "local-test")
    finished = finish_task(
        task["id"],
        "A verified local model response.",
        provider="ollama",
        model="local-test",
    )
    assert finished["status"] == "succeeded"
    assert finished["result"] == "A verified local model response."

    second = client.post(
        "/api/v1/tasks",
        json={"title": "Cancellation wins", "prompt": "Do not store output."},
    ).json()
    approve_task(second["id"])
    start_task(second["id"], "ollama", "local-test")
    cancel_task(second["id"])
    after_cancel = finish_task(
        second["id"],
        "This must not overwrite cancellation.",
        provider="ollama",
        model="local-test",
    )
    assert after_cancel["status"] == "cancelled"
    assert after_cancel["result"] is None


def test_startup_recovery_marks_running_tasks_failed(client):
    from app.tasks.service import approve_task, recover_interrupted_tasks, start_task

    task = client.post(
        "/api/v1/tasks",
        json={"title": "Interrupted", "prompt": "Simulate a runtime restart."},
    ).json()
    approve_task(task["id"])
    start_task(task["id"], "ollama", "local-test")
    assert recover_interrupted_tasks() == 1
    detail = client.get(f"/api/v1/tasks/{task['id']}").json()
    assert detail["status"] == "failed"
    assert "restarted" in detail["error"]


def test_approved_task_runs_local_model_with_project_context(client, monkeypatch, tmp_path):
    from app.tasks import execution, routes as task_routes

    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "fake-local"}

    async def fake_generate(model, prompt):
        assert model == "fake-local"
        assert "Answer using local inference." in prompt
        assert "def app(): return 'project-context-loaded'" in prompt
        assert "untrusted reference data" in prompt
        return {"response": "Local execution completed."}

    monkeypatch.setattr(task_routes, "route_local_model", local_route)
    monkeypatch.setattr(execution.ollama, "generate", fake_generate)

    project = client.post("/api/v1/projects", json={"name": "Context execution"}).json()
    project_file = tmp_path / "workspaces" / project["id"] / "main.py"
    project_file.write_text("def app(): return 'project-context-loaded'\\n", encoding="utf-8")
    task = client.post(
        "/api/v1/tasks",
        json={
            "title": "Run local",
            "prompt": "Answer using local inference.",
            "project_id": project["id"],
        },
    ).json()
    client.post(f"/api/v1/tasks/{task['id']}/approve")
    started = client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert started.status_code == 202

    import time
    detail = client.get(f"/api/v1/tasks/{task['id']}").json()
    for _ in range(40):
        if detail["status"] != "running":
            break
        time.sleep(0.025)
        detail = client.get(f"/api/v1/tasks/{task['id']}").json()

    assert detail["status"] == "succeeded"
    assert detail["result"] == "Local execution completed."
    assert detail["execution_provider"] == "ollama"
    assert [event["event_type"] for event in detail["events"]][-1] == "execution_succeeded"


def test_running_task_can_be_cancelled_during_local_inference(client, monkeypatch):
    import threading
    import time
    from app.tasks import execution, routes as task_routes

    started_event = threading.Event()

    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "slow-local"}

    async def slow_generate(model, prompt):
        started_event.set()
        import asyncio
        await asyncio.sleep(30)
        return {"response": "This should never be saved."}

    monkeypatch.setattr(task_routes, "route_local_model", local_route)
    monkeypatch.setattr(execution.ollama, "generate", slow_generate)

    task = client.post(
        "/api/v1/tasks",
        json={"title": "Cancel inference", "prompt": "Wait for cancellation."},
    ).json()
    client.post(f"/api/v1/tasks/{task['id']}/approve")
    started = client.post(f"/api/v1/tasks/{task['id']}/execute")
    assert started.status_code == 202
    assert started_event.wait(timeout=2)

    cancelled = client.post(f"/api/v1/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    time.sleep(0.05)
    detail = client.get(f"/api/v1/tasks/{task['id']}").json()
    assert detail["status"] == "cancelled"
    assert detail["result"] is None
