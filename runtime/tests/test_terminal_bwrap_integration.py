"""Real bubblewrap sandbox integration tests (Linux hosts with working user namespaces).

Skipped on Termux/Android and any host where bubblewrap cannot create user
namespaces. CI sets NEXUS_REQUIRE_BWRAP_TESTS=1 so a silent skip fails the job
instead of pretending the sandbox was exercised.
"""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.terminal.service import build_approval_payload, detect_sandbox

from .conftest import approve, create_project

REQUIRE_SANDBOX = os.environ.get("NEXUS_REQUIRE_BWRAP_TESTS") == "1"
_SANDBOX_INFO = detect_sandbox(force=True) if platform.system() == "Linux" else {"available": False, "reason": "not Linux"}
SANDBOX_READY = bool(shutil.which("bwrap")) and bool(_SANDBOX_INFO.get("available"))

requires_bwrap = pytest.mark.skipif(
    not SANDBOX_READY,
    reason=f"bubblewrap sandbox unavailable: {_SANDBOX_INFO.get('reason') or 'bwrap not on PATH'}",
)


def _execute(
    client: TestClient,
    project: dict[str, Any],
    command: str,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    payload = build_approval_payload(project["id"], command, timeout_seconds)
    approval_id = approve(client, "terminal_command", project["id"], payload)
    response = client.post(
        "/api/v1/terminal/execute",
        json={
            "project_id": project["id"],
            "command": command,
            "timeout_seconds": timeout_seconds,
            "approval_id": approval_id,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_bwrap_requirement_gate() -> None:
    if not REQUIRE_SANDBOX:
        pytest.skip("NEXUS_REQUIRE_BWRAP_TESTS is not set; real sandbox required only on Linux CI")
    info = detect_sandbox(force=True)
    assert SANDBOX_READY, f"CI requires a working bubblewrap sandbox: {info.get('reason')}"


@requires_bwrap
def test_real_bwrap_status_reports_available(client: TestClient) -> None:
    status = client.get("/api/v1/terminal/status")
    assert status.status_code == 200
    body = status.json()
    assert body["supported"] is True
    assert body["status"] == "available"
    assert body["sandbox"]["tool"] == "bwrap"
    assert body["sandbox"]["available"] is True
    assert body["capabilities"]["network_access"] is False


@requires_bwrap
def test_real_bwrap_writes_stay_project_scoped_and_host_paths_are_hidden(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client)
    command = (
        "printf 'sandbox-ok\\n' > sandbox-output.txt && cat sandbox-output.txt && "
        "test -e /etc/passwd && echo HOST_ETC_VISIBLE || echo HOST_ETC_HIDDEN; "
        "test -e /root && echo HOST_ROOT_VISIBLE || echo HOST_ROOT_HIDDEN; "
        "test -w /usr && echo USR_WRITABLE || echo USR_READ_ONLY"
    )
    run = _execute(client, project, command)
    assert run["status"] == "completed", run
    assert run["exit_code"] == 0
    assert run["sandbox"] == "bwrap"
    assert "sandbox-ok" in run["stdout"]
    assert "HOST_ETC_HIDDEN" in run["stdout"]
    assert "HOST_ROOT_HIDDEN" in run["stdout"]
    assert "USR_READ_ONLY" in run["stdout"]
    written = list((tmp_path / "workspaces").rglob("sandbox-output.txt"))
    assert len(written) == 1
    assert written[0].read_text() == "sandbox-ok\n"


@requires_bwrap
def test_real_bwrap_clears_host_environment_and_sets_project_home(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NEXUS_HOST_SECRET_FOR_SANDBOX_TEST", "must-not-leak")
    project = create_project(client)
    command = (
        'echo "secret=${NEXUS_HOST_SECRET_FOR_SANDBOX_TEST:-unset}"; '
        'echo "home=$HOME"; echo "term=$TERM"; echo "path=$PATH"'
    )
    run = _execute(client, project, command)
    assert run["status"] == "completed", run
    assert "secret=unset" in run["stdout"]
    assert "must-not-leak" not in run["stdout"]
    assert "term=dumb" in run["stdout"]
    home_line = next(line for line in run["stdout"].splitlines() if line.startswith("home="))
    assert home_line.removeprefix("home=").startswith(str(tmp_path / "workspaces"))


@requires_bwrap
def test_real_bwrap_denies_network_and_isolates_pid_namespace(
    client: TestClient,
) -> None:
    project = create_project(client)
    network_probe = (
        'python3 -c "import socket\n'
        "s = socket.socket()\n"
        "s.settimeout(2)\n"
        "try:\n"
        "    s.connect(('1.1.1.1', 80))\n"
        "    print('NETWORK_OPEN')\n"
        "except OSError as exc:\n"
        "    print('NETWORK_BLOCKED', exc.errno)\""
    )
    command = (
        "echo pid=$$; "
        "count=$(ls /proc | grep -E '^[0-9]+$' | wc -l); echo proc_count=$count; "
        f"{network_probe}"
    )
    run = _execute(client, project, command)
    assert run["status"] == "completed", run
    lines = run["stdout"].splitlines()
    sandbox_pid = int(next(line for line in lines if line.startswith("pid=")).split("=")[1])
    proc_count = int(next(line for line in lines if line.startswith("proc_count=")).split("=")[1])
    assert 1 <= sandbox_pid <= 3, run["stdout"]
    assert 1 <= proc_count <= 5, run["stdout"]
    assert "NETWORK_BLOCKED" in run["stdout"], run["stdout"] + run["stderr"]
    assert "NETWORK_OPEN" not in run["stdout"]


@requires_bwrap
def test_real_bwrap_timeout_kills_command(client: TestClient) -> None:
    project = create_project(client)
    run = _execute(client, project, "echo started; sleep 30; echo never-reached", timeout_seconds=1)
    assert run["status"] == "timeout", run
    assert run["timed_out"] is True
    assert "never-reached" not in run["stdout"]
    assert run["duration_ms"] < 15000
    assert "exceeded" in run["error"]
