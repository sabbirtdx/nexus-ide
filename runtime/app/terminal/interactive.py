"""Interactive sandboxed shell sessions with streamed output.

Sessions are approval-gated (kind ``terminal_interactive``), run only inside
the bubblewrap sandbox — never on the host — stream output over SSE, accept
bounded input, and are closed by idle/absolute timeouts or explicit request.
On hosts without bubblewrap every create attempt fails with
``SandboxUnavailableError``; there is no host fallback by design.

The PTY-backed spawn path can only run where bubblewrap works. Automated tests
drive the full session lifecycle against a fake shell everywhere so the state
machine, streaming, input, limits, and approval gates are covered on all hosts,
and real bubblewrap PTY integration tests run in Linux CI where user namespaces
are available. On hosts where the sandbox is blocked, every session is refused.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import time
import weakref
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.auth.principal import owner_scope_id
from app.core.audit import record_audit
from app.core.utils import new_id, utc_now
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.terminal import service as terminal_service
from app.terminal.service import (
    SandboxUnavailableError,
    TerminalApprovalRequiredError,
    TerminalError,
    build_interactive_bwrap_command,
)
from app.workspace.service import project_workspace_root

APPROVAL_KIND = "terminal_interactive"
SANDBOX_TOOL = "bwrap"
MAX_SESSIONS = 4
IDLE_TIMEOUT_SECONDS = 600
MAX_SESSION_SECONDS = 3600
MAX_INPUT_CHARS = 4000
MAX_OUTPUT_CHARS = 200_000
SSE_PING_SECONDS = 15.0
CLOSED_PURGE_SECONDS = 120.0

logger = logging.getLogger(__name__)


class SessionError(TerminalError):
    """Raised for invalid interactive session requests."""


class SessionNotFoundError(SessionError):
    """Raised when an interactive session does not exist."""


class SessionLimitError(SessionError):
    """Raised when too many interactive sessions are open."""


def build_interactive_approval_payload(project_id: str) -> dict[str, Any]:
    return {"project_id": project_id}


class ShellHandle:
    """Handle for a spawned sandboxed shell: queue of output chunks (None = EOF)."""

    def __init__(self, queue: asyncio.Queue[bytes | None], pid: int | None, close_fn: Any, write_fn: Any) -> None:
        self.queue = queue
        self.pid = pid
        self._close_fn = close_fn
        self._write_fn = write_fn
        self._closed = False

    async def write(self, data: bytes) -> None:
        if self._closed:
            raise SessionError("Session is closed.")
        await self._write_fn(data)

    async def close(self) -> None:
        if self._closed:
            return
        await self._close_fn()
        self._closed = True


async def _terminate_spawned_shell(process: asyncio.subprocess.Process) -> None:
    """Kill and reap a just-spawned PTY child before releasing its descriptors."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


async def _spawn_shell(project_root: str) -> ShellHandle:
    """Spawn an interactive shell inside bubblewrap on a fresh PTY."""
    argv = build_interactive_bwrap_command(project_root)
    master_fd, slave_fd = os.openpty()
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=project_root,
            start_new_session=True,
        )
    except BaseException:
        for descriptor in (master_fd, slave_fd):
            with contextlib.suppress(OSError):
                os.close(descriptor)
        raise

    master_stream = None
    try:
        os.close(slave_fd)
        queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        master_stream = os.fdopen(master_fd, "rb", 0)
        transport, _ = await loop.connect_read_pipe(lambda: protocol, master_stream)
    except BaseException:
        if master_stream is not None:
            with contextlib.suppress(OSError):
                master_stream.close()
        else:
            with contextlib.suppress(OSError):
                os.close(master_fd)
        with contextlib.suppress(Exception):
            await _terminate_spawned_shell(process)
        raise

    async def pump() -> None:
        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                queue.put_nowait(chunk)
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            queue.put_nowait(None)

    pump_task = asyncio.create_task(pump())
    os.set_blocking(master_fd, False)
    write_lock = asyncio.Lock()

    async def write_fn(data: bytes) -> None:
        async with write_lock:
            view = memoryview(data)
            loop = asyncio.get_running_loop()
            while view:
                try:
                    written = os.write(master_fd, view)
                    if written <= 0:
                        raise SessionError("Shell input made no forward progress.")
                    view = view[written:]
                except BlockingIOError:
                    writable = loop.create_future()
                    loop.add_writer(
                        master_fd,
                        lambda: None if writable.done() else writable.set_result(None),
                    )
                    try:
                        await writable
                    finally:
                        loop.remove_writer(master_fd)
                except (OSError, ValueError) as exc:
                    raise SessionError(f"Shell is no longer writable: {exc}") from exc

    async def close_fn() -> None:
        try:
            await _terminate_spawned_shell(process)
        finally:
            transport.close()
            pump_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump_task
            queue.put_nowait(None)

    return ShellHandle(queue=queue, pid=process.pid, close_fn=close_fn, write_fn=write_fn)


