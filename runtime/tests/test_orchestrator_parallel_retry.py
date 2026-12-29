from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient

from .conftest import (
    agent_output_content,
    configure_mock_provider,
    create_project,
    openai_chat_response,
    set_mock,
    wait_for_json,
)


def test_independent_tasks_execute_in_parallel_waves(client: TestClient) -> None:
    project = create_project(client, "Parallel Project")
    configure_mock_provider(client)
    content = agent_output_content(summary="Wave task produced this summary.")
    active = 0
    max_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.15)
        active -= 1
        return httpx.Response(200, json=openai_chat_response(content))

    set_mock(handler)

    created = client.post(
        "/api/v1/runs",
        json={
            "project_id": project["id"],
            "goal": "Build a login page UI with a backend metrics API",
            "mode": "quick",
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    run = wait_for_json(
        client,
        f"/api/v1/runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=60,
    )
    assert run["status"] == "completed", run.get("error")

    roles = [task["role"] for task in run["tasks"]]
    assert "frontend" in roles and "backend" in roles
    assert max_active >= 2, "independent tasks in the same wave must overlap in time"

    # Dependent follow-ups must not start before every dependency completed.
    events = run["events"]
    started_index: dict[str, int] = {}
    completed_index: dict[str, int] = {}
    for index, event in enumerate(events):
        role = (event.get("data") or {}).get("role")
        if event["type"] == "task_started" and role:
            started_index.setdefault(role, index)
        if event["type"] == "task_completed" and role:
            completed_index.setdefault(role, index)
    assert "qa" in started_index
    assert started_index["qa"] > completed_index["frontend"]
    assert started_index["qa"] > completed_index["backend"]
    assert started_index["reviewer"] > completed_index["qa"]


def test_retryable_provider_failure_is_retried_and_recovers(
    client: TestClient,
) -> None:
    project = create_project(client, "Retry Project")
    configure_mock_provider(client)
    content = agent_output_content(summary="Recovered after retry.")
    calls = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 3:
            # Exhaust the provider adapter's internal retries so the agent
            # call fails with a retryable server error.
            return httpx.Response(503, json={"error": {"message": "transient outage"}})
        return httpx.Response(200, json=openai_chat_response(content))

    set_mock(handler)

    created = client.post(
        "/api/v1/runs",
        json={
            "project_id": project["id"],
            "goal": "Create a settings page UI",
            "mode": "quick",
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    run = wait_for_json(
        client,
        f"/api/v1/runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=60,
    )
    assert run["status"] == "completed", run.get("error")

    frontend_task = next(task for task in run["tasks"] if task["role"] == "frontend")
    assert frontend_task["status"] == "completed"
    assert frontend_task["attempt"] >= 2

    event_types = {event["type"] for event in run["events"]}
    assert "task_retry" in event_types
    retry_event = next(event for event in run["events"] if event["type"] == "task_retry")
    assert retry_event["task_id"] == frontend_task["id"]
    assert retry_event["data"]["attempt"] == 1

    # The failed attempt is recorded honestly (the agent-runs list endpoint
    # only surfaces completed runs by design, so query the table directly).
    from app.database.connection import get_connection

    with get_connection() as connection:
        rows = connection.execute(
            "SELECT status FROM agent_runs WHERE task_id = ?", (frontend_task["id"],)
        ).fetchall()
    statuses = [row["status"] for row in rows]
    assert "failed" in statuses
    assert "completed" in statuses
    assert calls["n"] >= 4


def test_non_retryable_provider_failure_fails_immediately(
    client: TestClient,
) -> None:
    project = create_project(client, "Policy Project")
    configure_mock_provider(client)

    async def handler(request: httpx.Request) -> httpx.Response:
        # 400 is not retryable: one request, no retries, no task_retry events.
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    set_mock(handler)

    created = client.post(
        "/api/v1/runs",
        json={
            "project_id": project["id"],
            "goal": "Create a settings page UI",
            "mode": "quick",
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    run = wait_for_json(
        client,
        f"/api/v1/runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=60,
    )
    assert run["status"] == "failed"
    frontend_task = next(task for task in run["tasks"] if task["role"] == "frontend")
    assert frontend_task["status"] == "failed"
    assert frontend_task["attempt"] == 1
    event_types = {event["type"] for event in run["events"]}
    assert "task_retry" not in event_types
    assert "task_failed" in event_types


def test_parallelism_cap_is_honored(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("NEXUS_MAX_PARALLEL_TASKS", "1")
    project = create_project(client, "Capped Project")
    configure_mock_provider(client)
    content = agent_output_content(summary="Capped wave task summary.")
    active = 0
    max_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.1)
        active -= 1
        return httpx.Response(200, json=openai_chat_response(content))

    set_mock(handler)

    created = client.post(
        "/api/v1/runs",
        json={
            "project_id": project["id"],
            "goal": "Build a login page UI with a backend metrics API",
            "mode": "quick",
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    run = wait_for_json(
        client,
        f"/api/v1/runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=60,
    )
    assert run["status"] == "completed", run.get("error")
    assert max_active == 1, "NEXUS_MAX_PARALLEL_TASKS=1 must serialize all tasks"
