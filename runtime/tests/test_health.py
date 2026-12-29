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


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "nexus-ide-runtime"
    assert body["version"] == "0.1.0"
    assert "timestamp" in body


def test_runtime_status_is_local_and_does_not_expose_secrets(client: TestClient) -> None:
    response = client.get("/api/v1/runtime/status")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["mode"] == "local"
    assert body["host"] == "127.0.0.1"
    assert isinstance(body["uptime_seconds"], (int, float))
    assert body["recovered"] == {"runs": 0, "workflow_runs": 0, "backups": 0}
    assert "api_key" not in body
    assert "token" not in body


def test_capabilities_distinguish_implemented_from_missing(client: TestClient) -> None:
    response = client.get("/api/v1/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert "health_check" in body["implemented"]
    assert "projects" in body["implemented"]
    assert "agents" in body["implemented"]
    assert "orchestrator" in body["implemented"]
    assert "agent_execution" not in body["not_implemented"]
    assert "terminal" in body["blocked"] or "terminal" in body["implemented"]
    assert "mcp_http_transport" not in body["not_implemented"]


def test_capability_states_are_truthful_and_exhaustive(client: TestClient) -> None:
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    body = response.json()

    allowed_states = {
        "IMPLEMENTED AND VERIFIED",
        "IMPLEMENTED BUT UNVERIFIED",
        "IMPLEMENTED",
        "PARTIALLY IMPLEMENTED",
        "BLOCKED ON THIS HOST",
        "NOT IMPLEMENTED",
    }
    capabilities = body["capabilities"]
    assert capabilities
    by_id = {item["id"]: item for item in capabilities}
    for item in capabilities:
        assert item["state"] in allowed_states, item
        assert item["name"]
        assert item["detail"], item
        assert item["group"]

    # Unverified integrations must never claim verification.
    assert by_id["providers"]["state"] == "IMPLEMENTED BUT UNVERIFIED"
    assert by_id["github_connection"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert by_id["remote_access"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert by_id["portable_linux_bundle"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert by_id["mcp_stdio"]["state"] == "IMPLEMENTED BUT UNVERIFIED"
    assert by_id["mcp_http"]["state"] == "IMPLEMENTED BUT UNVERIFIED"

    # Terminal honesty depends on the host sandbox probe.
    terminal = by_id["terminal"]
    if terminal["state"] == "BLOCKED ON THIS HOST":
        detail = terminal["detail"].lower()
        assert "bubblewrap" in detail or "bwrap" in detail or "sandbox" in detail
        assert "terminal" in body["blocked"]
    else:
        assert terminal["state"] == "IMPLEMENTED AND VERIFIED"

    # Interactive shell capability follows the host sandbox probe.
    interactive_cap = by_id["terminal_interactive_shell"]
    if interactive_cap["state"] == "BLOCKED ON THIS HOST":
        assert "terminal_interactive_shell" in body["blocked"]
    else:
        assert interactive_cap["state"] == "IMPLEMENTED AND VERIFIED"
    assert "terminal_interactive_shell" not in body["not_implemented"]

    marketplace_cap = by_id["plugin_marketplace"]
    assert marketplace_cap["state"] == "IMPLEMENTED BUT UNVERIFIED"
    assert "plugin_marketplace" not in body["not_implemented"]

    accounts_cap = by_id["multi_user_accounts"]
    assert accounts_cap["state"] == "IMPLEMENTED AND VERIFIED"
    assert "multi_user_accounts" not in body["not_implemented"]
    assert "multi_user_accounts_and_rbac" not in body["not_implemented"]

    # Documented non-features must stay listed as not implemented.
    for missing in (
        "tls_tunnels_and_relay",
        "full_disk_encryption",
        "git_remote_push_and_automatic_commits",
        "autonomous_agent_write_execution_and_terminal_tools",
        "browser_preview_sandbox",
        "desktop_packaging_installer",
        "computer_use",
        "untrusted_extension_runtime",
    ):
        assert missing in body["not_implemented"], missing

    # The implemented list must not claim anything is verified that is missing.
    assert not (set(body["implemented"]) & set(body["not_implemented"]))
    assert set(body["implemented"]) | set(body["blocked"]) == set(by_id)


def test_unknown_route_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404


def test_shutdown_continues_after_a_cleanup_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    from app import main as main_module

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "shutdown-data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "shutdown-workspaces"))
    calls: list[str] = []

    def fail_chat_cleanup() -> None:
        calls.append("chat")
        raise RuntimeError("simulated chat cleanup failure")

    def terminate_terminals() -> None:
        calls.append("terminals")

    async def close_sessions() -> None:
        calls.append("sessions")

    async def cancel_runs() -> None:
        calls.append("runs")

    async def cancel_workflows() -> None:
        calls.append("workflows")

    monkeypatch.setattr(main_module, "cancel_all_chat_streams", fail_chat_cleanup)
    monkeypatch.setattr(main_module, "terminate_active_terminals", terminate_terminals)
    monkeypatch.setattr(main_module, "close_all_sessions", close_sessions)
    monkeypatch.setattr(main_module, "cancel_all_runs", cancel_runs)
    monkeypatch.setattr(main_module, "cancel_all_workflow_runs", cancel_workflows)

    with TestClient(main_module.app, headers={"host": "127.0.0.1"}):
        pass

    assert calls == ["chat", "terminals", "sessions", "runs", "workflows"]
    assert "Runtime chat stream cleanup failed during shutdown." in caplog.text


def test_shutdown_cleanup_timeout_does_not_block_later_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    import asyncio
    from app import main as main_module

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "shutdown-timeout-data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "shutdown-timeout-workspaces"))
    monkeypatch.setattr(main_module, "SHUTDOWN_TIMEOUT_SECONDS", 0.8)
    monkeypatch.setattr(main_module, "SHUTDOWN_STEP_TIMEOUT_SECONDS", 0.05)
    calls: list[str] = []

    async def hang_chat_cleanup() -> None:
        calls.append("chat")
        await asyncio.Event().wait()

    def terminate_terminals() -> None:
        calls.append("terminals")

    async def close_sessions() -> None:
        calls.append("sessions")

    async def cancel_runs() -> None:
        calls.append("runs")

    async def cancel_workflows() -> None:
        calls.append("workflows")

    monkeypatch.setattr(main_module, "cancel_all_chat_streams", hang_chat_cleanup)
    monkeypatch.setattr(main_module, "terminate_active_terminals", terminate_terminals)
    monkeypatch.setattr(main_module, "close_all_sessions", close_sessions)
    monkeypatch.setattr(main_module, "cancel_all_runs", cancel_runs)
    monkeypatch.setattr(main_module, "cancel_all_workflow_runs", cancel_workflows)

    with TestClient(main_module.app, headers={"host": "127.0.0.1"}):
        pass

    assert calls == ["chat", "terminals", "sessions", "runs", "workflows"]
    assert "chat stream cleanup exceeded the shutdown deadline" in caplog.text


def test_startup_recovery_failure_isolated_from_other_recoveries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    from app import main as main_module

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "recovery-data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "recovery-workspaces"))
    calls: list[str] = []

    def fail_runs() -> int:
        calls.append("runs")
        raise RuntimeError("simulated stale-run recovery failure")

    def recover_workflows() -> int:
        calls.append("workflow_runs")
        return 2

    def recover_backups() -> int:
        calls.append("backups")
        return 3

    monkeypatch.setattr(main_module, "recover_stale_runs", fail_runs)
    monkeypatch.setattr(main_module, "recover_stale_workflow_runs", recover_workflows)
    monkeypatch.setattr(main_module, "recover_stale_backups", recover_backups)

    with TestClient(main_module.app, headers={"host": "127.0.0.1"}) as test_client:
        response = test_client.get("/api/v1/runtime/status")
        assert response.status_code == 200
        assert main_module.app.state.recovered == {"runs": 0, "workflow_runs": 2, "backups": 3}
        assert main_module.app.state.recovery_errors == {"runs": "RuntimeError"}

    assert calls == ["runs", "workflow_runs", "backups"]
    assert "Startup recovery failed for runs; continuing startup." in caplog.text