@dataclass
class InteractiveSession:
    id: str
    project_id: str
    project_root: str
    approval_id: str
    created_at: str
    started_monotonic: float
    last_activity: float
    shell: ShellHandle
    text: str = ""
    closed: bool = False
    exit_reason: str = ""
    close_reason: str = ""
    closed_monotonic: float | None = None
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    pump_task: asyncio.Task[Any] | None = None
    watchdog_task: asyncio.Task[Any] | None = None

    def summary(self, cursor: int = 0) -> dict[str, Any]:
        cursor = max(0, min(cursor, len(self.text)))
        return {
            "id": self.id,
            "project_id": self.project_id,
            "created_at": self.created_at,
            "closed": self.closed,
            "exit_reason": self.exit_reason,
            "output": self.text[cursor:],
            "cursor": len(self.text),
            "idle_timeout_seconds": IDLE_TIMEOUT_SECONDS,
            "max_session_seconds": MAX_SESSION_SECONDS,
        }

    async def append(self, data: bytes) -> None:
        if not data:
            return
        text = data.decode("utf-8", errors="replace")
        async with self.cond:
            room = MAX_OUTPUT_CHARS - len(self.text)
            if room <= 0:
                return
            self.text += text[:room]
            self.cond.notify_all()

    async def read_after(self, cursor: int) -> tuple[str, int, bool]:
        async with self.cond:
            while cursor >= len(self.text) and not self.closed:
                await self.cond.wait()
            return self.text[cursor:], len(self.text), self.closed

    async def mark_closed(self, reason: str) -> None:
        async with self.cond:
            if self.closed:
                return
            self.closed = True
            self.exit_reason = reason
            self.closed_monotonic = time.monotonic()
            self.cond.notify_all()


_sessions: dict[str, InteractiveSession] = {}
_session_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _session_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _session_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _session_locks[loop] = lock
    return lock


def _purge_closed() -> None:
    now = time.monotonic()
    for session_id in list(_sessions):
        session = _sessions[session_id]
        closed_at = session.closed_monotonic
        if session.closed and closed_at is not None and now - closed_at > CLOSED_PURGE_SECONDS:
            _sessions.pop(session_id, None)


def _require_session(session_id: str) -> InteractiveSession:
    session = _sessions.get(session_id)
    if session is None:
        raise SessionNotFoundError("Interactive session not found.")
    try:
        get_project(session.project_id)
    except ProjectNotFoundError as exc:
        raise SessionNotFoundError("Interactive session not found.") from exc
    return session


async def _pump(session: InteractiveSession) -> None:
    try:
        while True:
            chunk = await session.shell.queue.get()
            if chunk is None:
                break
            await session.append(chunk)
    finally:
        await session.mark_closed(session.close_reason or "exited")


async def _watchdog(session: InteractiveSession) -> None:
    try:
        while not session.closed:
            await asyncio.sleep(15)
            now = time.monotonic()
            if now - session.started_monotonic > MAX_SESSION_SECONDS:
                await close_session(session.id, reason="max_duration", internal=True)
                return
            if now - session.last_activity > IDLE_TIMEOUT_SECONDS:
                await close_session(session.id, reason="idle_timeout", internal=True)
                return
    except asyncio.CancelledError:
        pass


