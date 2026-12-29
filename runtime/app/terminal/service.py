"""Approval-gated terminal execution inside a bubblewrap sandbox.

The runtime never falls back to a host shell. If bubblewrap or user namespaces are
unavailable, execution is refused with an explicit capability error.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.auth.principal import owner_scope_id
from app.core.audit import record_audit
from app.core.utils import new_id, truncate, utc_now
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import project_workspace_root

MAX_COMMAND_LENGTH = 4000
MAX_TIMEOUT_SECONDS = 300
MAX_OUTPUT_CHARS = 200_000
APPROVAL_KIND = "terminal_command"
SANDBOX_TOOL = "bwrap"

_probe_cache: tuple[float, dict[str, Any]] | None = None
_preview_probe_cache: tuple[float, dict[str, Any]] | None = None
_active_processes: dict[str, asyncio.subprocess.Process] = {}


class TerminalError(Exception):
    """Raised for invalid terminal requests."""


class SandboxUnavailableError(TerminalError):
    """Raised when no safe sandbox is available on this host."""


class TerminalApprovalRequiredError(TerminalError):
    """Raised when execution is attempted without an approval."""


@dataclass(slots=True)
class SandboxInfo:
    tool: str
    available: bool
    reason: str
    architecture: str
    probe_command: list[str]


def _probe_bubblewrap(bwrap_path: str) -> tuple[bool, str]:
    true_binary = shutil.which("true")
    if not true_binary:
        for candidate in ("/system/bin/true", "/usr/bin/true", "/bin/true"):
            if os.path.exists(candidate):
                true_binary = candidate
                break
    if not true_binary:
        return False, "Cannot locate a 'true' binary to probe bubblewrap."
    probe = [
        bwrap_path,
        "--die-with-parent",
        "--unshare-all",
        "--ro-bind",
        "/",
        "/",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--",
        true_binary,
    ]
    try:
        completed = subprocess.run(probe, capture_output=True, text=True, timeout=6)
    except subprocess.TimeoutExpired:
        return False, "bubblewrap probe timed out."
    except OSError as exc:
        return False, f"bubblewrap probe could not start: {exc}"
    if completed.returncode == 0:
        return True, ""
    detail = (completed.stderr or completed.stdout or "").strip()
    return False, truncate(detail, 400) or f"bubblewrap probe exited with code {completed.returncode}."


def detect_sandbox(*, force: bool = False) -> dict[str, Any]:
    global _probe_cache
    now = time.monotonic()
    if not force and _probe_cache is not None and now - _probe_cache[0] < 30:
        return dict(_probe_cache[1])
    bwrap_path = shutil.which(SANDBOX_TOOL)
    if not bwrap_path:
        info = {
            "tool": SANDBOX_TOOL,
            "available": False,
            "reason": (
                "bubblewrap (bwrap) was not found on PATH. NEXUS IDE requires bubblewrap for "
                "sandboxed terminal commands and will not execute commands directly on the host."
            ),
            "architecture": os.uname().machine if hasattr(os, "uname") else "unknown",
            "network": "denied",
            "filesystem": "project-scoped when available",
            "fallback_to_host": False,
        }
    else:
        ok, reason = _probe_bubblewrap(bwrap_path)
        info = {
            "tool": SANDBOX_TOOL,
            "available": ok,
            "reason": "" if ok else f"bubblewrap is installed but user namespaces are unavailable: {reason}",
            "architecture": os.uname().machine if hasattr(os, "uname") else "unknown",
            "network": "denied",
            "filesystem": "project-scoped when available",
            "fallback_to_host": False,
        }
    _probe_cache = (now, info)
    return dict(info)


def get_terminal_status() -> dict[str, Any]:
    sandbox = detect_sandbox()
    return {
        "supported": sandbox["available"],
        "status": "available" if sandbox["available"] else "blocked",
        "approval_required": True,
        "fallback_to_host": False,
        "sandbox": sandbox,
        "capabilities": {
            "execute": sandbox["available"],
            # Interactive sessions stream over SSE when the sandbox exists;
            # one-shot execute still returns its full output at completion.
            "streaming_output": sandbox["available"],
            "interactive_shell": sandbox["available"],
            "network_access": False,
        },
        "blocked_reason": sandbox["reason"] if not sandbox["available"] else "",
        "requirements": ["bubblewrap (bwrap) binary", "Linux user namespaces enabled"],
    }


def _validate_command(command: str) -> str:
    cleaned = command.strip()
    if not cleaned:
        raise TerminalError("Command cannot be empty.")
    if len(cleaned) > MAX_COMMAND_LENGTH:
        raise TerminalError(f"Command must be {MAX_COMMAND_LENGTH} characters or fewer.")
    if "\x00" in cleaned:
        raise TerminalError("Command contains invalid characters.")
    return cleaned


def _validate_timeout(timeout_seconds: Any) -> int:
    try:
        value = int(timeout_seconds)
    except (TypeError, ValueError) as exc:
        raise TerminalError("timeout_seconds must be an integer.") from exc
    if value < 1 or value > MAX_TIMEOUT_SECONDS:
        raise TerminalError(f"timeout_seconds must be between 1 and {MAX_TIMEOUT_SECONDS}.")
    return value


def build_approval_payload(project_id: str, command: str, timeout_seconds: int = 30) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "command": _validate_command(command),
        "timeout_seconds": _validate_timeout(timeout_seconds),
    }


def _bwrap_base(project_root: str, bwrap_path: str | None = None) -> tuple[list[str], str]:
    """Shared bubblewrap prefix granting access only to project and runtime prefixes."""
    executable = bwrap_path or shutil.which(SANDBOX_TOOL) or SANDBOX_TOOL
    prefix = sys.prefix
    args: list[str] = [
        executable,
        "--die-with-parent",
        "--new-session",
        "--unshare-all",
        "--cap-drop",
        "ALL",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
    ]
    seen: set[str] = set()
    for read_only in (
        "/usr",
        "/bin",
        "/sbin",
        "/lib",
        "/lib32",
        "/lib64",
        "/system",
        "/apex",
        "/linkerconfig",
        "/product",
        "/odm",
        prefix,
    ):
        if read_only in seen or not os.path.exists(read_only):
            continue
        seen.add(read_only)
        args.extend(["--ro-bind", read_only, read_only])
    if os.path.exists("/etc/ld.so.cache"):
        args.extend(["--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"])
    args.extend(["--bind", project_root, project_root, "--chdir", project_root])
    args.append("--clearenv")
    args.extend(["--setenv", "HOME", project_root])
    args.extend(["--setenv", "PATH", f"{prefix}/bin:/system/bin:/usr/bin:/bin"])
    args.extend(["--setenv", "TERM", "dumb"])
    args.extend(["--setenv", "LANG", "C.UTF-8"])
    shell = f"{prefix}/bin/sh" if os.path.exists(f"{prefix}/bin/sh") else (shutil.which("sh") or "/bin/sh")
    return args, shell


def detect_preview_sandbox(*, force: bool = False) -> dict[str, Any]:
    """Probe the separate Bubblewrap profile that shares networking for loopback preview."""
    global _preview_probe_cache
    now = time.monotonic()
    if not force and _preview_probe_cache is not None and now - _preview_probe_cache[0] < 30:
        return dict(_preview_probe_cache[1])
    bwrap_path = shutil.which(SANDBOX_TOOL)
    if not bwrap_path:
        result = {
            "available": False,
            "tool": SANDBOX_TOOL,
            "reason": "bubblewrap (bwrap) is required for development preview; no host-shell fallback is available.",
            "network": "blocked",
        }
    else:
        true_path = shutil.which("true")
        if not true_path:
            result = {
                "available": False,
                "tool": SANDBOX_TOOL,
                "reason": "Cannot locate a 'true' binary to probe the preview sandbox.",
                "network": "blocked",
            }
        else:
            try:
                completed = subprocess.run(
                    [
                        bwrap_path,
                        "--die-with-parent",
                        "--unshare-all",
                        "--share-net",
                        "--ro-bind", "/", "/",
                        "--ro-bind", true_path, true_path,
                        "--proc", "/proc",
                        "--dev", "/dev",
                        "--", true_path,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=3,
                    check=False,
                )
                ok = completed.returncode == 0
                reason = "" if ok else truncate(completed.stderr.decode("utf-8", errors="replace"), 400)
                result = {
                    "available": ok,
                    "tool": SANDBOX_TOOL,
                    "reason": reason or ("Preview network sharing is unavailable on this host." if not ok else ""),
                    "network": "shared",
                }
            except (OSError, subprocess.TimeoutExpired) as exc:
                result = {
                    "available": False,
                    "tool": SANDBOX_TOOL,
                    "reason": f"Preview sandbox probe failed: {type(exc).__name__}.",
                    "network": "blocked",
                }
    _preview_probe_cache = (now, dict(result))
    return dict(result)


def build_preview_bwrap_command(
    project_root: str,
    command: list[str],
    *,
    environment: dict[str, str] | None = None,
    bwrap_path: str | None = None,
) -> list[str]:
    """Build the project-only sandbox profile used by a loopback dev server."""
    if not command or any(not isinstance(item, str) or "\x00" in item for item in command):
        raise TerminalError("Preview command arguments are invalid.")
    args, _ = _bwrap_base(project_root, bwrap_path)
    share_index = args.index("--cap-drop")
    args.insert(share_index, "--share-net")
    for key, value in (environment or {}).items():
        if (
            not key
            or not key.isascii()
            or not key.replace("_", "").isalnum()
            or not isinstance(value, str)
            or "\x00" in value
        ):
            raise TerminalError("Preview environment variables are invalid.")
        args.extend(["--setenv", key, value])
    args.extend(["--", *command])
    return args


def build_bwrap_command(
    project_root: str,
    command: str,
    *,
    bwrap_path: str | None = None,
) -> list[str]:
    """Build a bubblewrap invocation running a single command inside the sandbox."""
    args, shell = _bwrap_base(project_root, bwrap_path)
    args.extend(["--", shell, "-c", command])
    return args


def build_interactive_bwrap_command(
    project_root: str,
    *,
    bwrap_path: str | None = None,
) -> list[str]:
    """Build a bubblewrap invocation running an interactive shell on the sandboxed PTY."""
    args, shell = _bwrap_base(project_root, bwrap_path)
    args.extend(["--", shell, "-i"])
    return args


def _run_from_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "command": row["command"],
        "status": row["status"],
        "approval_id": row["approval_id"],
        "sandbox": row["sandbox"],
        "exit_code": row["exit_code"],
        "stdout": row["stdout"],
        "stderr": row["stderr"],
        "timed_out": bool(row["timed_out"]),
        "duration_ms": row["duration_ms"],
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def list_terminal_runs(project_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 100))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("p.owner_id = ?")
        params.append(scope)
    if project_id:
        clauses.append("terminal_runs.project_id = ?")
        params.append(project_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT terminal_runs.* FROM terminal_runs
            JOIN projects p ON p.id = terminal_runs.project_id
            {where}
            ORDER BY terminal_runs.created_at DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [_run_from_row(row) for row in rows]


def get_terminal_run(run_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM terminal_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise TerminalError("Terminal run not found.")
    try:
        get_project(row["project_id"])
    except ProjectNotFoundError as exc:
        raise TerminalError("Terminal run not found.") from exc
    return _run_from_row(row)


def terminate_active_terminals() -> int:
    """Force-stop any running sandboxed terminal processes (used by global emergency stop)."""
    terminated = 0
    for process in list(_active_processes.values()):
        if process.returncode is not None:
            continue
        try:
            os.killpg(process.pid, signal.SIGKILL)
            terminated += 1
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
                terminated += 1
            except ProcessLookupError:
                pass
    return terminated


async def _read_bounded_output(stream: asyncio.StreamReader, limit_bytes: int) -> bytes:
    """Drain a pipe fully while retaining only a bounded output prefix."""
    captured = bytearray()
    while True:
        chunk = await stream.read(64 * 1024)
        if not chunk:
            break
        remaining = limit_bytes - len(captured)
        if remaining > 0:
            captured.extend(chunk[:remaining])
    return bytes(captured)


def _kill_sandbox_process(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except ProcessLookupError:
            pass


async def _wait_for_sandbox_exit(process: asyncio.subprocess.Process) -> None:
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


async def _execute_sandboxed(project_root: str, command: str, timeout_seconds: int, run_id: str | None = None) -> dict[str, Any]:
    argv = build_bwrap_command(project_root, command)
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=project_root,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    if run_id:
        _active_processes[run_id] = process
    assert process.stdout is not None and process.stderr is not None
    output_limit_bytes = MAX_OUTPUT_CHARS * 4
    stdout_task = asyncio.create_task(_read_bounded_output(process.stdout, output_limit_bytes))
    stderr_task = asyncio.create_task(_read_bounded_output(process.stderr, output_limit_bytes))
    timed_out = False
    try:
        try:
            await asyncio.wait_for(process.wait(), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            timed_out = True
            _kill_sandbox_process(process)
            await _wait_for_sandbox_exit(process)
        stdout_bytes, stderr_bytes = await asyncio.gather(stdout_task, stderr_task)
    finally:
        # Cancellation, pipe errors, and unexpected failures must never orphan
        # a command or leave its process handle registered as active.
        if process.returncode is None:
            _kill_sandbox_process(process)
            await _wait_for_sandbox_exit(process)
        if not stdout_task.done() or not stderr_task.done():
            await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        if run_id:
            _active_processes.pop(run_id, None)

    duration_ms = int((time.monotonic() - started) * 1000)
    stdout = stdout_bytes.decode("utf-8", errors="replace")[:MAX_OUTPUT_CHARS]
    stderr = stderr_bytes.decode("utf-8", errors="replace")[:MAX_OUTPUT_CHARS]
    return {
        "exit_code": process.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
    }


async def execute_command(
    project_id: str,
    command: str,
    *,
    timeout_seconds: int = 30,
    approval_id: str | None = None,
) -> dict[str, Any]:
    from app.core.settings import get_setting

    if get_setting("system.global_stop", False):
        raise TerminalError("Global emergency stop is active. Resume execution in Security Center before running commands.")
    clean_command = _validate_command(command)
    clean_timeout = _validate_timeout(timeout_seconds)
    try:
        project = get_project(project_id)
    except ProjectNotFoundError as exc:
        raise TerminalError(f"Project not found: {project_id}") from exc
    if not approval_id:
        raise TerminalApprovalRequiredError(
            "Terminal commands require explicit approval. Create an approval with kind 'terminal_command' "
            "and payload {project_id, command, timeout_seconds}, approve it, then execute with approval_id."
        )
    payload = build_approval_payload(project_id, clean_command, clean_timeout)
    sandbox = detect_sandbox()
    if not sandbox["available"]:
        raise SandboxUnavailableError(sandbox["reason"])
    try:
        consume_approval(approval_id, APPROVAL_KIND, project_id, payload)
    except ApprovalError as exc:
        raise TerminalApprovalRequiredError(str(exc)) from exc

    try:
        project_root = str(project_workspace_root(project["id"]))
    except Exception as exc:
        raise TerminalError(f"Project workspace is unavailable: {exc}") from exc

    run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO terminal_runs (id, project_id, command, status, approval_id, sandbox, created_at, started_at)
            VALUES (?, ?, ?, 'running', ?, ?, ?, ?)
            """,
            (run_id, project_id, clean_command, approval_id, SANDBOX_TOOL, now, now),
        )
        record_audit(connection, "terminal.execute.start", run_id, f"project={project_id} approval={approval_id} sandbox={SANDBOX_TOOL}")

    try:
        result = await _execute_sandboxed(project_root, clean_command, clean_timeout, run_id)
        status = "timeout" if result["timed_out"] else ("completed" if result["exit_code"] == 0 else "failed")
        error = ""
        if result["timed_out"]:
            error = f"Command exceeded the {clean_timeout}s timeout and was terminated."
        elif result["exit_code"] != 0:
            error = f"Command exited with code {result['exit_code']}."
    except OSError as exc:
        result = {
            "exit_code": None,
            "stdout": "",
            "stderr": "",
            "timed_out": False,
            "duration_ms": 0,
        }
        status = "failed"
        error = f"Sandbox failed to start: {exc}"
    finished = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE terminal_runs SET status = ?, exit_code = ?, stdout = ?, stderr = ?, timed_out = ?,
                duration_ms = ?, error = ?, finished_at = ? WHERE id = ?
            """,
            (
                status,
                result["exit_code"],
                result["stdout"],
                result["stderr"],
                1 if result["timed_out"] else 0,
                result["duration_ms"],
                error,
                finished,
                run_id,
            ),
        )
        record_audit(connection, "terminal.execute.finish", run_id, f"status={status} exit_code={result['exit_code']}")
    return get_terminal_run(run_id)
