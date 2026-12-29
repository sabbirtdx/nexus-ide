from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override

from .conftest import configure_mock_provider, create_project, openai_chat_response, wait_for_json


def test_security_overview_lists_controls_and_truthful_gaps(client: TestClient) -> None:
    response = client.get("/api/v1/security/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["global_stop"]["active"] is False
    assert set(body["counts"]) >= {
        "pending_approvals",
        "pending_proposals",
        "audit_entries",
        "failed_runs_last_7d",
        "enabled_providers",
    }
    controls = {item["id"]: item for item in body["controls"]}
    assert controls["emergency_stop"]["state"] == "IMPLEMENTED"
    assert controls["approvals"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert controls["disk_encryption"]["state"] == "NOT IMPLEMENTED"
    assert controls["multi_user_rbac"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert controls["remote_access"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert "proxy" in controls["loopback_binding"]["detail"].lower() or "proxied" in controls["loopback_binding"]["detail"].lower()
    assert controls["terminal_sandbox"]["state"] in {
        "BLOCKED ON THIS HOST",
        "AVAILABLE ON THIS HOST",
    }
    assert body["active"]["agent_runs"] == []
    assert body["active"]["workflow_runs"] == []


def test_audit_log_export_has_no_secret_material(client: TestClient) -> None:
    secret = "sk-abcdef1234567890abcdef"
    configured = client.put(
        "/api/v1/providers/openai_compatible",
        json={"enabled": True, "api_key": secret, "default_model": "remote-model"},
    )
    assert configured.status_code == 200, configured.text
    assert secret not in configured.text

    logs = client.get("/api/v1/security/audit")
    assert logs.status_code == 200
    body = logs.json()
    assert body["count"] >= 1
    assert all("action" in item and "created_at" in item for item in body["logs"])
    assert secret not in json.dumps(body)

    export = client.get("/api/v1/security/audit/export")
    assert export.status_code == 200
    export_body = export.json()
    assert export_body["format"] == "nexus-audit-v1"
    assert export_body["count"] >= 1
    assert secret not in export.text

    filtered = client.get("/api/v1/security/audit", params={"action": "provider.configure"})
    assert filtered.status_code == 200
    assert all(item["action"] == "provider.configure" for item in filtered.json()["logs"])


def test_diagnostics_never_expose_credentials(client: TestClient) -> None:
    client.put(
        "/api/v1/providers/openai_compatible",
        json={"enabled": False, "api_key": "sk-abcdef1234567890abcdef", "default_model": "m"},
    )

    diagnostics = client.get("/api/v1/security/diagnostics")
    assert diagnostics.status_code == 200
    body = diagnostics.json()
    assert body["runtime"]["app_version"]
    assert body["runtime"]["python"]
    check_names = {item["name"] for item in body["checks"]}
    assert {"data_dir_writable", "database_integrity"} <= check_names
    assert body["summary"]["global_stop"] is False
    assert "sk-abcdef" not in diagnostics.text
    assert "api_key" not in diagnostics.text


def test_global_stop_blocks_new_work_and_resume_restores_it(
    client: TestClient,
) -> None:
    configure_mock_provider(client)
    project = create_project(client, "Stop Project")

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.6)
        return httpx.Response(200, json=openai_chat_response("slow reply"))

    set_transport_override(httpx.MockTransport(slow_handler))

    created = client.post(
        "/api/v1/runs",
        json={"project_id": project["id"], "goal": "Build a backend status API", "mode": "quick"},
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]

    stopped = client.post(
        "/api/v1/security/stop-all", json={"reason": "emergency drill"}
    )
    assert stopped.status_code == 200, stopped.text
    stop_body = stopped.json()
    assert stop_body["overview"]["global_stop"]["active"] is True
    assert stop_body["overview"]["global_stop"]["reason"] == "emergency drill"
    assert stop_body["stopped"]["agent_runs"] >= 1

    run = wait_for_json(
        client,
        f"/api/v1/runs/{run_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"},
        timeout=30,
    )
    assert run["status"] == "cancelled"

    blocked_run = client.post(
        "/api/v1/runs",
        json={"project_id": project["id"], "goal": "Another goal that should not run"},
    )
    assert blocked_run.status_code == 400
    assert "global emergency stop" in blocked_run.json()["detail"].lower()

    chat = client.post("/api/v1/chats", json={"project_id": project["id"]})
    chat_id = chat.json()["id"]
    blocked_message = client.post(
        f"/api/v1/chats/{chat_id}/messages", json={"content": "hello"}
    )
    assert blocked_message.status_code in {502, 503}
    assert "global emergency stop" in blocked_message.json()["detail"].lower()

    blocked_terminal = client.post(
        "/api/v1/terminal/execute",
        json={"project_id": project["id"], "command": "echo hi"},
    )
    assert blocked_terminal.status_code == 400
    assert "global emergency stop" in blocked_terminal.json()["detail"].lower()

    workflow = client.post(
        "/api/v1/workflows",
        json={"name": "Blocked", "steps": [{"key": "g", "type": "approval_gate"}]},
    )
    blocked_workflow = client.post(f"/api/v1/workflows/{workflow.json()['id']}/run", json={})
    assert blocked_workflow.status_code == 409
    assert "global emergency stop" in blocked_workflow.json()["detail"].lower()

    resumed = client.post("/api/v1/security/resume-all")
    assert resumed.status_code == 200
    assert resumed.json()["global_stop"]["active"] is False

    async def fast_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=openai_chat_response("back online"))

    set_transport_override(httpx.MockTransport(fast_handler))
    recovered = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "hello again"})
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["assistant_message"]["content"] == "back online"


def test_stop_all_without_reason_records_default_reason(client: TestClient) -> None:
    stopped = client.post("/api/v1/security/stop-all", json={})
    assert stopped.status_code == 200
    overview = stopped.json()["overview"]
    assert overview["global_stop"]["active"] is True
    assert overview["global_stop"]["reason"]

    overview_again = client.get("/api/v1/security/overview")
    assert overview_again.json()["global_stop"]["active"] is True

    cleared = client.post("/api/v1/security/resume-all")
    assert cleared.json()["global_stop"]["cleared_at"] is not None
