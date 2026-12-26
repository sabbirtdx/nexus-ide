from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from .conftest import (
    agent_output_content,
    blocked_sandbox,
    configure_mock_provider,
    create_project,
    openai_chat_response,
    set_mock,
    wait_for_json,
)


def test_condition_workflow_completes_when_rule_matches(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Gate check",
            "steps": [
                {
                    "key": "check",
                    "type": "condition",
                    "rule": {
                        "path": "context.flag",
                        "operator": "equals",
                        "value": "go",
                        "on_false": "stop",
                    },
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    assert created.json()["step_count"] == 1

    started = client.post(
        f"/api/v1/workflows/{workflow_id}/run", json={"context": {"flag": "go"}}
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "completed", run.get("error")
    assert run["steps_state"][0]["status"] == "completed"
    assert run["steps_state"][0]["output"]["passed"] is True
    assert "1/1 steps completed" in run["summary"]


def test_condition_workflow_fails_when_rule_fails(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Failing check",
            "steps": [
                {
                    "key": "check",
                    "type": "condition",
                    "rule": {
                        "path": "context.flag",
                        "operator": "equals",
                        "value": "go",
                        "on_false": "fail",
                    },
                }
            ],
        },
    )
    workflow_id = created.json()["id"]
    started = client.post(
        f"/api/v1/workflows/{workflow_id}/run", json={"context": {"flag": "no"}}
    )
    run_id = started.json()["id"]

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "failed"
    assert run["steps_state"][0]["status"] == "failed"
    assert "did not complete" in run["error"] or "fail" in run["error"].lower()


def test_approval_gate_pauses_then_resumes_workflow(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Approval gate flow",
            "steps": [
                {"key": "gate", "type": "approval_gate", "message": "Continue the workflow?"},
                {
                    "key": "after",
                    "type": "condition",
                    "rule": {"path": "context.stage", "operator": "exists"},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]

    started = client.post(
        f"/api/v1/workflows/{workflow_id}/run", json={"context": {"stage": "one"}}
    )
    run_id = started.json()["id"]

    waiting = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] == "awaiting_approval",
        timeout=15,
    )
    gate_state = waiting["steps_state"][0]
    assert gate_state["status"] == "awaiting_approval"
    approval_id = gate_state["output"]["approval_id"]

    approval = client.get(f"/api/v1/approvals/{approval_id}")
    assert approval.status_code == 200
    record = approval.json()
    assert record["kind"] == "workflow_gate"
    assert record["subject_id"] == run_id
    assert record["payload"]["workflow_run_id"] == run_id
    assert record["payload"]["step_key"] == "gate"
    assert record["payload"]["step_type"] == "approval_gate"
    assert record["payload"]["title"]

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"approved": True, "note": "go"}
    )
    assert decided.status_code == 200

    resumed = client.post(f"/api/v1/workflow-runs/{run_id}/resume", json={})
    assert resumed.status_code == 200

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "completed", run.get("error")
    assert all(step["status"] == "completed" for step in run["steps_state"])

    consumed = client.get(f"/api/v1/approvals/{approval_id}")
    assert consumed.json()["status"] == "consumed"


def test_denied_gate_cancels_workflow(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={"name": "Denied gate", "steps": [{"key": "gate", "type": "approval_gate"}]},
    )
    workflow_id = created.json()["id"]
    started = client.post(f"/api/v1/workflows/{workflow_id}/run", json={})
    run_id = started.json()["id"]

    waiting = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] == "awaiting_approval",
        timeout=15,
    )
    approval_id = waiting["steps_state"][0]["output"]["approval_id"]
    client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"approved": False, "note": "no"}
    )
    client.post(f"/api/v1/workflow-runs/{run_id}/resume", json={})

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "cancelled"
    assert run["steps_state"][0]["status"] == "rejected"


