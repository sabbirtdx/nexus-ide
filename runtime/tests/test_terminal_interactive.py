from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.terminal import interactive
from app.terminal.interactive import build_interactive_approval_payload

from .conftest import approve, blocked_sandbox, create_project


class FakeShell:
    """Deterministic shell stand-in driving the session state machine in tests."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.closed = False
        self.pid = 4242
        self.queue.put_nowait(b"NEXUS fake shell ready\r\n")

    def write(self, data: bytes) -> None:
        if self.closed:
            raise interactive.SessionError("Session is closed.")
        self.queue.put_nowait(b"echo> " + data)

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.queue.put_nowait(None)


@pytest.fixture
def fake_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    def available(**_kwargs: object) -> dict[str, object]:
        return {**blocked_sandbox(), "available": True, "reason": ""}

    async def spawn(_project_root: str) -> FakeShell:
        return FakeShell()

    monkeypatch.setattr("app.terminal.service.detect_sandbox", available)
    monkeypatch.setattr("app.terminal.interactive._spawn_shell", spawn)
    interactive._sessions.clear()
    yield
    interactive._sessions.clear()


def _open_session(client: TestClient, project_id: str) -> str:
    payload = build_interactive_approval_payload(project_id)
    approval_id = approve(client, "terminal_interactive", project_id, payload)
    created = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project_id, "approval_id": approval_id},
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _read_sse_events(body_lines: list[str]) -> list[dict]:
    import json

    events: list[dict] = []
    for line in body_lines:
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


def _wait_for_output(
    client: TestClient, session_id: str, cursor: int, needle: str, timeout: float = 3.0
) -> dict:
    """Poll the session until the pump has appended the expected output."""
    import time

    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        response = client.get(
            f"/api/v1/terminal/sessions/{session_id}", params={"cursor": cursor}
        )
        assert response.status_code == 200, response.text
        last = response.json()
        if needle in last.get("output", ""):
            return last
        time.sleep(0.05)
    raise AssertionError(f"output {needle!r} never appeared: {last.get('output', '')!r}")


def test_session_requires_sandbox_and_approval(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)

    # No approval id at all.
    no_approval = client.post(
        "/api/v1/terminal/sessions", json={"project_id": project["id"]}
    )
    assert no_approval.status_code == 403
    assert "approval" in no_approval.json()["detail"].lower()

    # Approval of the wrong kind is rejected.
    wrong_kind = approve(client, "terminal_command", project["id"], {"command": "x"})
    rejected = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"], "approval_id": wrong_kind},
    )
    assert rejected.status_code == 403

    # Unknown project never reaches the approval check with a valid approval.
    payload = build_interactive_approval_payload("00000000-0000-4000-8000-000000000000")
    approval_id = approve(
        client, "terminal_interactive", "00000000-0000-4000-8000-000000000000", payload
    )
    missing = client.post(
        "/api/v1/terminal/sessions",
        json={
            "project_id": "00000000-0000-4000-8000-000000000000",
            "approval_id": approval_id,
        },
    )
    assert missing.status_code == 404


def test_session_is_refused_when_sandbox_blocked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.terminal.service.detect_sandbox", blocked_sandbox)
    interactive._sessions.clear()
    project = create_project(client)
    payload = build_interactive_approval_payload(project["id"])
    approval_id = approve(client, "terminal_interactive", project["id"], payload)

    blocked = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"], "approval_id": approval_id},
    )
    assert blocked.status_code == 409
    assert "bubblewrap" in blocked.json()["detail"].lower()
    assert interactive._sessions == {}


def test_session_lifecycle_input_and_close(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    session_id = _open_session(client, project["id"])

    detail = client.get(f"/api/v1/terminal/sessions/{session_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["closed"] is False
    assert "NEXUS fake shell ready" in body["output"]
    cursor = body["cursor"]
    assert cursor > 0

    sent = client.post(
        f"/api/v1/terminal/sessions/{session_id}/input", json={"data": "ls -la\n"}
    )
    assert sent.status_code == 200, sent.text

    polled = _wait_for_output(client, session_id, cursor, "echo> ls -la")
    assert "echo> ls -la" in polled["output"]

    closed = client.delete(f"/api/v1/terminal/sessions/{session_id}")
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed"] is True
    assert closed.json()["exit_reason"] == "closed"

    after = client.get(f"/api/v1/terminal/sessions/{session_id}")
    assert after.json()["closed"] is True

    listed = client.get("/api/v1/terminal/sessions", params={"project_id": project["id"]})
    assert listed.status_code == 200
    assert any(item["id"] == session_id for item in listed.json())


def test_session_sse_stream_delivers_output_and_close_event(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    session_id = _open_session(client, project["id"])

    # Queue an echo, then close so the full buffer (banner + echo) is drained
    # before the stream starts; the stream then replays it and ends with the
    # server-side closed event without needing nested requests.
    assert (
        client.post(
            f"/api/v1/terminal/sessions/{session_id}/input", json={"data": "pwd\n"}
        ).status_code
        == 200
    )
    closed = client.delete(f"/api/v1/terminal/sessions/{session_id}")
    assert closed.status_code == 200
    assert closed.json()["closed"] is True

    collected: list[str] = []
    with client.stream("GET", f"/api/v1/terminal/sessions/{session_id}/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            collected.append(line)
            if any('"closed"' in item for item in collected):
                break

    events = _read_sse_events(collected)
    assert any(event.get("type") == "output" for event in events)
    assert any(event.get("type") == "closed" for event in events)
    output_text = "".join(
        event.get("text", "") for event in events if event.get("type") == "output"
    )
    assert "NEXUS fake shell ready" in output_text
    assert "echo> pwd" in output_text


def test_session_input_validation_and_missing_sessions(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    session_id = _open_session(client, project["id"])

    too_long = client.post(
        f"/api/v1/terminal/sessions/{session_id}/input",
        json={"data": "x" * 4001},
    )
    assert too_long.status_code == 422  # schema max_length

    missing = client.get("/api/v1/terminal/sessions/does-not-exist")
    assert missing.status_code == 404
    missing_input = client.post(
        "/api/v1/terminal/sessions/does-not-exist/input", json={"data": "x"}
    )
    assert missing_input.status_code == 404
    missing_close = client.delete("/api/v1/terminal/sessions/does-not-exist")
    assert missing_close.status_code == 404

    assert client.delete(f"/api/v1/terminal/sessions/{session_id}").status_code == 200
    after_close = client.post(
        f"/api/v1/terminal/sessions/{session_id}/input", json={"data": "x"}
    )
    assert after_close.status_code == 400
    assert "closed" in after_close.json()["detail"].lower()


def test_session_limit_is_enforced(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    opened = [_open_session(client, project["id"]) for _ in range(interactive.MAX_SESSIONS)]

    payload = build_interactive_approval_payload(project["id"])
    approval_id = approve(client, "terminal_interactive", project["id"], payload)
    overflow = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"], "approval_id": approval_id},
    )
    assert overflow.status_code == 409
    assert str(interactive.MAX_SESSIONS) in overflow.json()["detail"]

    for session_id in opened:
        assert client.delete(f"/api/v1/terminal/sessions/{session_id}").status_code == 200


def test_global_stop_blocks_session_creation(
    client: TestClient, fake_sandbox: None
) -> None:
    from app.core.settings import set_setting

    project = create_project(client)
    payload = build_interactive_approval_payload(project["id"])
    approval_id = approve(client, "terminal_interactive", project["id"], payload)
    set_setting("system.global_stop", True)
    try:
        blocked = client.post(
            "/api/v1/terminal/sessions",
            json={"project_id": project["id"], "approval_id": approval_id},
        )
        assert blocked.status_code == 400
        assert "emergency stop" in blocked.json()["detail"].lower()
    finally:
        set_setting("system.global_stop", False)


def test_close_all_sessions_continues_after_one_session_fails(monkeypatch, caplog) -> None:
    from types import SimpleNamespace
    import asyncio

    calls: list[str] = []
    monkeypatch.setattr(
        interactive,
        "_sessions",
        {
            "broken": SimpleNamespace(closed=False),
            "healthy": SimpleNamespace(closed=False),
        },
    )

    async def close_one(session_id: str, *, reason: str, internal: bool):
        calls.append(session_id)
        if session_id == "broken":
            raise RuntimeError("simulated PTY close failure")
        return {"id": session_id, "closed": True}

    monkeypatch.setattr(interactive, "close_session", close_one)

    closed = asyncio.run(interactive.close_all_sessions())

    assert calls == ["broken", "healthy"]
    assert closed == 1
    assert "failed to close during runtime shutdown" in caplog.text


def test_spawn_shell_closes_pty_descriptors_when_process_creation_fails(
    monkeypatch, tmp_path
) -> None:
    import os

    master_fd, slave_fd = os.pipe()

    def fail_spawn(*args, **kwargs):
        raise OSError("simulated subprocess creation failure")

    monkeypatch.setattr(interactive.os, "openpty", lambda: (master_fd, slave_fd))
    monkeypatch.setattr(interactive.asyncio, "create_subprocess_exec", fail_spawn)

    with pytest.raises(OSError, match="simulated subprocess creation failure"):
        asyncio.run(interactive._spawn_shell(str(tmp_path)))

    for descriptor in (master_fd, slave_fd):
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_closed_session_retention_uses_close_time(monkeypatch) -> None:
    from types import SimpleNamespace

    now = {"value": 1000.0}
    monkeypatch.setattr(interactive.time, "monotonic", lambda: now["value"])
    recently_closed = SimpleNamespace(
        closed=True, started_monotonic=1.0, closed_monotonic=950.0
    )
    expired = SimpleNamespace(
        closed=True, started_monotonic=900.0, closed_monotonic=800.0
    )
    interactive._sessions.clear()
    interactive._sessions.update({"recent": recently_closed, "expired": expired})
    interactive._purge_closed()
    assert list(interactive._sessions) == ["recent"]


def test_emergency_stop_closes_interactive_sessions(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    session_id = _open_session(client, project["id"])

    stopped = client.post("/api/v1/security/stop-all", json={"reason": "test"})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["stopped"]["interactive_sessions"] == 1

    detail = client.get(f"/api/v1/terminal/sessions/{session_id}")
    assert detail.status_code == 200
    assert detail.json()["closed"] is True
    assert detail.json()["exit_reason"] == "emergency_stop"

    blocked = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"]},
    )
    assert blocked.status_code == 400
    assert "emergency stop" in blocked.json()["detail"].lower()
    assert client.post("/api/v1/security/resume-all").status_code == 200


def test_concurrent_session_creation_never_exceeds_limit(
    client: TestClient, fake_sandbox: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = create_project(client)
    approvals = [
        approve(
            client,
            "terminal_interactive",
            project["id"],
            build_interactive_approval_payload(project["id"]),
        )
        for _ in range(interactive.MAX_SESSIONS + 2)
    ]

    entered = 0

    async def slow_spawn(_project_root: str):
        nonlocal entered
        entered += 1
        await asyncio.sleep(0.01)
        return FakeShell()

    monkeypatch.setattr(interactive, "_spawn_shell", slow_spawn)

    async def open_many():
        async def attempt(approval_id: str):
            try:
                await interactive.create_session(project["id"], approval_id)
                return "opened"
            except interactive.SessionLimitError:
                return "limited"

        results = await asyncio.gather(*(attempt(item) for item in approvals))
        for session_id in list(interactive._sessions):
            await interactive.close_session(session_id, internal=True)
        return results

    results = asyncio.run(open_many())
    assert results.count("opened") == interactive.MAX_SESSIONS
    assert results.count("limited") == 2
    assert entered == interactive.MAX_SESSIONS


def test_interactive_approval_is_single_use(
    client: TestClient, fake_sandbox: None
) -> None:
    project = create_project(client)
    approval_id = approve(
        client,
        "terminal_interactive",
        project["id"],
        build_interactive_approval_payload(project["id"]),
    )
    first = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"], "approval_id": approval_id},
    )
    assert first.status_code == 200, first.text
    replay = client.post(
        "/api/v1/terminal/sessions",
        json={"project_id": project["id"], "approval_id": approval_id},
    )
    assert replay.status_code == 403
    assert "consumed" in replay.json()["detail"].lower()
    assert client.delete(f"/api/v1/terminal/sessions/{first.json()['id']}").status_code == 200


def test_send_input_waits_for_async_writer(
    client: TestClient, fake_sandbox: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = create_project(client)
    session_id = _open_session(client, project["id"])
    session = interactive._sessions[session_id]
    writes: list[bytes] = []

    async def delayed_write(data: bytes) -> None:
        await asyncio.sleep(0.01)
        writes.append(data)

    monkeypatch.setattr(session.shell, "write", delayed_write)
    asyncio.run(interactive.send_input(session_id, "echo async"))
    assert writes == [b"echo async"]
    client.delete(f"/api/v1/terminal/sessions/{session_id}")
