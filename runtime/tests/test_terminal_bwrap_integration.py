"""Real bubblewrap sandbox integration tests (Linux hosts with working user namespaces).

Skipped on Termux/Android and any host where bubblewrap cannot create user
namespaces. CI sets NEXUS_REQUIRE_BWRAP_TESTS=1 so a silent skip fails the job
instead of pretending the sandbox was exercised.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.terminal.interactive import build_interactive_approval_payload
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
    host_pid = os.getpid()
    command = (
        "echo pid=$$; "
        f"test -d /proc/{host_pid} && echo HOST_PID_VISIBLE || echo HOST_PID_HIDDEN; "
        f"{network_probe}"
    )
    run = _execute(client, project, command)
    assert run["status"] == "completed", run
    lines = run["stdout"].splitlines()
    sandbox_pid = int(next(line for line in lines if line.startswith("pid=")).split("=")[1])
    assert 1 <= sandbox_pid <= 3, run["stdout"]
    assert "HOST_PID_HIDDEN" in run["stdout"], run["stdout"]
    assert "HOST_PID_VISIBLE" not in run["stdout"]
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


def _open_interactive_session(client: TestClient, project_id: str) -> str:
    payload = build_interactive_approval_payload(project_id)
    approval_id = approve(client, "terminal_interactive", project_id, payload)
    created = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project_id, "approval_id": approval_id},
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _normalized(text: str) -> str:
    return text.replace("\r", "")


def _poll_session(
    client: TestClient,
    session_id: str,
    predicate: Any,
    timeout: float = 15.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/terminal/sessions/{session_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if predicate(last):
            return last
        time.sleep(0.05)
    raise AssertionError(f"session {session_id} did not reach expected state: {last}")


@requires_bwrap
def test_real_bwrap_interactive_pty_lifecycle_isolation_and_cleanup(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("NEXUS_HOST_SECRET_FOR_PTY", "must-not-leak")
    project = create_project(client)
    session_id = _open_interactive_session(client, project["id"])
    try:
        command = (
            "printf 'P%s\\n' 'TY_READY'; "
            "test -t 0 && printf 'PTY%s\\n' '_TTY_YES' || printf 'PTY%s\\n' '_TTY_NO'; "
            "printf 'HOME%s=%s\\n' '' \"$HOME\"; "
            "printf 'TERM%s=%s\\n' '' \"$TERM\"; "
            "printf 'SECRET%s=%s\\n' '' \"${NEXUS_HOST_SECRET_FOR_PTY:-unset}\"; "
            "test -e /etc/passwd && printf 'HOST%s=%s\\n' '_ETC' 'visible' || "
            "printf 'HOST%s=%s\\n' '_ETC' 'hidden'; "
            "test -e /root && printf 'HOST%s=%s\\n' '_ROOT' 'visible' || "
            "printf 'HOST%s=%s\\n' '_ROOT' 'hidden'; "
            "printf 'PID%s=%s\\n' '' \"$$\"; "
            "echo pty-write-ok > pty-output.txt; "
            "printf 'P%s\\n' 'TY_DONE'\n"
        )
        sent = client.post(
            f"/api/v1/terminal/sessions/{session_id}/input",
            json={"data": command},
        )
        assert sent.status_code == 200, sent.text
        detail = _poll_session(
            client,
            session_id,
            lambda session: "PTY_DONE" in _normalized(session.get("output", "")),
        )
        output = _normalized(detail.get("output", ""))
        assert "PTY_READY" in output
        assert "PTY_TTY_YES" in output
        assert "SECRET=unset" in output
        assert "must-not-leak" not in output
        assert "TERM=dumb" in output
        assert "HOST_ETC=hidden" in output
        assert "HOST_ROOT=hidden" in output
        home_line = next(line for line in output.splitlines() if line.startswith("HOME="))
        assert home_line.removeprefix("HOME=").startswith(str(tmp_path / "workspaces"))
        pid_line = next(line for line in output.splitlines() if line.startswith("PID="))
        pid = int(pid_line.removeprefix("PID="))
        assert 1 <= pid <= 3, output
        assert detail["closed"] is False
        written = list((tmp_path / "workspaces").rglob("pty-output.txt"))
        assert len(written) == 1
        assert written[0].read_text() == "pty-write-ok\n"
    finally:
        closed = client.delete(f"/api/v1/terminal/sessions/{session_id}")
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed"] is True
    assert closed.json()["exit_reason"] == "closed"


@requires_bwrap
def test_real_bwrap_interactive_pty_natural_exit_and_sse_close(
    client: TestClient,
) -> None:
    project = create_project(client)
    session_id = _open_interactive_session(client, project["id"])
    try:
        sent = client.post(
            f"/api/v1/terminal/sessions/{session_id}/input",
            json={"data": "printf 'P%s\\n' 'TY_EXIT_OK'; exit\n"},
        )
        assert sent.status_code == 200, sent.text
        final = _poll_session(client, session_id, lambda session: bool(session.get("closed")))
        assert final["closed"] is True
        assert final["exit_reason"] == "exited"
        assert "PTY_EXIT_OK" in _normalized(final.get("output", ""))

        events: list[dict[str, Any]] = []
        with client.stream(
            "GET", f"/api/v1/terminal/sessions/{session_id}/stream"
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            for line in response.iter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                events.append(event)
                if event.get("type") == "closed":
                    break
        output_text = "".join(
            event.get("text", "") for event in events if event.get("type") == "output"
        )
        assert "PTY_EXIT_OK" in _normalized(output_text)
        closed_events = [event for event in events if event.get("type") == "closed"]
        assert len(closed_events) == 1
        assert closed_events[0]["reason"] == "exited"
    finally:
        cleanup = client.delete(f"/api/v1/terminal/sessions/{session_id}")
        assert cleanup.status_code == 200, cleanup.text


@requires_bwrap
def test_real_bwrap_output_capture_is_bounded(client: TestClient) -> None:
    from app.terminal.service import MAX_OUTPUT_CHARS

    project = create_project(client)
    run = _execute(
        client,
        project,
        "python3 -c \\\"import sys; sys.stdout.write('x' * 5000000)\\\"",
    )
    assert run["status"] == "completed", run
    assert len(run["stdout"]) == MAX_OUTPUT_CHARS


@requires_bwrap
def test_cancelled_sandbox_execution_kills_process_and_clears_active_registry(
    client: TestClient, tmp_path: Path
) -> None:
    import asyncio

    from app.terminal import service as terminal_service
    from app.workspace.service import project_workspace_root

    project = create_project(client)
    run_id = "cancelled-sandbox-test"

    async def exercise() -> None:
        task = asyncio.create_task(
            terminal_service._execute_sandboxed(
                str(project_workspace_root(project["id"])), "sleep 30", 60, run_id
            )
        )
        deadline = time.monotonic() + 5
        while run_id not in terminal_service._active_processes and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert run_id in terminal_service._active_processes
        process = terminal_service._active_processes[run_id]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert process.returncode is not None
        assert run_id not in terminal_service._active_processes

    asyncio.run(exercise())