def test_cancel_pending_gate_workflow(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={"name": "Cancellable", "steps": [{"key": "gate", "type": "approval_gate"}]},
    )
    workflow_id = created.json()["id"]
    started = client.post(f"/api/v1/workflows/{workflow_id}/run", json={})
    run_id = started.json()["id"]

    wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] == "awaiting_approval",
        timeout=15,
    )

    cancelled = client.post(f"/api/v1/workflow-runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    run = cancelled.json()
    assert run["status"] == "cancelled"
    approval_id = run["steps_state"][0]["output"]["approval_id"]
    approval = client.get(f"/api/v1/approvals/{approval_id}")
    assert approval.json()["status"] == "expired"


def test_agent_workflow_uses_mocked_provider(client: TestClient) -> None:
    project = create_project(client, "Workflow Project")
    configure_mock_provider(client)

    import httpx

    from .conftest import openai_chat_response as chat

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat("Workflow agent summary."))

    set_mock(handler)

    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Agent workflow",
            "project_id": project["id"],
            "steps": [
                {
                    "key": "plan",
                    "type": "agent",
                    "role": "planner",
                    "instructions": "Summarize the implementation approach.",
                    "max_tokens": 500,
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]

    started = client.post(f"/api/v1/workflows/{workflow_id}/run", json={})
    run_id = started.json()["id"]

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=45,
    )
    assert run["status"] == "completed", run.get("error")
    step = run["steps_state"][0]
    assert step["status"] == "completed"
    assert step["output"]["summary"] == "Workflow agent summary."
    assert step["output"]["provider_id"] == "openai_compatible"
    assert step["output"]["model"] == "mock-model"

    usage = client.get("/api/v1/usage", params={"project_id": project["id"]})
    assert usage.json()["totals"]["calls"] >= 1

    memory = client.get("/api/v1/memory", params={"project_id": project["id"]})
    assert any(entry["kind"] == "task_summary" for entry in memory.json())


