from pathlib import Path
import time
import pytest
from fastapi.testclient import TestClient
from app.main import app

@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client

def create_project(client):
    response = client.post("/api/v1/projects", json={"name": "Terminal sandbox test"})
    assert response.status_code == 201
    return response.json()

def test_command_parser_uses_argument_vectors_without_shell():
    from app.tasks.terminal_execution import parse_command
    assert parse_command("./.venv/bin/python -m pytest") == ["./.venv/bin/python", "-m", "pytest"]
    assert parse_command('python -m pytest "tests/test_one.py" -q') == [
        "python", "-m", "pytest", "tests/test_one.py", "-q"
    ]

@pytest.mark.parametrize("command", [
    "", "bash -c 'echo unsafe'", "sh -c whoami", "/tmp/python -m pytest", "../python -m pytest", "C:\\python.exe -m pytest", "powershell -Command whoami",
    "cmd /c dir", "rm -rf .", "curl https://example.com", "python -c 'unterminated",
])
def test_command_parser_rejects_shells_and_unapproved_executables(command):
    from app.tasks.terminal_execution import parse_command, InvalidTerminalCommandError
    with pytest.raises(InvalidTerminalCommandError):
        parse_command(command)

def test_command_requires_explicit_approval_before_execution(client, monkeypatch):
    from app.tasks import terminal_execution
    project = create_project(client)
    monkeypatch.setattr(terminal_execution, "sandbox_capability", lambda: {
        "available": False, "sandbox": "bubblewrap", "reason": "Sandbox unavailable for test."
    })
    created = client.post(
        f"/api/v1/projects/{project['id']}/terminal/commands",
        json={"command": "python -m pytest"},
    )
    assert created.status_code == 201
    record = created.json()
    assert record["status"] == "pending"
    assert record["command_argv"] == ["python", "-m", "pytest"]

    denied = client.post(f"/api/v1/terminal/commands/{record['id']}/execute")
    assert denied.status_code == 409
    assert denied.json()["detail"] == "Approve this exact command before execution."

    approved = client.post(f"/api/v1/terminal/commands/{record['id']}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    started = client.post(f"/api/v1/terminal/commands/{record['id']}/execute")
    assert started.status_code == 202
    for _ in range(100):
        latest = client.get(f"/api/v1/terminal/commands/{record['id']}").json()
        if latest["status"] not in {"running", "approved"}:
            break
        time.sleep(0.01)
    assert latest["status"] == "blocked"
    assert "Sandbox unavailable" in latest["error"]

def test_sandbox_command_has_no_network_and_only_writable_project_mount(monkeypatch, tmp_path):
    import app.tasks.terminal_execution as terminal
    monkeypatch.setattr(terminal.sys, "platform", "linux")
    monkeypatch.setattr(terminal.shutil, "which", lambda name: "/usr/bin/bwrap")
    monkeypatch.setattr(terminal.Path, "is_dir", lambda self: True)
    monkeypatch.setattr(terminal.Path, "exists", lambda self: str(self) in {"/bin", "/lib", "/usr", "/etc"})
    project_root = tmp_path / "project"
    project_root.mkdir()
    command = terminal.build_sandbox_argv(project_root, ["python", "-m", "pytest"])
    assert "--unshare-net" in command
    assert "--unshare-pid" in command
    assert "--cap-drop" in command and "ALL" in command
    assert ["--bind", str(project_root), "/workspace"] == [
        command[index:index + 3] for index, item in enumerate(command)
        if item == "--bind"
    ][0]
    assert "--clearenv" in command
    assert "--cpu=240:240" in command
    assert "--fsize=67108864:67108864" in command
    assert "--nofile=128:128" in command
    assert str(Path.home()) not in command

def test_terminal_capability_reports_sandbox_status(client):
    response = client.get("/api/v1/terminal/capabilities")
    assert response.status_code == 200
    assert response.json()["sandbox"] == "bubblewrap"
    assert isinstance(response.json()["available"], bool)

def test_running_terminal_execution_is_marked_failed_on_restart(client):
    from app.tasks.terminal_execution import create_execution, approve_execution, _start_execution, recover_interrupted_executions
    project = create_project(client)
    record = create_execution(project["id"], "python -m pytest")
    approve_execution(record["id"])
    _start_execution(record["id"])
    assert recover_interrupted_executions() == 1
    latest = client.get(f"/api/v1/terminal/commands/{record['id']}").json()
    assert latest["status"] == "failed"
    assert "Runtime restarted" in latest["error"]


def test_workspace_with_external_hardlink_is_rejected(tmp_path):
    from app.tasks.terminal_execution import _assert_workspace_has_no_external_hardlinks, SandboxUnavailableError
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("host data", encoding="utf-8")
    (project / "linked.txt").hardlink_to(outside)
    with pytest.raises(SandboxUnavailableError, match="hard-linked"):
        _assert_workspace_has_no_external_hardlinks(project)

def test_workspace_without_hardlinks_passes_safety_scan(tmp_path):
    from app.tasks.terminal_execution import _assert_workspace_has_no_external_hardlinks
    project = tmp_path / "project"
    project.mkdir()
    (project / "source.py").write_text("print('safe')", encoding="utf-8")
    _assert_workspace_has_no_external_hardlinks(project)


def test_only_one_terminal_command_can_run_per_project(client):
    from app.tasks.terminal_execution import (
        create_execution, approve_execution, _start_execution,
        TerminalExecutionStateError, recover_interrupted_executions,
    )
    project = create_project(client)
    first = create_execution(project["id"], "python --version")
    second = create_execution(project["id"], "node --version")
    approve_execution(first["id"])
    approve_execution(second["id"])
    _start_execution(first["id"])
    with pytest.raises(TerminalExecutionStateError, match="already running"):
        _start_execution(second["id"])
    assert recover_interrupted_executions() == 1


def test_real_bubblewrap_command_is_project_scoped_and_network_isolated(client, tmp_path):
    import shlex
    from app.tasks.terminal_execution import sandbox_capability
    if not sandbox_capability()["available"]:
        pytest.skip("Bubblewrap and prlimit are not installed on this test host.")
    project = create_project(client)
    host_secret = tmp_path / "host-only-secret.txt"
    host_secret.write_text("must-not-be-visible", encoding="utf-8")
    host_home = str(Path.home())
    code = (
        "import socket; from pathlib import Path; "
        f"assert not Path({str(host_secret)!r}).exists(); "
        f"assert not Path({host_home!r}).exists(); "
        "sock=socket.socket(); sock.settimeout(0.5); "
        "assert sock.connect_ex(('1.1.1.1', 53)) != 0; sock.close(); "
        "Path('sandbox-output.txt').write_text('sandbox-ok', encoding='utf-8'); "
        "print('sandbox-ok')"
    )
    command = shlex.join(["python", "-c", code])
    created = client.post(
        f"/api/v1/projects/{project['id']}/terminal/commands",
        json={"command": command},
    )
    assert created.status_code == 201
    execution_id = created.json()["id"]
    assert client.post(f"/api/v1/terminal/commands/{execution_id}/approve").status_code == 200
    started = client.post(f"/api/v1/terminal/commands/{execution_id}/execute")
    assert started.status_code == 202
    latest = client.get(f"/api/v1/terminal/commands/{execution_id}").json()
    for _ in range(240):
        if latest["status"] not in {"running", "approved"}:
            break
        time.sleep(0.025)
        latest = client.get(f"/api/v1/terminal/commands/{execution_id}").json()
    assert latest["status"] == "succeeded", latest.get("error") or latest.get("output")
    assert "sandbox-ok" in (latest["output"] or "")
    workspace_file = tmp_path / "workspaces" / project["id"] / "sandbox-output.txt"
    assert workspace_file.read_text(encoding="utf-8") == "sandbox-ok"
    assert host_secret.read_text(encoding="utf-8") == "must-not-be-visible"


def test_terminal_verification_link_requires_applied_proposal_in_same_project(client):
    import uuid
    from datetime import datetime, timezone
    from app.database.connection import get_connection
    from app.tasks.terminal_execution import create_execution, TerminalExecutionStateError
    project = create_project(client)
    other_project = create_project(client)
    task_id = str(uuid.uuid4())
    proposal_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as connection:
        connection.execute(
            """INSERT INTO tasks(id,title,prompt,status,project_id,created_at,updated_at)
            VALUES (?, 'Verification task', 'Verify a code change', 'succeeded', ?, ?, ?)""",
            (task_id, project["id"], now, now),
        )
        connection.execute(
            """INSERT INTO code_proposals
            (id,task_id,run_id,project_id,path,original_sha256,original_content,
             proposed_content,status,applied_sha256,created_at,updated_at)
            VALUES (?, ?, NULL, ?, 'main.py', NULL, '', 'print(1)', 'pending', NULL, ?, ?)""",
            (proposal_id, task_id, project["id"], now, now),
        )
    with pytest.raises(TerminalExecutionStateError, match="applied"):
        create_execution(project["id"], "python --version", proposal_id)
    with get_connection() as connection:
        connection.execute("UPDATE code_proposals SET status='applied' WHERE id=?", (proposal_id,))
    with pytest.raises(TerminalExecutionStateError, match="different project"):
        create_execution(other_project["id"], "python --version", proposal_id)
    record = create_execution(project["id"], "python --version", proposal_id)
    assert record["proposal_id"] == proposal_id
    assert record["status"] == "pending"
