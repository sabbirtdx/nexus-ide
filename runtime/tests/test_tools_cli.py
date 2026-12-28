from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from fastapi.testclient import TestClient

from app.cli import cmd_doctor, cmd_init, cmd_start, cmd_status, cmd_stop
from app.database.connection import get_connection


def test_tools_overview_lists_implemented_and_missing_tools(client: TestClient) -> None:
    response = client.get("/api/v1/tools")
    assert response.status_code == 200
    body = response.json()
    by_id = {tool["id"]: tool for tool in body["tools"]}
    assert by_id["workspace.list"]["implemented"] is True
    assert by_id["workspace.propose"]["requires_approval"] is True
    assert by_id["terminal.execute"]["requires_approval"] is True
    assert by_id["git.write"]["implemented"] is False
    assert by_id["web.fetch"]["implemented"] is False
    assert "terminal.execute" in body["approval_gated"]
    assert "workspace.propose" in body["approval_gated"]
    assert "agents cannot call them automatically" in body["mcp_note"]
    assert "workspace.propose" in body["defaults"]["backend"]
    assert "workspace.propose" not in body["defaults"]["planner"]
    assert "frontend" in body["default_roles"]["workspace.propose"]
    assert "backend" in body["default_roles"]["workspace.propose"]
    assert "planner" not in body["default_roles"]["workspace.propose"]


def test_tool_permission_overrides_allow_and_deny(client: TestClient) -> None:
    granted = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.propose",
            "permission": "allow",
        },
    )
    assert granted.status_code == 201, granted.text
    permission_id = granted.json()["id"]

    check = client.post(
        "/api/v1/tools/check",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.propose",
            "permission": "allow",
        },
    )
    assert check.status_code == 200
    assert check.json()["allowed"] is True

    denied = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.propose",
            "permission": "deny",
        },
    )
    assert denied.status_code == 201
    assert denied.json()["id"] == permission_id

    check_again = client.post(
        "/api/v1/tools/check",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.propose",
            "permission": "allow",
        },
    )
    assert check_again.json()["allowed"] is False

    revoked = client.delete(f"/api/v1/tools/permissions/{permission_id}")
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True

    check_default = client.post(
        "/api/v1/tools/check",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.propose",
            "permission": "allow",
        },
    )
    assert check_default.json()["allowed"] is False

    missing_permission = client.delete(
        "/api/v1/tools/permissions/00000000-0000-4000-8000-000000000000"
    )
    assert missing_permission.status_code == 200
    assert missing_permission.json()["revoked"] is False


def test_tool_permission_validation_rejects_unimplemented_and_unknown(
    client: TestClient,
) -> None:
    unimplemented = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "git.write",
            "permission": "allow",
        },
    )
    assert unimplemented.status_code == 400
    assert "not implemented" in unimplemented.json()["detail"].lower()

    unknown_role = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "wizard",
            "tool_name": "workspace.list",
            "permission": "allow",
        },
    )
    assert unknown_role.status_code == 400

    bad_permission = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "planner",
            "tool_name": "workspace.list",
            "permission": "maybe",
        },
    )
    assert bad_permission.status_code == 422

    bad_subject = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "everyone",
            "subject_id": "planner",
            "tool_name": "workspace.list",
            "permission": "allow",
        },
    )
    assert bad_subject.status_code == 422

    permissions = client.get("/api/v1/tools/permissions")
    assert permissions.status_code == 200
    assert permissions.json()["permissions"] == []


def test_cli_init_status_and_doctor(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))

    init_code = cmd_init(argparse.Namespace())
    assert init_code == 0
    database_path = tmp_path / "data" / "nexus.sqlite3"
    assert database_path.exists()
    if os.name != "nt":
        assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700
        assert stat.S_IMODE(database_path.stat().st_mode) == 0o600
        # Existing permissive modes are corrected on the next DB access.
        os.chmod(tmp_path / "data", 0o755)
        os.chmod(database_path, 0o644)
        with get_connection():
            pass
        assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700
        assert stat.S_IMODE(database_path.stat().st_mode) == 0o600
    init_out = capsys.readouterr().out
    assert "Initialized NEXUS IDE data directory" in init_out

    status_code = cmd_status(argparse.Namespace(host="127.0.0.1", port=1))
    assert status_code == 1
    status_out = capsys.readouterr().out
    status_payload = json.loads(status_out)
    assert status_payload["running"] is False
    assert status_payload["data_dir"] == str(tmp_path / "data")

    doctor_code = cmd_doctor(argparse.Namespace(json=False))
    doctor_out = capsys.readouterr().out
    assert doctor_code == 0
    assert "NEXUS IDE diagnostics" in doctor_out
    assert "[PASS] data_dir_writable" in doctor_out
    assert "[PASS] database_integrity" in doctor_out
    assert "[PASS] local_data_permissions" in doctor_out
    assert "API keys" in doctor_out