def test_command_step_fails_honestly_when_sandbox_blocked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.terminal.service.detect_sandbox", blocked_sandbox)
    monkeypatch.setattr("app.workflows.service.detect_sandbox", blocked_sandbox)

    project = create_project(client, "Command Project")
    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Command flow",
            "project_id": project["id"],
            "steps": [
                {
                    "key": "run_cmd",
                    "type": "command",
                    "command": "echo hello",
                    "timeout_seconds": 10,
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]

    started = client.post(f"/api/v1/workflows/{workflow_id}/run", json={})
    run_id = started.json()["id"]

    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "failed"
    step = run["steps_state"][0]
    assert step["status"] == "failed"
    assert "bubblewrap" in step["error"].lower()
    assert "cannot run" in run["error"]


def test_workflow_validation_rejects_invalid_definitions(client: TestClient) -> None:
    no_project_agent = client.post(
        "/api/v1/workflows",
        json={
            "name": "Bad agent",
            "steps": [{"key": "a", "type": "agent", "role": "planner", "instructions": "do it"}],
        },
    )
    assert no_project_agent.status_code == 400
    assert "project" in no_project_agent.json()["detail"].lower()

    unknown_type = client.post(
        "/api/v1/workflows",
        json={"name": "Bad type", "steps": [{"key": "a", "type": "teleport"}]},
    )
    assert unknown_type.status_code == 400

    duplicate_keys = client.post(
        "/api/v1/workflows",
        json={
            "name": "Dup keys",
            "steps": [
                {"key": "same", "type": "approval_gate"},
                {"key": "same", "type": "approval_gate"},
            ],
        },
    )
    assert duplicate_keys.status_code == 400

    empty_steps = client.post(
        "/api/v1/workflows", json={"name": "Empty", "steps": []}
    )
    assert empty_steps.status_code == 422

    bad_schedule = client.post(
        "/api/v1/workflows",
        json={
            "name": "Scheduled",
            "steps": [{"key": "g", "type": "approval_gate"}],
            "schedule": {"enabled": True, "interval_minutes": 1},
        },
    )
    assert bad_schedule.status_code == 400

    unknown_role = client.post(
        "/api/v1/workflows",
        json={
            "name": "Bad role",
            "project_id": None,
            "steps": [{"key": "a", "type": "agent", "role": "wizard", "instructions": "x"}],
        },
    )
    assert unknown_role.status_code == 400

    missing_workflow = client.get("/api/v1/workflows/00000000-0000-4000-8000-000000000000")
    assert missing_workflow.status_code == 404

    missing_run = client.get("/api/v1/workflow-runs/00000000-0000-4000-8000-000000000000")
    assert missing_run.status_code == 404


def test_workflow_list_update_and_delete(client: TestClient) -> None:
    created = client.post(
        "/api/v1/workflows",
        json={"name": "Editable", "steps": [{"key": "g", "type": "approval_gate"}]},
    )
    workflow_id = created.json()["id"]

    updated = client.patch(
        f"/api/v1/workflows/{workflow_id}", json={"description": "updated description"}
    )
    assert updated.status_code == 200
    assert updated.json()["description"] == "updated description"

    listed = client.get("/api/v1/workflows")
    assert listed.status_code == 200
    assert any(item["id"] == workflow_id for item in listed.json())

    runs = client.get("/api/v1/workflow-runs")
    assert runs.status_code == 200
    assert isinstance(runs.json(), list)

    deleted = client.delete(f"/api/v1/workflows/{workflow_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    again = client.delete(f"/api/v1/workflows/{workflow_id}")
    assert again.status_code == 404


def _create_gate_workflow(client: TestClient) -> str:
    created = client.post(
        "/api/v1/workflows",
        json={
            "name": "Recovery gate",
            "steps": [
                {"key": "gate", "type": "approval_gate", "message": "Continue?"},
                {
                    "key": "after",
                    "type": "condition",
                    "rule": {"path": "context.stage", "operator": "exists"},
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_startup_recovery_fails_stale_workflow_run_and_expires_gate(
    client: TestClient,
) -> None:
    from app.database.connection import get_connection
    from app.workflows.service import recover_stale_workflow_runs

    workflow_id = _create_gate_workflow(client)
    started = client.post(
        f"/api/v1/workflows/{workflow_id}/run", json={"context": {"stage": "one"}}
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]

    waiting = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] == "awaiting_approval",
        timeout=15,
    )
    approval_id = waiting["steps_state"][0]["output"]["approval_id"]

    # Simulate a crash inside the gate window: approval created, status write lost.
    with get_connection() as connection:
        connection.execute(
            "UPDATE workflow_runs SET status = 'running', finished_at = NULL WHERE id = ?",
            (run_id,),
        )

    assert recover_stale_workflow_runs() == 1
    assert recover_stale_workflow_runs() == 0

    run = client.get(f"/api/v1/workflow-runs/{run_id}").json()
    assert run["status"] == "failed"
    assert "runtime restart" in run["error"]
    gate_state = run["steps_state"][0]
    assert gate_state["status"] == "failed"
    assert "runtime restart" in gate_state["error"]
    assert run["steps_state"][1]["status"] == "skipped"

    approval = client.get(f"/api/v1/approvals/{approval_id}").json()
    assert approval["status"] == "expired"


def test_startup_recovery_leaves_awaiting_approval_workflow_resumable(
    client: TestClient,
) -> None:
    from app.workflows.service import recover_stale_workflow_runs

    workflow_id = _create_gate_workflow(client)
    started = client.post(
        f"/api/v1/workflows/{workflow_id}/run", json={"context": {"stage": "one"}}
    )
    run_id = started.json()["id"]
    waiting = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] == "awaiting_approval",
        timeout=15,
    )
    approval_id = waiting["steps_state"][0]["output"]["approval_id"]

    # A paused run survives a restart: the gate approval is still pending in the
    # database, so the approval poller can resume it after the decision.
    assert recover_stale_workflow_runs() == 0
    still = client.get(f"/api/v1/workflow-runs/{run_id}").json()
    assert still["status"] == "awaiting_approval"
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "pending"

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"approved": True, "note": "go"}
    )
    assert decided.status_code == 200
    client.post(f"/api/v1/workflow-runs/{run_id}/resume", json={})
    run = wait_for_json(
        client,
        f"/api/v1/workflow-runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "completed", run.get("error")