async def create_session(project_id: str, approval_id: str | None = None) -> dict[str, Any]:
    from app.core.settings import get_setting

    # Serialize capacity check, approval consumption, spawn, and registration.
    # Emergency stop sets the global flag before waiting for this lock, so an
    # in-flight spawn is closed immediately after it registers.
    async with _session_lock():
        if get_setting("system.global_stop", False):
            raise TerminalError(
                "Global emergency stop is active. Resume execution in Security Center before opening sessions."
            )
        try:
            project = get_project(project_id)
        except ProjectNotFoundError as exc:
            raise SessionNotFoundError(f"Project not found: {project_id}") from exc

        sandbox = terminal_service.detect_sandbox()
        if not sandbox["available"]:
            raise SandboxUnavailableError(sandbox["reason"])

        _purge_closed()
        if sum(1 for session in _sessions.values() if not session.closed) >= MAX_SESSIONS:
            raise SessionLimitError(f"At most {MAX_SESSIONS} interactive sessions may be open at once.")

        payload = build_interactive_approval_payload(project_id)
        if not approval_id:
            raise TerminalApprovalRequiredError(
                "Interactive sessions require explicit approval. Create an approval with kind "
                "'terminal_interactive' and payload {project_id}, approve it, then open the session "
                "with approval_id."
            )

        try:
            project_root = str(project_workspace_root(project["id"]))
        except Exception as exc:
            raise SessionError(f"Project workspace is unavailable: {exc}") from exc

        # Do not consume an approval until capacity and all preflight checks pass.
        try:
            consume_approval(approval_id, APPROVAL_KIND, project_id, payload)
        except ApprovalError as exc:
            raise TerminalApprovalRequiredError(str(exc)) from exc

        shell = await _spawn_shell(project_root)
        session = InteractiveSession(
            id=new_id(),
            project_id=project_id,
            project_root=project_root,
            approval_id=approval_id,
            created_at=utc_now(),
            started_monotonic=time.monotonic(),
            last_activity=time.monotonic(),
            shell=shell,
        )
        _sessions[session.id] = session
        session.pump_task = asyncio.create_task(_pump(session))
        session.watchdog_task = asyncio.create_task(_watchdog(session))

        try:
            with get_connection() as connection:
                record_audit(
                    connection,
                    "terminal.session.start",
                    session.id,
                    f"project={project_id} approval={approval_id} sandbox={SANDBOX_TOOL}",
                )
        except Exception:
            await close_session(session.id, reason="startup_error", internal=True)
            _sessions.pop(session.id, None)
            raise
        return session.summary()

def list_sessions(project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 100))
    scoped = owner_scope_id() is not None
    sessions: list[InteractiveSession] = []
    for session in _sessions.values():
        if project_id is not None and session.project_id != project_id:
            continue
        if scoped:
            try:
                get_project(session.project_id)
            except ProjectNotFoundError:
                continue
        sessions.append(session)
    sessions.sort(key=lambda item: item.created_at, reverse=True)
    return [session.summary() for session in sessions[:limit]]


def get_session(session_id: str, cursor: int = 0) -> dict[str, Any]:
    return _require_session(session_id).summary(cursor)


async def send_input(session_id: str, data: str) -> dict[str, Any]:
    session = _require_session(session_id)
    if session.closed:
        raise SessionError("Session is closed.")
    if not data:
        raise SessionError("Input must not be empty.")
    if len(data) > MAX_INPUT_CHARS:
        raise SessionError(f"Input exceeds {MAX_INPUT_CHARS} characters.")
    session.last_activity = time.monotonic()
    written = session.shell.write(data.encode("utf-8"))
    if hasattr(written, "__await__"):
        await written
    return session.summary()


async def close_session(session_id: str, *, reason: str = "closed", internal: bool = False) -> dict[str, Any]:
    session = _session_for_internal(session_id) if internal else _require_session(session_id)
    if not session.closed:
        session.close_reason = reason
        with get_connection() as connection:
            record_audit(
                connection,
                "terminal.session.close",
                session.id,
                f"reason={reason} project={session.project_id}",
            )
        # Closing the shell flushes remaining output through the pump, which
        # then marks the session closed; mark_closed is the idempotent fallback.
        await session.shell.close()
        if session.pump_task is not None:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(session.pump_task, timeout=2)
        await session.mark_closed(reason)
    if session.watchdog_task:
        session.watchdog_task.cancel()
    return session.summary()


def _session_for_internal(session_id: str) -> InteractiveSession:
    session = _sessions.get(session_id)
    if session is None:
        raise SessionNotFoundError("Interactive session not found.")
    return session


async def close_all_sessions(reason: str = "shutdown") -> int:
    """Best-effort close every open session without abandoning later sessions."""
    closed = 0
    async with _session_lock():
        for session_id in list(_sessions):
            session = _sessions.get(session_id)
            if session is None or session.closed:
                continue
            try:
                await close_session(session_id, reason=reason, internal=True)
                closed += 1
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Interactive terminal session %s failed to close during runtime shutdown.",
                    session_id,
                )
    return closed


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def stream_events(session_id: str) -> AsyncIterator[str]:
    """SSE generator: output chunks as they arrive, then a closed event."""
    session = _require_session(session_id)
    cursor = 0
    while True:
        try:
            new_text, cursor, closed = await asyncio.wait_for(
                session.read_after(cursor), timeout=SSE_PING_SECONDS
            )
        except asyncio.TimeoutError:
            yield ": ping\n\n"
            continue
        if new_text:
            yield _sse({"type": "output", "text": new_text})
        if closed and cursor >= len(session.text):
            yield _sse({"type": "closed", "reason": session.exit_reason})
            break
