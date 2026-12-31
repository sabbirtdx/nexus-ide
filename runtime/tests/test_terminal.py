from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.terminal.service import build_approval_payload, build_bwrap_command

from .conftest import approve, blocked_sandbox, create_project


@pytest.fixture
def blocked_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.terminal.service.detect_sandbox", blocked_sandbox)


def test_resource_control_probe_is_read_only_and_does_not_claim_enforcement(tmp_path: Path) -> None:
    from app.terminal.service import detect_resource_controls

    root = tmp_path / "cgroup"
    root.mkdir()
    (root / "cgroup.controllers").write_text("cpu memory pids\n", encoding="ascii")
    (root / "cgroup.subtree_control").write_text("cpu memory pids\n", encoding="ascii")
    proc = tmp_path / "proc-cgroup"
    proc.write_text("0::/\\n", encoding="ascii")

    result = detect_resource_controls(str(root), str(proc))

    assert result["cgroup_version"] == 2
    assert result["available_controllers"] == ["cpu", "memory", "pids"]
    assert result["missing_controllers"] == []
    assert result["controllers_not_enabled"] == []
    assert result["current_cgroup_writable"] is True
    assert result["cgroup_root_writable"] is True
    assert result["delegation_verified"] is False
    assert result["enforcement_ready"] is False
    assert result["status"] == "prerequisites_detected"
    assert set(root.iterdir()) == {root / "cgroup.controllers", root / "cgroup.subtree_control"}


def test_resource_control_probe_reports_missing_controllers(tmp_path: Path) -> None:
    from app.terminal.service import detect_resource_controls

    root = tmp_path / "cgroup"
    root.mkdir()
    (root / "cgroup.controllers").write_text("cpu\n", encoding="ascii")
    (root / "cgroup.subtree_control").write_text("cpu\n", encoding="ascii")
    proc = tmp_path / "proc-cgroup"
    proc.write_text("0::/\\n", encoding="ascii")

    result = detect_resource_controls(str(root), str(proc))

    assert result["missing_controllers"] == ["memory", "pids"]
    assert result["controllers_not_enabled"] == ["memory", "pids"]
    assert result["delegation_verified"] is False
    assert result["enforcement_ready"] is False
    assert result["status"] == "unavailable"


def test_terminal_status_reports_blocked_without_host_fallback(
    client: TestClient, blocked_terminal: None
) -> None:
    status = client.get("/api/v1/terminal/status")
    assert status.status_code == 200
    body = status.json()
    assert body["supported"] is False
    assert body["status"] == "blocked"
    assert body["approval_required"] is True
    assert body["fallback_to_host"] is False
    assert body["capabilities"]["interactive_shell"] is False
    assert body["capabilities"]["streaming_output"] is False
    assert "bubblewrap" in body["blocked_reason"]

    resource_safety = body["resource_safety"]
    assert resource_safety["hard_cpu_limit"] is False
    assert resource_safety["hard_memory_limit"] is False
    assert resource_safety["hard_pid_limit"] is False
    assert resource_safety["status"] == "bounded_execution_only"
    assert resource_safety["command_timeout_seconds"] == 300
    assert resource_safety["command_output_limit_chars"] == 200_000
    assert resource_safety["host_shell_fallback"] is False

    resource_controls = body["resource_controls"]
    assert resource_controls["required_controllers"] == ["cpu", "memory", "pids"]
    assert resource_controls["delegation_verified"] is False
    assert resource_controls["enforcement_ready"] is False
    assert resource_controls["status"] in {"unavailable", "prerequisites_detected"}

    probed = client.post("/api/v1/terminal/status/probe")
    assert probed.status_code == 200
    assert probed.json()["status"] == "blocked"


def test_terminal_execution_requires_approval_then_is_refused_on_host(
    client: TestClient, blocked_terminal: None
) -> None:
    project = create_project(client)

    no_approval = client.post(
        "/api/v1/terminal/execute",
        json={"project_id": project["id"], "command": "echo hi"},
    )
    assert no_approval.status_code == 403
    assert "approval" in no_approval.json()["detail"].lower()

    payload = build_approval_payload(project["id"], "echo hi", 30)
    approval_id = approve(client, "terminal_command", project["id"], payload)

    blocked = client.post(
        "/api/v1/terminal/execute",
        json={
            "project_id": project["id"],
            "command": "echo hi",
            "timeout_seconds": 30,
            "approval_id": approval_id,
        },
    )
    assert blocked.status_code == 409
    assert "bubblewrap" in blocked.json()["detail"].lower()

    approval = client.get(f"/api/v1/approvals/{approval_id}")
    assert approval.status_code == 200
    assert approval.json()["status"] == "approved"

    runs = client.get("/api/v1/terminal/runs")
    assert runs.status_code == 200
    assert runs.json() == []


def test_terminal_command_validation(client: TestClient, blocked_terminal: None) -> None:
    project = create_project(client)

    whitespace = client.post(
        "/api/v1/terminal/execute",
        json={"project_id": project["id"], "command": "   "},
    )
    assert whitespace.status_code == 400

    bad_timeout = client.post(
        "/api/v1/terminal/execute",
        json={"project_id": project["id"], "command": "echo hi", "timeout_seconds": 0},
    )
    assert bad_timeout.status_code == 422

    unknown_project = client.post(
        "/api/v1/terminal/execute",
        json={
            "project_id": "00000000-0000-4000-8000-000000000000",
            "command": "echo hi",
        },
    )
    assert unknown_project.status_code == 404

    missing_run = client.get("/api/v1/terminal/runs/00000000-0000-4000-8000-000000000000")
    assert missing_run.status_code == 404


def test_bwrap_command_is_project_scoped_and_clearens(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    args = build_bwrap_command(str(project_root), "echo hi")
    # On a Linux host with bubblewrap installed the resolved absolute path is used.
    assert Path(args[0]).name == "bwrap"
    assert "--unshare-all" in args
    assert "--clearenv" in args
    assert str(project_root) in args
    assert "--" in args
    assert args[-2:] == ["-c", "echo hi"] or args[-1] == "echo hi"


def test_approval_payload_is_deterministic() -> None:
    first = build_approval_payload("proj-1", "ls -la", 45)
    second = build_approval_payload("proj-1", "ls -la", 45)
    assert first == second
    assert first == {"project_id": "proj-1", "command": "ls -la", "timeout_seconds": 45}
