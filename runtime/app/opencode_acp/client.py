"""Bounded stdio JSON-RPC client for the OpenCode ACP server."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import shutil
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.core.utils import redact_text, truncate

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 8 * 1024 * 1024
MAX_STDERR_TAIL_CHARS = 4_000
VERSION_TIMEOUT_SECONDS = 20.0
TERMINATE_TIMEOUT_SECONDS = 3.0

OPENCODE_CONFIG_CONTENT: dict[str, Any] = {
    "permission": {
        "edit": "allow",
        "bash": "deny",
        "webfetch": "deny",
        "websearch": "deny",
        "external_directory": "deny",
        "task": "deny",
        "question": "deny",
        "skill": "deny",
        "read": {
            "*.env": "deny",
            "*.env.*": "deny",
            "*": "allow",
        },
    },
    "share": "disabled",
    "autoupdate": False,
    "snapshot": False,
    "formatter": False,
    "lsp": False,
    "mcp": {},
}


class AcpError(Exception):
    """Base error for OpenCode ACP communication and policy failures."""


class AcpProcessError(AcpError):
    """Raised when the ACP process exits or breaks the JSON-RPC stream."""


class AcpTimeoutError(AcpError):
    """Raised when an ACP request exceeds its timeout."""


class AcpRpcError(AcpError):
    """JSON-RPC error returned by the ACP server."""

    def __init__(self, code: int | str, message: str, data: Any = None) -> None:
        super().__init__(f"OpenCode ACP error {code}: {redact_text(str(message))[:400]}")
        self.code = code
        self.message = str(message)
        self.data = data


def find_opencode_binary() -> tuple[str | None, str]:
    """Locate the OpenCode executable without invoking a shell."""
    override = os.getenv("NEXUS_OPENCODE_BIN", "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate), ""
        found = shutil.which(override)
        if found:
            return found, ""
        return None, (
            "NEXUS_OPENCODE_BIN does not point to an executable file. "
            "Install OpenCode or set NEXUS_OPENCODE_BIN to the opencode executable path."
        )
    found = shutil.which("opencode")
    if found:
        return found, ""
    return None, (
        "OpenCode was not found on PATH. Install the OpenCode CLI on the host "
        "or set NEXUS_OPENCODE_BIN to its executable path. NEXUS never invokes a shell."
    )


async def terminate_process(process: asyncio.subprocess.Process) -> None:
    """Terminate a spawned process group and reap the child."""
    if process.returncode is None:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                await asyncio.wait_for(process.wait(), timeout=TERMINATE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
        else:
            with contextlib.suppress(ProcessLookupError, OSError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=TERMINATE_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError, OSError):
                    process.kill()
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError, OSError):
            await asyncio.wait_for(process.wait(), timeout=TERMINATE_TIMEOUT_SECONDS)
    # Descendants can outlive the leader after a graceful exit.
    if os.name == "posix":
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(process.pid, signal.SIGKILL)


async def probe_version(binary: str) -> tuple[str | None, str]:
    """Run ``opencode --version`` with strict bounds and sanitized output."""
    env = os.environ.copy()
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(OPENCODE_CONFIG_CONTENT)
    try:
        process = await asyncio.create_subprocess_exec(
            binary,
            "--version",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
    except OSError as exc:
        return None, f"Could not start OpenCode: {redact_text(str(exc))[:300]}"
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=VERSION_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError:
        await terminate_process(process)
        return None, "OpenCode version probe timed out."
    except BaseException:
        await terminate_process(process)
        raise
    if process.returncode != 0:
        detail = redact_text((stderr or stdout).decode("utf-8", errors="replace")).strip()
        return None, (
            f"OpenCode version probe exited with code {process.returncode}"
            + (f": {truncate(detail, 300)}" if detail else ".")
        )
    line = (stdout or b"").decode("utf-8", errors="replace").strip().splitlines()
    version = truncate(redact_text(line[0].strip()), 80) if line else ""
    return (version or None), ("" if version else "OpenCode returned no version string.")


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if content.get("type") in {None, "text"} and isinstance(content.get("text"), str):
            return content["text"]
        return ""
    if isinstance(content, list):
        return "".join(_content_text(item) for item in content)
    return ""


def current_model_from_session_new(result: dict[str, Any]) -> str:
    """Extract only the currently configured model identifier from session/new."""
    options = result.get("configOptions")
    if isinstance(options, list):
        for option in options:
            if (
                isinstance(option, dict)
                and option.get("category") == "model"
                and isinstance(option.get("currentValue"), str)
                and option["currentValue"].strip()
            ):
                return truncate(redact_text(option["currentValue"].strip()), 200)
    models = result.get("models")
    if isinstance(models, dict) and isinstance(models.get("currentModelId"), str):
        return truncate(redact_text(models["currentModelId"].strip()), 200)
    return "opencode-configured"


UpdateCallback = Callable[[dict[str, Any]], Awaitable[None] | None]
PermissionCallback = Callable[
    [dict[str, Any], list[dict[str, Any]]], Awaitable[dict[str, Any]] | dict[str, Any]
]


class AcpClient:
    """One OpenCode ACP stdio session with bounded request and event handling."""

    def __init__(
        self,
        *,
        on_update: UpdateCallback | None = None,
        on_permission: PermissionCallback | None = None,
    ) -> None:
        self.process: asyncio.subprocess.Process | None = None
        self._on_update = on_update
        self._on_permission = on_permission
        self._next_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._write_lock = asyncio.Lock()
        self._reader_task: asyncio.Task[Any] | None = None
        self._stderr_task: asyncio.Task[Any] | None = None
        self._stderr_tail = ""
        self._fatal_error: AcpError | None = None
        self._closed = False
        self.tool_calls: dict[str, dict[str, Any]] = {}

    async def start(self, binary: str, cwd: Path) -> None:
        if self.process is not None:
            raise AcpProcessError("OpenCode ACP client is already started.")
        env = os.environ.copy()
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(OPENCODE_CONFIG_CONTENT)
        try:
            process = await asyncio.create_subprocess_exec(
                binary,
                "--pure",
                "acp",
                cwd=str(cwd),
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                limit=MAX_MESSAGE_BYTES + 65_536,
            )
        except OSError as exc:
            raise AcpProcessError(
                f"Could not start OpenCode ACP process: {redact_text(str(exc))[:300]}"
            ) from exc
        self.process = process
        self._reader_task = asyncio.create_task(self._reader_loop(), name="nexus-opencode-acp-reader")
        self._stderr_task = asyncio.create_task(self._stderr_loop(), name="nexus-opencode-acp-stderr")

    async def _stderr_loop(self) -> None:
        assert self.process is not None
        stream = self.process.stderr
        if stream is None:
            return
        try:
            while True:
                chunk = await stream.read(4096)
                if not chunk:
                    return
                text = chunk.decode("utf-8", errors="replace")
                self._stderr_tail = (self._stderr_tail + text)[-MAX_STDERR_TAIL_CHARS:]
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    def _stderr_hint(self) -> str:
        tail = redact_text(self._stderr_tail.strip())
        if not tail:
            return ""
        return f" Process output: {truncate(tail, 300)}"

    def _fail_pending(self, error: AcpError) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(error)
        self._pending.clear()

    def _set_fatal(self, error: AcpError) -> None:
        if self._fatal_error is None:
            self._fatal_error = error
        self._fail_pending(self._fatal_error)

    async def _reader_loop(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        try:
            while True:
                line = await self.process.stdout.readline()
                if not line:
                    self._set_fatal(
                        AcpProcessError("OpenCode ACP closed stdout before finishing." + self._stderr_hint())
                    )
                    return
                if len(line) > MAX_MESSAGE_BYTES:
                    self._set_fatal(AcpProcessError("OpenCode ACP message exceeded the 8 MB limit."))
                    return
                try:
                    message = json.loads(line.decode("utf-8", errors="replace"))
                except ValueError:
                    self._set_fatal(AcpProcessError("OpenCode ACP returned invalid JSON."))
                    return
                if not isinstance(message, dict):
                    self._set_fatal(AcpProcessError("OpenCode ACP returned an unexpected message shape."))
                    return
                await self._handle_message(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._set_fatal(
                exc if isinstance(exc, AcpError) else AcpProcessError(
                    f"OpenCode ACP reader failed: {redact_text(str(exc))[:300]}"
                )
            )

    def _merge_tool_call(self, update: dict[str, Any]) -> dict[str, Any]:
        tool_id = update.get("toolCallId") or update.get("tool_call_id")
        merged: dict[str, Any] = {}
        if isinstance(tool_id, str):
            merged = dict(self.tool_calls.get(tool_id, {}))
        merged.update(update)
        if isinstance(tool_id, str):
            self.tool_calls[tool_id] = merged
            if len(self.tool_calls) > 200:
                oldest = next(iter(self.tool_calls))
                self.tool_calls.pop(oldest, None)
        return merged

    async def _handle_message(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if isinstance(method, str):
            request_id = message.get("id")
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            if request_id is None:
                if method == "session/update":
                    update = params.get("update")
                    if isinstance(update, dict):
                        update_type = update.get("sessionUpdate") or update.get("session_update")
                        if update_type in {"tool_call", "tool_call_update"}:
                            self._merge_tool_call(update)
                        if self._on_update is not None:
                            result = self._on_update(update)
                            if inspect.isawaitable(result):
                                await result
                return
            if method == "session/request_permission":
                await self._handle_permission_request(request_id, params)
                return
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32601,
                        "message": "Client does not implement this ACP request.",
                    },
                }
            )
            return

        if "id" not in message:
            return
        future = self._pending.pop(message.get("id"), None)
        if future is None or future.done():
            return
        error = message.get("error")
        if error is not None:
            if isinstance(error, dict):
                future.set_exception(
                    AcpRpcError(
                        error.get("code", "error"),
                        str(error.get("message") or "Unknown OpenCode ACP error"),
                        error.get("data"),
                    )
                )
            else:
                future.set_exception(AcpRpcError("error", str(error)))
            return
        result = message.get("result")
        future.set_result(result if isinstance(result, dict) else {})

    async def _handle_permission_request(
        self, request_id: Any, params: dict[str, Any]
    ) -> None:
        tool_call = params.get("toolCall") or params.get("tool_call")
        if not isinstance(tool_call, dict):
            tool_call = {}
        tool_id = tool_call.get("toolCallId") or tool_call.get("tool_call_id")
        merged = dict(self.tool_calls.get(tool_id, {})) if isinstance(tool_id, str) else {}
        merged.update(tool_call)
        options = params.get("options") if isinstance(params.get("options"), list) else []
        clean_options = [item for item in options if isinstance(item, dict)]
        outcome: dict[str, Any] = {"outcome": "cancelled"}
        try:
            if self._on_permission is not None:
                result = self._on_permission(merged, clean_options)
                if inspect.isawaitable(result):
                    result = await result
                if isinstance(result, dict) and isinstance(result.get("outcome"), str):
                    outcome = result
        except Exception:
            logger.warning("OpenCode ACP permission handler failed closed.", exc_info=True)
            outcome = {"outcome": "cancelled"}
        await self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"outcome": outcome},
            }
        )

    async def _send(self, message: dict[str, Any]) -> None:
        process = self.process
        if process is None or process.stdin is None or self._closed:
            raise AcpProcessError("OpenCode ACP stdin is not available.")
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        if len(data) > MAX_MESSAGE_BYTES:
            raise AcpProcessError("Outgoing OpenCode ACP message exceeded the 8 MB limit.")
        async with self._write_lock:
            try:
                process.stdin.write(data)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, RuntimeError, OSError) as exc:
                raise AcpProcessError(
                    "OpenCode ACP stdin closed unexpectedly." + self._stderr_hint()
                ) from exc

    async def request(
        self, method: str, params: dict[str, Any], *, timeout: float = 30.0
    ) -> dict[str, Any]:
        if self._fatal_error is not None:
            raise self._fatal_error
        request_id = self._next_id
        self._next_id += 1
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            )
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise AcpTimeoutError(
                f"OpenCode ACP did not respond to {method} within {int(timeout)}s."
            ) from exc
        finally:
            self._pending.pop(request_id, None)

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        if self._fatal_error is not None:
            raise self._fatal_error
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def initialize(self) -> dict[str, Any]:
        result = await self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "nexus-ide", "version": "0.1.0"},
            },
            timeout=30.0,
        )
        version = result.get("protocolVersion")
        if version is not None and str(version) != str(PROTOCOL_VERSION):
            raise AcpProcessError(f"Unsupported OpenCode ACP protocol version: {version}")
        return result

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        process = self.process
        if process is None:
            return
        self._set_fatal(AcpProcessError("OpenCode ACP session closed."))
        with contextlib.suppress(BrokenPipeError, OSError, RuntimeError):
            if process.stdin is not None:
                process.stdin.close()
        try:
            await terminate_process(process)
        finally:
            for task in (self._reader_task, self._stderr_task):
                if task is not None:
                    task.cancel()
            for task in (self._reader_task, self._stderr_task):
                if task is not None:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
            self.process = None

    @property
    def stderr_tail(self) -> str:
        return redact_text(self._stderr_tail.strip())[-MAX_STDERR_TAIL_CHARS:]
