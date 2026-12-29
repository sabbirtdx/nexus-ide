"""Approval-gated local JavaScript dev-server preview.

Preview runs a detected project dev script inside Bubblewrap. Unlike terminal
commands, this dedicated profile shares the host network namespace so the local
browser can reach the server; the server is forced to bind to loopback and the
user must approve the exact script, port, and network mode before launch.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.auth.principal import owner_scope_id
from app.core.audit import record_audit
from app.core.settings import get_setting
from app.core.utils import new_id, redact_text, truncate, utc_now
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.terminal.service import (
    SandboxUnavailableError,
    build_preview_bwrap_command,
    detect_preview_sandbox,
)
from app.workspace.service import (
    WorkspaceEntryNotFoundError,
    read_workspace_text_file,
    project_workspace_root,
)

APPROVAL_KIND = "preview_server_start"
PREVIEW_HOST = "127.0.0.1"
PREVIEW_PORT_START = 43100
PREVIEW_PORT_END = 43149
MAX_PREVIEW_SERVERS = 2
MAX_PREVIEW_SECONDS = 3600
PREVIEW_IDLE_SECONDS = 900
PREVIEW_START_TIMEOUT_SECONDS = 25
PREVIEW_STOP_TIMEOUT_SECONDS = 3
MAX_LOG_LINES = 300
MAX_LOG_LINE_CHARS = 2000


class PreviewError(Exception):
    """Raised for invalid or unavailable development preview operations."""


class PreviewApprovalRequiredError(PreviewError):
    """Raised when the exact preview launch plan has not been approved."""


class PreviewNotFoundError(PreviewError):
    """Raised when a preview server does not exist or is not owned by the caller."""


class PreviewLimitError(PreviewError):
    """Raised when preview server limits are reached."""


@dataclass
class PreviewServer:
    id: str
    project_id: str
    owner_id: str | None
    port: int
    framework: str
    package_sha256: str
    script_sha256: str
    process: asyncio.subprocess.Process
    started_at: str
    started_monotonic: float
    last_activity: float
    status: str = "starting"
    exit_code: int | None = None
    close_reason: str | None = None
    log_cursor: int = 0
    logs: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    reader_task: asyncio.Task[None] | None = None
    watchdog_task: asyncio.Task[None] | None = None


_servers: dict[str, PreviewServer] = {}


def _port_available(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
            probe.bind((PREVIEW_HOST, port))
        return True
    except OSError:
        return False


def _allocate_port() -> int:
    active = {server.port for server in _servers.values() if server.status in {"starting", "running"}}
    for port in range(PREVIEW_PORT_START, PREVIEW_PORT_END + 1):
        if port not in active and _port_available(port):
            return port
    raise PreviewLimitError("No free loopback preview port is available. Stop an existing preview and try again.")


def _detect_framework(script: str) -> tuple[str, list[str], dict[str, str]]:
    if (
        not isinstance(script, str)
        or not script.strip()
        or len(script) > 500
        or any(ord(char) < 32 and char not in "\\t" for char in script)
    ):
        raise PreviewError("package.json must define a dev script containing 1–500 printable characters.")
    if re.search(r"--(?:host|hostname)(?:=|\s)", script, re.IGNORECASE):
        raise PreviewError("Remove explicit host/hostname flags from the package dev script; NEXUS supplies a loopback-only host.")
    if re.search(r"\bnext\s+dev\b", script):
        return "next", ["--hostname", PREVIEW_HOST, "--port"], {}
    if re.search(r"\breact-scripts\s+start\b", script):
        return "react-scripts", [], {}
    if re.search(r"\bng\s+serve\b", script):
        return "angular", ["--host", PREVIEW_HOST, "--port"], {}
    if re.search(r"\bastro\s+dev\b", script):
        return "astro", ["--host", PREVIEW_HOST, "--port", "--strictPort"], {}
    if re.search(r"\bnuxt\s+dev\b", script):
        return "nuxt", ["--host", PREVIEW_HOST, "--port"], {}
    if re.search(r"\bwebpack\s+serve\b", script):
        return "webpack-dev-server", ["--host", PREVIEW_HOST, "--port"], {}
    if re.search(r"\bvite\b", script):
        return "vite", ["--host", PREVIEW_HOST, "--port", "--strictPort"], {}
    raise PreviewError(
        "Unsupported dev script. Supported frameworks are Vite, Next.js, Astro, Angular, Nuxt, webpack-dev-server, and Create React App."
    )


def _build_plan(project_id: str, port: int | None = None) -> dict[str, Any]:
    project = get_project(project_id)
    root = project_workspace_root(project_id)
    if port is None:
        port = _allocate_port()
    if not isinstance(port, int) or isinstance(port, bool) or not PREVIEW_PORT_START <= port <= PREVIEW_PORT_END:
        raise PreviewError("Preview port is outside the allowed local port range.")
    if not _port_available(port):
        raise PreviewError("The selected preview port is no longer available. Request a new preview approval.")

    try:
        package = read_workspace_text_file(project_id, "package.json")
    except WorkspaceEntryNotFoundError as exc:
        raise PreviewError("No package.json was found in the project root.") from exc
    try:
        package_data = json.loads(package["content"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise PreviewError("Project package.json is not valid JSON.") from exc
    scripts = package_data.get("scripts") if isinstance(package_data, dict) else None
    dev_script = scripts.get("dev") if isinstance(scripts, dict) else None
    framework, args, extra_env = _detect_framework(dev_script)

    modules_path = root / "node_modules"
    try:
        modules_info = modules_path.lstat()
    except FileNotFoundError as exc:
        raise PreviewError("Project dependencies are not installed. Install them before starting preview; NEXUS will not run an automatic package install.") from exc
    if stat.S_ISLNK(modules_info.st_mode) or not stat.S_ISDIR(modules_info.st_mode):
        raise PreviewError("Project node_modules must be a real directory, not a symbolic link.")

    npm_path = shutil.which("npm")
    if not npm_path or not shutil.which("node"):
        raise PreviewError("Node.js and npm must both be installed on the runtime PATH.")
    command = [npm_path, "run", "dev"]
    if args:
        command.extend(["--", *args, str(port)])
    environment = {
        "HOST": PREVIEW_HOST,
        "HOSTNAME": PREVIEW_HOST,
        "PORT": str(port),
        "BROWSER": "none",
        "CI": "true",
        "NO_COLOR": "1",
    }
    environment.update(extra_env)
    package_sha = package["sha256"]
    script_sha = hashlib.sha256(dev_script.encode("utf-8")).hexdigest()
    payload = {
        "action": "start_dev_server",
        "project_id": project_id,
        "package_json_sha256": package_sha,
        "dev_script_sha256": script_sha,
        "framework": framework,
        "command": command,
        "environment": environment,
        "host": PREVIEW_HOST,
        "port": port,
        "network_mode": "shared",
    }
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "framework": framework,
        "command": command,
        "host": PREVIEW_HOST,
        "port": port,
        "url": f"http://{PREVIEW_HOST}:{port}/",
        "network_mode": "shared",
        "network_warning": "The preview server shares the host network namespace and may make outbound network requests. It is sandboxed to the project filesystem and must listen only on 127.0.0.1.",
        "package_json_sha256": package_sha,
        "dev_script_sha256": script_sha,
        "approval_kind": APPROVAL_KIND,
        "approval_payload": payload,
        "requires_approval": True,
    }


def preview_start_plan(project_id: str, port: int | None = None) -> dict[str, Any]:
    _ = get_project(project_id)
    sandbox = detect_preview_sandbox()
    if not sandbox["available"]:
        raise SandboxUnavailableError(sandbox["reason"])
    plan = _build_plan(project_id, port)
    _audit(project_id, "plan", f"framework={plan['framework']} port={plan['port']}")
    return plan


def _port_is_loopback_only(port: int) -> bool:
    """Fail closed unless /proc shows the port listening only on loopback addresses."""
    found = False
    expected_v4 = f"0100007F:{port:04X}"
    expected_v6 = f"00000000000000000000000001000000:{port:04X}"
    for proc_path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(proc_path, "r", encoding="ascii") as handle:
                lines = handle.read().splitlines()[1:]
        except FileNotFoundError:
            continue
        except OSError:
            return False
        for line in lines:
            fields = line.split()
            if len(fields) < 4 or fields[3] != "0A":
                continue
            local = fields[1].upper()
            if not local.endswith(f":{port:04X}"):
                continue
            found = True
            if local not in {expected_v4, expected_v6}:
                return False
    return found


async def _read_output(server: PreviewServer) -> None:
    stream = server.process.stdout
    if stream is not None:
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                line = redact_text(raw.decode("utf-8", errors="replace").rstrip())[:MAX_LOG_LINE_CHARS]
                server.log_cursor += 1
                server.logs.append({"cursor": server.log_cursor, "text": line})
        except (OSError, asyncio.CancelledError):
            pass
    try:
        server.exit_code = await server.process.wait()
    except Exception:
        server.exit_code = server.process.returncode
    if server.status not in {"stopping", "stopped"}:
        server.status = "stopped"
        server.close_reason = "process_exited"


async def _wait_until_ready(server: PreviewServer) -> bool:
    deadline = time.monotonic() + PREVIEW_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if server.process.returncode is not None:
            return False
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(PREVIEW_HOST, server.port),
                timeout=0.5,
            )
            writer.close()
            await writer.wait_closed()
            return _port_is_loopback_only(server.port)
        except (OSError, asyncio.TimeoutError):
            await asyncio.sleep(0.2)
    return False


async def _stop_server(server: PreviewServer, reason: str) -> dict[str, Any]:
    server.status = "stopping"
    server.close_reason = reason
    if server.process.returncode is None:
        try:
            os.killpg(server.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(server.process.wait(), timeout=PREVIEW_STOP_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            try:
                os.killpg(server.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await server.process.wait()
    server.status = "stopped"
    if server.reader_task and server.reader_task is not asyncio.current_task():
        try:
            await asyncio.wait_for(server.reader_task, timeout=1.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            server.reader_task.cancel()
    if server.watchdog_task and server.watchdog_task is not asyncio.current_task():
        server.watchdog_task.cancel()
    return _server_summary(server)


async def _watchdog(server: PreviewServer) -> None:
    while server.status == "running":
        await asyncio.sleep(5)
        now = time.monotonic()
        if now - server.started_monotonic > MAX_PREVIEW_SECONDS:
            await _stop_server(server, "max_duration")
            return
        if now - server.last_activity > PREVIEW_IDLE_SECONDS:
            await _stop_server(server, "idle_timeout")
            return
        if server.process.returncode is not None:
            server.status = "stopped"
            server.close_reason = "process_exited"
            return


def _server_summary(server: PreviewServer) -> dict[str, Any]:
    return {
        "id": server.id,
        "project_id": server.project_id,
        "port": server.port,
        "host": PREVIEW_HOST,
        "url": f"http://{PREVIEW_HOST}:{server.port}/",
        "framework": server.framework,
        "status": server.status,
        "started_at": server.started_at,
        "exit_code": server.exit_code,
        "close_reason": server.close_reason,
        "network_mode": "shared",
        "network_warning": "Project server can make outbound network requests while running; its HTTP listener is restricted to loopback.",
    }


async def start_preview_server(project_id: str, port: int, approval_id: str | None) -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise PreviewError("Global emergency stop is active; preview servers are blocked.")
    plan = _build_plan(project_id, port)
    sandbox = detect_preview_sandbox(force=True)
    if not sandbox["available"]:
        raise SandboxUnavailableError(sandbox["reason"])
    active = [item for item in _servers.values() if item.status in {"starting", "running"}]
    if len(active) >= MAX_PREVIEW_SERVERS:
        raise PreviewLimitError(f"At most {MAX_PREVIEW_SERVERS} development preview servers may run at once.")
    if any(item.project_id == project_id for item in active):
        raise PreviewLimitError("This project already has a running preview server. Stop it before starting another.")
    try:
        consume_approval(approval_id, APPROVAL_KIND, project_id, plan["approval_payload"])
    except ApprovalError as exc:
        if "payload no longer matches" in str(exc).lower():
            raise PreviewApprovalRequiredError("package.json, dev script, port, or preview options changed after approval. Review a new launch plan.") from exc
        raise PreviewApprovalRequiredError(str(exc)) from exc

    root = project_workspace_root(project_id)
    argv = build_preview_bwrap_command(
        str(root),
        plan["command"],
        environment=plan["approval_payload"]["environment"],
    )
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(root),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        raise PreviewError(f"Could not start the sandboxed preview process: {type(exc).__name__}.") from exc

    server = PreviewServer(
        id=new_id("preview"),
        project_id=project_id,
        owner_id=owner_scope_id(),
        port=port,
        framework=plan["framework"],
        package_sha256=plan["package_json_sha256"],
        script_sha256=plan["dev_script_sha256"],
        process=process,
        started_at=utc_now(),
        started_monotonic=time.monotonic(),
        last_activity=time.monotonic(),
    )
    _servers[server.id] = server
    server.reader_task = asyncio.create_task(_read_output(server), name=f"nexus-preview-output-{server.id}")
    if get_setting("system.global_stop", False):
        await _stop_server(server, "emergency_stop")
        raise PreviewError("Global emergency stop became active while starting preview.")
    ready = await _wait_until_ready(server)
    if not ready:
        logs = " ".join(item["text"] for item in list(server.logs)[-8:])
        await _stop_server(server, "startup_failed")
        _audit(project_id, "start.failed", f"framework={server.framework} port={port}")
        raise PreviewError(
            "Development server did not become ready on loopback within the startup limit. "
            + (truncate(logs, 700) if logs else "Check project dependencies and the dev script.")
        )
    server.status = "running"
    server.watchdog_task = asyncio.create_task(_watchdog(server), name=f"nexus-preview-watchdog-{server.id}")
    _audit(project_id, "start", f"server={server.id} framework={server.framework} port={port}")
    return _server_summary(server)


def _require_server(server_id: str) -> PreviewServer:
    server = _servers.get(server_id)
    if server is None:
        raise PreviewNotFoundError("Preview server not found.")
    try:
        get_project(server.project_id)
    except ProjectNotFoundError as exc:
        raise PreviewNotFoundError("Preview server not found.") from exc
    if server.owner_id != owner_scope_id():
        raise PreviewNotFoundError("Preview server not found.")
    return server


def list_preview_servers(project_id: str) -> dict[str, Any]:
    _ = get_project(project_id)
    items = [
        _server_summary(server)
        for server in _servers.values()
        if server.project_id == project_id and server.owner_id == owner_scope_id()
    ]
    return {"project_id": project_id, "servers": items[:MAX_PREVIEW_SERVERS]}


def get_preview_logs(server_id: str, cursor: int = 0) -> dict[str, Any]:
    server = _require_server(server_id)
    server.last_activity = time.monotonic()
    return {
        "server_id": server.id,
        "status": server.status,
        "cursor": server.log_cursor,
        "logs": [item for item in server.logs if item["cursor"] > cursor],
    }


async def stop_preview_server(server_id: str) -> dict[str, Any]:
    server = _require_server(server_id)
    if server.status in {"stopped", "stopping"}:
        return _server_summary(server)
    result = await _stop_server(server, "user_stop")
    _audit(server.project_id, "stop", f"server={server.id}")
    return result


async def close_all_preview_servers(reason: str = "shutdown") -> int:
    count = 0
    for server in list(_servers.values()):
        if server.status in {"starting", "running", "stopping"}:
            try:
                await _stop_server(server, reason)
                count += 1
            except Exception:
                continue
    return count


def _audit(project_id: str, action: str, detail: str) -> None:
    with get_connection() as connection:
        record_audit(connection, f"preview.{action}", project_id, truncate(detail, 300))