def test_cli_start_refuses_non_loopback_binding(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))

    code = cmd_start(argparse.Namespace(host="0.0.0.0", port=8765, force=False))
    assert code == 2
    captured = capsys.readouterr()
    assert "loopback" in captured.err.lower()


def test_cli_start_force_never_overwrites_a_live_pid_record(monkeypatch, capsys) -> None:
    from app import cli

    monkeypatch.setattr(cli, "_read_pid_record", lambda: {"pid": 4321, "process_start": "started"})
    monkeypatch.setattr(cli, "_pid_record_state", lambda record: "verified")
    monkeypatch.setattr(
        "app.database.connection.initialize_database",
        lambda: (_ for _ in ()).throw(AssertionError("database must not initialize")),
    )

    code = cmd_start(argparse.Namespace(host="127.0.0.1", port=8765, force=True))

    assert code == 1
    assert "cannot safely override a live process" in capsys.readouterr().out


def test_cli_start_rejects_invalid_port_before_initializing_database(monkeypatch, capsys) -> None:
    from app import cli

    monkeypatch.setattr(
        "app.database.connection.initialize_database",
        lambda: (_ for _ in ()).throw(AssertionError("database must not initialize")),
    )

    code = cmd_start(argparse.Namespace(host="127.0.0.1", port=65536, force=False))

    assert code == 2
    assert "between 1 and 65535" in capsys.readouterr().err


def test_cli_start_reports_port_conflict_before_creating_pid(monkeypatch, tmp_path: Path, capsys) -> None:
    from app import cli

    pid_path = tmp_path / "nexus.pid"
    monkeypatch.setattr(cli, "_read_pid", lambda: None)
    monkeypatch.setattr(cli, "_port_available", lambda host, port: False)
    monkeypatch.setattr(cli, "_pid_file", lambda: pid_path)
    monkeypatch.setattr(cli, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "app.database.connection.initialize_database",
        lambda: (_ for _ in ()).throw(AssertionError("database must not initialize")),
    )

    code = cmd_start(argparse.Namespace(host="127.0.0.1", port=8765, force=False))

    assert code == 1
    assert not pid_path.exists()
    assert "already in use" in capsys.readouterr().err



def test_pid_record_state_detects_pid_reuse(monkeypatch) -> None:
    from app import cli

    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_process_start_token", lambda pid: "new-process")

    assert cli._pid_record_state({"pid": 4321, "process_start": "old-process"}) == "stale"


def test_pid_record_state_fails_closed_when_identity_is_unavailable(monkeypatch) -> None:
    from app import cli

    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_process_start_token", lambda pid: None)

    assert cli._pid_record_state({"pid": 4321, "process_start": "unknown"}) == "unverified"
    assert cli._pid_record_state({"pid": 4321, "process_start": None}) == "unverified"


def test_cli_stop_does_not_signal_unverified_live_pid(monkeypatch, tmp_path: Path, capsys) -> None:
    from app import cli

    pid_path = tmp_path / "nexus.pid"
    pid_path.write_text(json.dumps({"pid": 4321, "process_start": "unknown"}), encoding="utf-8")
    monkeypatch.setattr(cli, "_pid_file", lambda: pid_path)
    monkeypatch.setattr(cli, "_read_pid_record", lambda: {"pid": 4321, "process_start": "unknown"})
    monkeypatch.setattr(cli, "_pid_record_state", lambda record: "unverified")
    monkeypatch.setattr(cli.os, "kill", lambda *args: (_ for _ in ()).throw(AssertionError("must not signal")))

    code = cmd_stop(argparse.Namespace())

    assert code == 1
    assert pid_path.exists()
    assert "No signal was sent" in capsys.readouterr().err


def test_cli_stop_removes_reused_pid_record_without_signaling(monkeypatch, tmp_path: Path, capsys) -> None:
    from app import cli

    pid_path = tmp_path / "nexus.pid"
    pid_path.write_text("stale", encoding="utf-8")
    monkeypatch.setattr(cli, "_pid_file", lambda: pid_path)
    monkeypatch.setattr(cli, "_read_pid_record", lambda: {"pid": 4321, "process_start": "old-process"})
    monkeypatch.setattr(cli, "_pid_record_state", lambda record: "stale")
    monkeypatch.setattr(cli.os, "kill", lambda *args: (_ for _ in ()).throw(AssertionError("must not signal")))

    code = cmd_stop(argparse.Namespace())

    assert code == 0
    assert not pid_path.exists()
    assert "No process was signaled" in capsys.readouterr().out


def test_legacy_pid_file_is_loaded_as_unverified(monkeypatch, tmp_path: Path) -> None:
    from app import cli

    pid_path = tmp_path / "nexus.pid"
    pid_path.write_text("4321", encoding="utf-8")
    monkeypatch.setattr(cli, "_pid_file", lambda: pid_path)
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)

    record = cli._read_pid_record()

    assert record == {"pid": 4321, "process_start": None, "legacy": True}
    assert cli._pid_record_state(record) == "unverified"
