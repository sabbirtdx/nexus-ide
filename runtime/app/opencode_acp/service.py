"""OpenCode ACP sessions: approval binding, isolation, events, and proposals."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.approvals.service import ApprovalError, consume_approval, get_approval
from app.core.audit import record_audit
from app.core.utils import json_dumps, new_id, redact_text, truncate, utc_now
from app.database.connection import get_connection
from app.opencode_acp.client import (
    PROTOCOL_VERSION,
    AcpClient,
    AcpError,
    AcpRpcError,
    AcpTimeoutError,
    current_model_from_session_new,
    find_opencode_binary,
    probe_version,
)
from app.opencode_acp.isolation import (
    PreparedWorkspace,
    OpenCodeWorkspaceError,
    batch_changes,
    cleanup_all_session_dirs,
    cleanup_session_dir,
    collect_changes,
    diagnostics_root,
    prepare_workspace,
    verify_unchanged,
)
from app.projects.service import ProjectNotFoundError, get_project
from app.proposals.service import ProposalError, create_proposal
from app.security.service import is_global_stop
from app.workspace.service import WorkspaceConflictError

logger = logging.getLogger(__name__)

ROLE = "opencode"
PROVIDER_ID = "opencode-acp"
APPROVAL_KIND = "paid_usage"
MAX_ACTIVE_SESSIONS = 2
MAX_PROMPT_CHARS = 12_000
DEFAULT_TIMEOUT_SECONDS = 300
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 900
MAX_EVENTS = 500
MAX_ANSWER_CHARS = 120_000
MAX_EVENT_TEXT_CHARS = 16_000
MAX_TOOL_CALLS_SHOWN = 50
MAX_KEPT_SESSIONS = 50
INITIALIZE_TIMEOUT_SECONDS = 45.0
MINIMIZE_CONFLICT_NOTE = (
    "Project files changed while OpenCode was running, so no proposal was created for conflicting changes."
)
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
ACTIVE_STATUSES = {"starting", "running", "finalizing"}


class OpenCodeError(Exception):
    """Base error for OpenCode ACP session operations."""


class OpenCodeValidationError(OpenCodeError):
    """Raised for invalid input, global stop, or blocked host state."""


class OpenCodeApprovalRequiredError(OpenCodeError):
    """Raised when a session lacks a matching single-use paid_usage approval."""


class OpenCodeNotFoundError(OpenCodeError):
    """Raised when a project or session does not exist for this user."""


class OpenCodeLimitError(OpenCodeError):
    """Raised when too many OpenCode sessions are active."""


class OpenCodeUnavailableError(OpenCodeError):
    """Raised when the OpenCode executable is not available."""


@dataclass
class OpenCodeSession:
    id: str
    agent_run_id: str
    project_id: str
    approval_id: str
    prompt_sha256: str
    timeout_seconds: int
    workspace: PreparedWorkspace
    created_at: str
    started_at: str
    started_monotonic: float
    status: str = "starting"
    final_status: str = ""
    error: str = ""
    notice: str = ""
    cancel_reason: str = ""
    cancel_requested: bool = False
    answer_parts: list[str] = field(default_factory=list)
    answer_chars: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    next_event_id: int = 1
    dropped_events: int = 0
    tool_calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    model: str = "opencode-configured"
    protocol_version: int | None = None
    agent_name: str = "OpenCode"
    agent_version: str = ""
    acp_session_id: str = ""
    stop_reason: str = ""
    usage: dict[str, int | float] = field(default_factory=dict)
    finished_at: str | None = None
    finalized: bool = False
    client: AcpClient | None = field(default=None, repr=False)
    task: asyncio.Task[Any] | None = field(default=None, repr=False)
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    finalize_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def answer(self) -> str:
        return "".join(self.answer_parts)

    async def append_event(self, event_type: str, **fields: Any) -> dict[str, Any]:
        async with self.cond:
            event: dict[str, Any] = {
                "id": self.next_event_id,
                "type": event_type,
                "created_at": utc_now(),
            }
            event.update(fields)
            self.next_event_id += 1
            self.events.append(event)
            if len(self.events) > MAX_EVENTS:
                dropped = len(self.events) - MAX_EVENTS
                del self.events[:dropped]
                self.dropped_events += dropped
            self.cond.notify_all()
            return event

    async def append_answer(self, text: str) -> None:
        if not text:
            return
        room = MAX_ANSWER_CHARS - self.answer_chars
        if room > 0:
            piece = text[:room]
            self.answer_parts.append(piece)
            self.answer_chars += len(piece)
        event_text = text[:MAX_EVENT_TEXT_CHARS]
        await self.append_event(
            "message",
            text=event_text,
            truncated=len(text) > len(event_text),
        )

    async def wait_events(
        self, after_id: int, timeout: float
    ) -> tuple[list[dict[str, Any]], int, bool, int]:
        async with self.cond:
            events = [event for event in self.events if int(event["id"]) > after_id]
            if events or not self.active:
                return events, self.next_event_id - 1, self.active, self.dropped_events
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.cond.wait(), timeout=timeout)
            events = [event for event in self.events if int(event["id"]) > after_id]
            return events, self.next_event_id - 1, self.active, self.dropped_events

    def summary(
        self, *, include_events: bool = False, after_id: int = 0
    ) -> dict[str, Any]:
        events = (
            [event for event in self.events if int(event["id"]) > after_id]
            if include_events
            else []
        )
        tool_calls = [
            {
                "toolCallId": tool_id,
                "title": record.get("title", ""),
                "kind": record.get("kind", ""),
                "status": record.get("status", ""),
                "paths": record.get("paths", []),
            }
            for tool_id, record in list(self.tool_calls.items())[:MAX_TOOL_CALLS_SHOWN]
        ]
        return {
            "id": self.id,
            "agent_run_id": self.agent_run_id,
            "project_id": self.project_id,
            "approval_id": self.approval_id,
            "status": self.status,
            "active": self.active,
            "model": self.model,
            "provider_id": PROVIDER_ID,
            "answer": self.answer,
            "stop_reason": self.stop_reason,
            "notice": self.notice,
            "error": self.error,
            "cancel_reason": self.cancel_reason,
            "proposals": self.proposals,
            "conflicts": self.conflicts[:100],
            "skipped": self.skipped[:200],
            "tool_calls": tool_calls,
            "protocol_version": self.protocol_version,
            "agent_name": self.agent_name,
            "agent_version": self.agent_version,
            "timeout_seconds": self.timeout_seconds,
            "usage": self.usage,
            "isolated_workspace_copy": True,
            "last_event_id": self.next_event_id - 1,
            "events": events,
            "events_truncated": self.dropped_events > 0,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "finalized": self.finalized,
        }


_sessions: dict[str, OpenCodeSession] = {}


def _clean_prompt(prompt: str) -> str:
    clean = prompt.strip()
    if not clean:
        raise OpenCodeValidationError("Describe what OpenCode should do.")
    if len(clean) > MAX_PROMPT_CHARS:
        raise OpenCodeValidationError(
            f"OpenCode prompts must be {MAX_PROMPT_CHARS} characters or fewer."
        )
    return clean


def _require_project(project_id: str) -> dict[str, Any]:
    try:
        return get_project(project_id)
    except ProjectNotFoundError as exc:
        raise OpenCodeNotFoundError("Project not found.") from exc


def _project_visible(project_id: str) -> bool:
    try:
        get_project(project_id)
        return True
    except ProjectNotFoundError:
        return False


def _prompt_hash(clean_prompt: str) -> str:
    return hashlib.sha256(clean_prompt.encode("utf-8")).hexdigest()


def _approval_payload(project_id: str, clean_prompt: str) -> dict[str, Any]:
    return {
        "provider_id": PROVIDER_ID,
        "model": "opencode-configured",
        "task_type": "opencode_session",
        "project_id": project_id,
        "prompt_sha256": _prompt_hash(clean_prompt),
        "pricing": {"prompt_per_million_usd": None, "completion_per_million_usd": None},
    }


def _approval_reason() -> str:
    return (
        "Allow one OpenCode ACP session using your configured OpenCode model/provider. "
        "OpenCode pricing cannot be verified by NEXUS, so the session may incur third-party charges."
    )


def approval_requirements(project_id: str, prompt: str) -> dict[str, Any]:
    project = _require_project(project_id)
    clean = _clean_prompt(prompt)
    return {
        "kind": APPROVAL_KIND,
        "subject_id": project_id,
        "payload": _approval_payload(project_id, clean),
        "reason": _approval_reason(),
        "project_id": project_id,
        "project_name": project["name"],
        "disclosures": [
            "OpenCode uses its own configured provider/model; NEXUS cannot verify its pricing, so treat this as potentially paid usage.",
            "File edits happen in a disposable isolated copy. Nothing is written to the project until you review and approve a NEXUS proposal.",
            "OpenCode shell, network fetch/search, external-directory, task, question, and skill actions are denied by config and permission policy.",
            "One approval is consumed by one session. A new session requires a new approval.",
        ],
    }


def _description(value: Any, limit: int = 300) -> str:
    return truncate(redact_text(str(value or "")), limit).strip()


def _sanitize_auth_methods(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    methods: list[dict[str, str]] = []
    for item in raw[:10]:
        if isinstance(item, dict):
            method_id = _description(item.get("id"), 100)
            if not method_id:
                continue
            entry: dict[str, str] = {"id": method_id}
            for key in ("name", "description"):
                value = _description(item.get(key), 240)
                if value:
                    entry[key] = value
            methods.append(entry)
        elif isinstance(item, str) and item.strip():
            methods.append({"id": _description(item, 100)})
    return methods


def _auth_methods_from_error(error: AcpRpcError) -> list[dict[str, str]]:
    data = error.data
    if isinstance(data, dict):
        for key in ("authMethods", "auth_methods", "methods"):
            methods = _sanitize_auth_methods(data.get(key))
            if methods:
                return methods
    return []


def _is_auth_required(error: AcpRpcError) -> bool:
    if str(error.code) == "-32000":
        return True
    return "auth" in error.message.casefold()


async def get_status() -> dict[str, Any]:
    binary, reason = find_opencode_binary()
    version: str | None = None
    version_error = ""
    if binary:
        version, version_error = await probe_version(binary)
    available = binary is not None
    detail = reason or version_error
    return {
        "available": available,
        "supported": available,
        "executable": binary,
        "version": version,
        "reason": detail,
        "status": "available" if available and version else ("warning" if available else "unavailable"),
        "protocol_version": PROTOCOL_VERSION,
        "approval_required": True,
        "approval_kind": APPROVAL_KIND,
        "active_sessions": sum(1 for session in _sessions.values() if session.active),
        "max_active_sessions": MAX_ACTIVE_SESSIONS,
        "max_prompt_chars": MAX_PROMPT_CHARS,
        "timeout_seconds": {
            "default": DEFAULT_TIMEOUT_SECONDS,
            "min": MIN_TIMEOUT_SECONDS,
            "max": MAX_TIMEOUT_SECONDS,
        },
        "capabilities": {
            "diagnostics": True,
            "bounded_sessions": True,
            "streaming_updates": True,
            "cancellation": True,
            "timeouts": True,
            "isolated_workspace_copy": True,
            "proposal_mapping": True,
            "file_write_execution": False,
            "host_shell_execution": False,
            "network_tools": False,
            "auth_terminal": False,
            "model_selection": False,
        },
        "policy": {
            "workspace": "Disposable private copy excluding symlinks, .git, dependency/cache dirs, .env*, and OpenCode config files.",
            "files": "File edits inside the copy become reviewable proposals; proposal_apply approval is still required.",
            "shell": "OpenCode bash and other non-edit permission requests are denied. Use NEXUS sandboxed terminal separately.",
            "paid": "Every session consumes a single-use paid_usage approval bound to project, prompt hash, and unknown-pricing disclosure.",
        },
        "limitations": [
            "OpenCode uses its own configured model/provider and authentication; run `opencode auth login` manually if diagnostics report authentication is required.",
            "Live model execution and authentication completion are not assumed; an actual approved session must finish before claiming live verification.",
            "Large/binary files are excluded from copy/diff, and changes beyond 100 files are not proposed.",
            "Files edited during a session are returned as pending proposals, not applied automatically.",
            "Global emergency stop cancels active OpenCode ACP sessions and blocks new ones until resumed.",
        ],
    }


async def diagnose() -> dict[str, Any]:
    checked_at = utc_now()
    binary, reason = find_opencode_binary()
    if binary is None:
        return {
            "ok": False,
            "available": False,
            "checked_at": checked_at,
            "reason": reason,
            "error": reason,
            "protocol_ok": False,
            "auth_status": "unknown",
            "auth_required": False,
            "auth_methods": [],
            "limitations": [
                "OpenCode was not started. Install it or set NEXUS_OPENCODE_BIN, then retry."
            ],
        }
    version, version_error = await probe_version(binary)
    if not version:
        return {
            "ok": False,
            "available": True,
            "executable": binary,
            "version": None,
            "checked_at": checked_at,
            "reason": version_error,
            "error": version_error,
            "protocol_ok": False,
            "auth_status": "unknown",
            "auth_required": False,
            "auth_methods": [],
        }

    diag_dir = diagnostics_root() / new_id()
    try:
        diag_dir.mkdir(mode=0o700)
        if os.name != "nt":
            os.chmod(diag_dir, 0o700)
    except OSError as exc:
        return {
            "ok": False,
            "available": True,
            "executable": binary,
            "version": version,
            "checked_at": checked_at,
            "reason": f"Could not create a diagnostic directory: {exc}",
            "error": f"Could not create a diagnostic directory: {exc}",
            "protocol_ok": False,
            "auth_status": "unknown",
            "auth_required": False,
            "auth_methods": [],
        }

    client = AcpClient()
    result: dict[str, Any] = {
        "ok": False,
        "available": True,
        "executable": binary,
        "version": version,
        "checked_at": checked_at,
        "protocol_ok": False,
        "protocol_version": None,
        "agent_name": "",
        "agent_version": "",
        "auth_status": "unknown",
        "auth_required": False,
        "auth_methods": [],
        "session_created": False,
        "model": None,
        "error": "",
    }
    try:
        await client.start(binary, diag_dir)
        init = await client.initialize()
        result["protocol_ok"] = True
        result["protocol_version"] = init.get("protocolVersion")
        agent_info = init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else {}
        result["agent_name"] = _description(agent_info.get("name"), 120)
        result["agent_version"] = _description(agent_info.get("version"), 80)
        methods = _sanitize_auth_methods(init.get("authMethods"))
        result["auth_methods"] = methods
        try:
            created = await client.request(
                "session/new",
                {"cwd": str(diag_dir), "mcpServers": []},
                timeout=INITIALIZE_TIMEOUT_SECONDS,
            )
            result["session_created"] = True
            result["auth_status"] = "ready"
            result["model"] = current_model_from_session_new(created)
            result["ok"] = True
            result["summary"] = (
                "OpenCode ACP initialized and accepted an empty session. "
                "This verifies the executable, protocol, and configured model selection; "
                "it does not call the model or prove live generation."
            )
        except AcpRpcError as exc:
            if _is_auth_required(exc):
                result["auth_status"] = "required"
                result["auth_required"] = True
                error_methods = _auth_methods_from_error(exc)
                if error_methods:
                    result["auth_methods"] = error_methods
                result["error"] = (
                    "OpenCode authentication is required. Run `opencode auth login` manually "
                    "in a terminal, then run diagnostics again."
                )
            else:
                result["auth_status"] = "unknown"
                result["error"] = _description(str(exc), 500)
        except AcpTimeoutError as exc:
            result["error"] = _description(str(exc), 500)
    except AcpRpcError as exc:
        if _is_auth_required(exc):
            result["auth_required"] = True
            result["auth_status"] = "required"
            result["error"] = (
                "OpenCode requires authentication. Run `opencode auth login` manually, then retry diagnostics."
            )
        else:
            result["error"] = _description(str(exc), 500)
    except AcpError as exc:
        result["error"] = _description(str(exc), 500)
    except Exception as exc:
        logger.exception("OpenCode ACP diagnostic failed unexpectedly.")
        result["error"] = _description(f"Unexpected diagnostic error: {exc}", 500)
    finally:
        with contextlib.suppress(Exception):
            await client.close()
        with contextlib.suppress(Exception):
            shutil.rmtree(diag_dir, ignore_errors=True)
    return result


def _verify_approval_preflight(approval_id: str | None, project_id: str, payload: dict[str, Any]) -> None:
    if not approval_id:
        raise OpenCodeApprovalRequiredError(
            "A single-use paid_usage approval is required for an OpenCode ACP session. "
            "Request and approve one first."
        )
    approval = get_approval(approval_id)
    if approval is None:
        raise OpenCodeApprovalRequiredError("Approval request was not found.")
    if approval["kind"] != APPROVAL_KIND or approval["subject_id"] != project_id:
        raise OpenCodeApprovalRequiredError(
            "Approval request does not match this OpenCode session's kind or project."
        )
    if approval["status"] == "pending":
        raise OpenCodeApprovalRequiredError(
            "Approval request is pending; approve it before starting the OpenCode session."
        )
    if approval["status"] != "approved":
        raise OpenCodeApprovalRequiredError(
            f"Approval request is {approval['status']}; an approved request is required."
        )
    if json_dumps(approval["payload"]) != json_dumps(payload):
        raise OpenCodeApprovalRequiredError(
            "Approval request payload no longer matches this project, prompt, and OpenCode pricing disclosure."
        )


def _session_tool_summary(session: OpenCodeSession) -> list[dict[str, Any]]:
    return [
        {
            "toolCallId": tool_id,
            "title": record.get("title", ""),
            "kind": record.get("kind", ""),
            "status": record.get("status", ""),
        }
        for tool_id, record in list(session.tool_calls.items())[:MAX_TOOL_CALLS_SHOWN]
    ]


def _safe_usage(raw: Any) -> dict[str, int | float]:
    if not isinstance(raw, dict):
        return {}
    result: dict[str, int | float] = {}
    for key, value in list(raw.items())[:25]:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            result[str(key)[:80]] = value
    return result


def _safe_label(session: OpenCodeSession, value: Any, limit: int = 240) -> str:
    text = str(value or "")
    for prefix, replacement in (
        (str(session.workspace.workspace_dir), "<workspace>"),
        (str(session.workspace.session_dir), "<session>"),
    ):
        if prefix:
            text = text.replace(prefix, replacement)
    return truncate(redact_text(text), limit).strip()


def _display_path(session: OpenCodeSession, raw: str) -> str:
    value = _safe_label(session, raw, 240)
    try:
        root = session.workspace.workspace_dir.resolve()
        candidate = Path(raw)
        if candidate.is_absolute():
            try:
                relative = candidate.resolve(strict=False).relative_to(root)
                return relative.as_posix() or "."
            except ValueError:
                return "<outside isolated workspace>"
    except (OSError, RuntimeError, ValueError):
        return "<invalid path>"
    return value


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


async def _handle_update(session: OpenCodeSession, update: dict[str, Any]) -> None:
    update_type = str(update.get("sessionUpdate") or update.get("session_update") or "")
    if update_type == "agent_message_chunk":
        text = _content_text(update.get("content"))
        if text:
            await session.append_answer(text)
        return
    if update_type == "agent_thought_chunk":
        text = _content_text(update.get("content"))
        if text:
            await session.append_event("thought", text=truncate(redact_text(text), 4000))
        return
    if update_type in {"tool_call", "tool_call_update"}:
        tool_id = str(update.get("toolCallId") or update.get("tool_call_id") or "")
        if not tool_id:
            return
        record = session.tool_calls.setdefault(tool_id, {"toolCallId": tool_id})
        for key in ("title", "kind", "status"):
            value = update.get(key)
            if isinstance(value, str) and value.strip():
                limit = 240 if key == "title" else 80
                record[key] = _safe_label(session, value, limit)
        locations = update.get("locations")
        if isinstance(locations, list):
            paths: list[str] = []
            for location in locations[:50]:
                if isinstance(location, dict) and isinstance(location.get("path"), str):
                    paths.append(_display_path(session, location["path"]))
            if paths:
                record["paths"] = sorted(set(paths))[:50]
        await session.append_event(
            "tool_call",
            toolCallId=tool_id,
            title=record.get("title", ""),
            kind=record.get("kind", ""),
            status=record.get("status", ""),
            paths=record.get("paths", []),
        )
        return
    if update_type == "plan":
        entries = update.get("entries")
        if isinstance(entries, list):
            await session.append_event("plan", entry_count=len(entries))
        return
    if update_type == "session_info_update":
        title = update.get("title")
        if isinstance(title, str) and title.strip():
            await session.append_event("session_info", title=_safe_label(session, title, 200))


def _collect_tool_paths(tool: dict[str, Any]) -> list[str]:
    paths: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip() and value not in paths:
            paths.append(value.strip())

    locations = tool.get("locations")
    if isinstance(locations, list):
        for location in locations[:50]:
            if isinstance(location, dict):
                add(location.get("path"))
    content = tool.get("content")
    if isinstance(content, list):
        for item in content[:50]:
            if isinstance(item, dict):
                add(item.get("path"))
    raw = tool.get("rawInput")
    if isinstance(raw, dict):
        for key in (
            "path",
            "filePath",
            "file_path",
            "filename",
            "target",
            "destination",
            "source",
            "sourcePath",
            "source_path",
            "oldPath",
            "newPath",
        ):
            value = raw.get(key)
            if isinstance(value, str):
                add(value)
            elif isinstance(value, list):
                for item in value[:20]:
                    if isinstance(item, str):
                        add(item)
    return paths[:50]


def _path_inside_workspace(workspace_root: Path, raw: str) -> bool:
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        root = workspace_root.resolve()
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False
    if resolved == root:
        return False
    try:
        resolved.relative_to(root)
        return True
    except ValueError:
        return False


def _select_option_id(options: list[dict[str, Any]], desired_kind: str) -> str | None:
    for option in options:
        if option.get("kind") != desired_kind:
            continue
        option_id = option.get("optionId") or option.get("option_id")
        if isinstance(option_id, str) and option_id.strip():
            return option_id
    return None


async def _decide_permission(
    session: OpenCodeSession, tool: dict[str, Any], options: list[dict[str, Any]]
) -> dict[str, Any]:
    kind = str(tool.get("kind") or "").strip().lower()
    tool_id = str(tool.get("toolCallId") or tool.get("tool_call_id") or "")
    title = _safe_label(session, tool.get("title") or kind or "file change", 240)
    paths = _collect_tool_paths(tool)
    allowed = False
    reason = ""
    if kind not in {"edit", "delete", "move"}:
        reason = f"Tool kind '{kind or 'unknown'}' is not permitted through OpenCode ACP."
    elif not paths:
        reason = "No verifiable workspace path was supplied for the file change."
    else:
        outside = [path for path in paths if not _path_inside_workspace(session.workspace.workspace_dir, path)]
        if outside:
            reason = "Requested path is outside the disposable isolated workspace copy."
        else:
            allowed = True
            reason = "File change is confined to the disposable isolated workspace copy."

    outcome: dict[str, Any]
    applied = False
    if allowed:
        option_id = _select_option_id(options, "allow_once")
        if option_id is None:
            outcome = {"outcome": "cancelled"}
            reason = "OpenCode did not offer a one-time allow option; request was cancelled."
        else:
            outcome = {"outcome": "selected", "optionId": option_id}
            applied = True
    else:
        option_id = _select_option_id(options, "reject_once")
        if option_id is None:
            outcome = {"outcome": "cancelled"}
        else:
            outcome = {"outcome": "selected", "optionId": option_id}

    await session.append_event(
        "permission",
        toolCallId=tool_id,
        title=title,
        kind=kind,
        decision="allowed" if applied else "denied",
        reason=reason,
        paths=[_display_path(session, path) for path in paths[:20]],
    )
    return outcome


def _proposal_title(clean_prompt: str) -> str:
    first = next((line.strip() for line in clean_prompt.splitlines() if line.strip()), clean_prompt)
    cleaned = " ".join(first.split())
    return truncate(f"OpenCode: {cleaned}", 140)


def _update_agent_run_model(agent_run_id: str, model: str) -> None:
    with contextlib.suppress(Exception):
        with get_connection() as connection:
            connection.execute(
                "UPDATE agent_runs SET model = ? WHERE id = ?",
                (model, agent_run_id),
            )


def _insert_agent_run(session: OpenCodeSession) -> None:
    _require_project(session.project_id)
    contract = {
        "source": "opencode_acp",
        "project_id": session.project_id,
        "session_id": session.id,
        "prompt_sha256": session.prompt_sha256,
        "approval_id": session.approval_id,
        "timeout_seconds": session.timeout_seconds,
        "isolation": {
            "mode": "disposable_copy",
            "copy_created": True,
            "shell_access": "denied",
            "network_tools": "denied",
            "external_directory": "denied",
            "proposal_required_for_project_changes": True,
        },
        "pricing_disclosure": (
            "OpenCode uses its own configured model/provider; NEXUS cannot verify pricing."
        ),
    }
    output = {
        "session_id": session.id,
        "project_id": session.project_id,
        "summary": "OpenCode ACP session is running in an isolated workspace copy.",
        "model": session.model,
        "status": "starting",
    }
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO agent_runs (
                id, run_id, task_id, workflow_run_id, project_id, role, provider_id, model,
                status, contract_json, output_json, error, created_at, started_at, finished_at
            ) VALUES (?, NULL, NULL, NULL, ?, ?, ?, ?, 'running', ?, ?, '', ?, ?, NULL)
            """,
            (
                session.agent_run_id,
                session.project_id,
                ROLE,
                PROVIDER_ID,
                session.model,
                json_dumps(contract),
                json_dumps(output),
                session.started_at,
                session.started_at,
            ),
        )
        record_audit(
            connection,
            "opencode.session.start",
            session.agent_run_id,
            f"project={session.project_id} session={session.id} approval={session.approval_id} provider={PROVIDER_ID}",
        )


def _finish_agent_run(session: OpenCodeSession, final_status: str) -> None:
    final_status = final_status if final_status in TERMINAL_STATUSES else "failed"
    error = ""
    if final_status == "failed":
        error = session.error or "OpenCode ACP session failed."
    elif final_status == "cancelled":
        error = session.cancel_reason or "OpenCode ACP session cancelled."
    summary = ""
    if final_status == "completed":
        if session.proposals:
            total_changes = sum(int(item.get("change_count", 0)) for item in session.proposals)
            summary = (
                f"OpenCode proposed {total_changes} change(s) across "
                f"{len(session.proposals)} reviewable proposal(s)."
            )
        elif session.conflicts:
            summary = "OpenCode finished, but conflicting project changes prevented a proposal."
        elif session.stop_reason.casefold() == "cancelled":
            summary = "OpenCode reported the session was cancelled; no changes were proposed."
        else:
            summary = "OpenCode completed without proposing file changes."
    elif final_status == "cancelled":
        summary = "OpenCode session cancelled. No project changes were applied."
    else:
        summary = f"OpenCode session failed: {error}"
    output = {
        "session_id": session.id,
        "project_id": session.project_id,
        "summary": summary,
        "status": final_status,
        "model": session.model,
        "answer": truncate(redact_text(session.answer), 12_000),
        "stop_reason": session.stop_reason,
        "usage": session.usage,
        "tool_calls": _session_tool_summary(session),
        "proposals": session.proposals,
        "conflicts": session.conflicts,
        "skipped": session.skipped[:100],
        "notice": session.notice,
        "prompt_sha256": session.prompt_sha256,
        "isolated_workspace_copy": True,
        "permission_model": {
            "shell": "denied",
            "network": "denied",
            "external_directory": "denied",
            "file_edits": "isolated_copy_only",
        },
    }
    now = session.finished_at or utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE agent_runs
            SET status = ?, model = ?, output_json = ?, error = ?, finished_at = ?
            WHERE id = ?
            """,
            (
                final_status,
                session.model,
                json_dumps(output),
                truncate(redact_text(error), 2000),
                now,
                session.agent_run_id,
            ),
        )
        record_audit(
            connection,
            f"opencode.session.{final_status}",
            session.agent_run_id,
            f"project={session.project_id} session={session.id} proposals={len(session.proposals)} conflicts={len(session.conflicts)} skipped={len(session.skipped)}",
        )


async def _finalize_session(session: OpenCodeSession) -> None:
    async with session.finalize_lock:
        if session.finalized:
            return
        final_status = session.final_status if session.final_status in TERMINAL_STATUSES else "failed"
        if final_status == "failed" and not session.error:
            session.error = "OpenCode ACP session ended unexpectedly."
        session.final_status = final_status
        client = session.client
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
            session.client = None
        with contextlib.suppress(Exception):
            await asyncio.to_thread(cleanup_session_dir, session.workspace.session_dir)
        session.finished_at = utc_now()
        try:
            _finish_agent_run(session, final_status)
        except Exception:
            logger.exception("Could not persist OpenCode session %s result.", session.id)
            if final_status == "completed":
                final_status = "failed"
                session.final_status = final_status
                session.error = "OpenCode finished, but NEXUS could not persist the session result."
        with contextlib.suppress(Exception):
            await session.append_event(
                "finished",
                status=final_status,
                error=session.error if final_status == "failed" else "",
                notice=session.notice,
                cancel_reason=session.cancel_reason if final_status == "cancelled" else "",
            )
        async with session.cond:
            session.status = final_status
            session.finalized = True
            session.cond.notify_all()


async def _run_session(session: OpenCodeSession, clean_prompt: str) -> None:
    client = AcpClient(
        on_update=lambda update: _handle_update(session, update),
        on_permission=lambda tool, options: _decide_permission(session, tool, options),
    )
    session.client = client
    try:
        binary, reason = find_opencode_binary()
        if binary is None:
            raise OpenCodeUnavailableError(reason)
        await client.start(binary, session.workspace.workspace_dir)
        session.status = "running"
        await session.append_event("status", status="running", message="OpenCode ACP process started.")

        init = await client.initialize()
        version = init.get("protocolVersion")
        session.protocol_version = int(version) if isinstance(version, (int, str)) and str(version).isdigit() else None
        agent_info = init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else {}
        session.agent_name = _description(agent_info.get("name"), 120) or "OpenCode"
        session.agent_version = _description(agent_info.get("version"), 80)

        created = await client.request(
            "session/new",
            {"cwd": str(session.workspace.workspace_dir), "mcpServers": []},
            timeout=INITIALIZE_TIMEOUT_SECONDS,
        )
        acp_session_id = created.get("sessionId") or created.get("session_id")
        if not isinstance(acp_session_id, str) or not acp_session_id.strip():
            raise AcpError("OpenCode ACP did not return a session id.")
        session.acp_session_id = acp_session_id.strip()
        session.model = current_model_from_session_new(created)
        _update_agent_run_model(session.agent_run_id, session.model)
        await session.append_event(
            "session_ready",
            model=session.model,
            protocol_version=session.protocol_version,
            agent_name=session.agent_name,
            agent_version=session.agent_version,
        )

        prompt_response = await client.request(
            "session/prompt",
            {
                "sessionId": session.acp_session_id,
                "prompt": [{"type": "text", "text": clean_prompt}],
            },
            timeout=float(session.timeout_seconds),
        )
        stop_reason = prompt_response.get("stopReason") or prompt_response.get("stop_reason") or ""
        session.stop_reason = _description(stop_reason, 80)
        session.usage = _safe_usage(prompt_response.get("usage"))
        if session.cancel_requested:
            raise asyncio.CancelledError
        if session.stop_reason.casefold() == "cancelled":
            session.cancel_reason = "OpenCode reported that the session was cancelled."
            session.final_status = "cancelled"
            return

        session.status = "finalizing"
        await session.append_event("status", status="finalizing", message="Collecting isolated workspace changes.")
        if session.cancel_requested:
            raise asyncio.CancelledError
        changes, skipped = await asyncio.to_thread(collect_changes, session.workspace)
        session.skipped = skipped
        if changes:
            conflicts = await asyncio.to_thread(
                verify_unchanged, session.project_id, session.workspace, changes
            )
            if conflicts:
                session.conflicts = conflicts
                session.notice = MINIMIZE_CONFLICT_NOTE
            else:
                title = _proposal_title(clean_prompt)
                for batch in batch_changes(changes):
                    if session.cancel_requested:
                        raise asyncio.CancelledError
                    expected = {
                        change["path"]: session.workspace.base_hashes.get(change["path"])
                        for change in batch
                    }
                    summary = (
                        f"OpenCode ACP session {session.id} (model {session.model}) "
                        f"changed {len(batch)} file(s) in a disposable isolated workspace copy. "
                        "Review the diff and apply only with an explicit NEXUS proposal approval."
                    )
                    try:
                        proposal = await asyncio.to_thread(
                            create_proposal,
                            session.project_id,
                            title,
                            batch,
                            summary=summary,
                            expected_base_sha=expected,
                        )
                    except WorkspaceConflictError as exc:
                        session.conflicts.append({"path": "*", "reason": str(exc)[:300]})
                        session.notice = MINIMIZE_CONFLICT_NOTE
                        break
                    except ProposalError as exc:
                        raise OpenCodeError(f"Could not create a proposal from OpenCode changes: {exc}") from exc
                    session.proposals.append(
                        {
                            "id": proposal["id"],
                            "title": proposal["title"],
                            "change_count": len(batch),
                            "paths": [change["path"] for change in batch],
                        }
                    )
                if skipped and not session.notice:
                    session.notice = (
                        f"{len(skipped)} changed file(s) were skipped because they are binary, too large, or excluded."
                    )
        elif skipped:
            session.notice = (
                f"{len(skipped)} file(s) were skipped during copy/diff because they are binary, too large, or excluded."
            )
        if session.cancel_requested:
            raise asyncio.CancelledError
        session.final_status = "completed"
    except asyncio.CancelledError:
        session.final_status = "cancelled"
        session.cancel_reason = session.cancel_reason or "OpenCode ACP session cancelled."
    except AcpTimeoutError as exc:
        session.final_status = "failed"
        session.error = redact_text(str(exc))[:600]
        if session.acp_session_id:
            with contextlib.suppress(Exception):
                await client.notify("session/cancel", {"sessionId": session.acp_session_id})
    except OpenCodeError as exc:
        session.final_status = "failed"
        session.error = redact_text(str(exc))[:600]
    except (OpenCodeWorkspaceError,) as exc:
        session.final_status = "failed"
        session.error = redact_text(str(exc))[:600]
    except AcpError as exc:
        session.final_status = "failed"
        session.error = redact_text(str(exc))[:600]
    except Exception as exc:
        logger.exception("OpenCode ACP session %s failed unexpectedly.", session.id)
        session.final_status = "failed"
        session.error = redact_text(f"Unexpected OpenCode session error: {type(exc).__name__}")[:600]
    finally:
        with contextlib.suppress(Exception):
            await _finalize_session(session)


def _session_task_done(task: asyncio.Task[Any], session: OpenCodeSession) -> None:
    if not task.cancelled():
        with contextlib.suppress(asyncio.CancelledError, Exception):
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "OpenCode ACP task ended with an unhandled error: %s",
                    redact_text(str(exc))[:300],
                )
    if session.finalized:
        return
    if task.cancelled() or session.cancel_requested:
        session.final_status = session.final_status if session.final_status in TERMINAL_STATUSES else "cancelled"
        if session.final_status == "cancelled":
            session.cancel_reason = session.cancel_reason or "OpenCode ACP session cancelled."
    elif session.final_status not in TERMINAL_STATUSES:
        session.final_status = "failed"
        if not session.error:
            session.error = "OpenCode ACP task ended unexpectedly."
    with contextlib.suppress(RuntimeError):
        asyncio.get_running_loop().create_task(
            _finalize_session(session), name=f"nexus-opencode-finalize-{session.id}"
        )


def _purge_sessions() -> None:
    if len(_sessions) <= MAX_KEPT_SESSIONS:
        return
    terminal = [
        session
        for session in _sessions.values()
        if not session.active and session.finalized
    ]
    terminal.sort(key=lambda item: item.started_monotonic)
    while len(_sessions) > MAX_KEPT_SESSIONS and terminal:
        oldest = terminal.pop(0)
        _sessions.pop(oldest.id, None)


def _active_session_count() -> int:
    return sum(1 for session in _sessions.values() if session.active)


async def create_session(
    project_id: str,
    prompt: str,
    approval_id: str | None = None,
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    _require_project(project_id)
    clean_prompt = _clean_prompt(prompt)
    if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool):
        raise OpenCodeValidationError("Timeout must be a whole number of seconds.")
    if not MIN_TIMEOUT_SECONDS <= timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise OpenCodeValidationError(
            f"Timeout must be between {MIN_TIMEOUT_SECONDS} and {MAX_TIMEOUT_SECONDS} seconds."
        )
    if is_global_stop():
        raise OpenCodeValidationError(
            "Global emergency stop is active. Resume execution in Security Center before starting an OpenCode session."
        )
    binary, reason = find_opencode_binary()
    if binary is None:
        raise OpenCodeUnavailableError(reason)
    if _active_session_count() >= MAX_ACTIVE_SESSIONS:
        raise OpenCodeLimitError(
            f"At most {MAX_ACTIVE_SESSIONS} OpenCode ACP sessions can run at once. Wait for one to finish or cancel it."
        )
    payload = _approval_payload(project_id, clean_prompt)
    _verify_approval_preflight(approval_id, project_id, payload)
    assert approval_id is not None

    session_id = new_id()
    agent_run_id = new_id()
    prepared = await asyncio.to_thread(prepare_workspace, project_id, session_id)
    try:
        consume_approval(approval_id, APPROVAL_KIND, project_id, payload)
    except ApprovalError as exc:
        await asyncio.to_thread(cleanup_session_dir, prepared.session_dir)
        raise OpenCodeApprovalRequiredError(str(exc)) from exc

    now = utc_now()
    session = OpenCodeSession(
        id=session_id,
        agent_run_id=agent_run_id,
        project_id=project_id,
        approval_id=approval_id,
        prompt_sha256=payload["prompt_sha256"],
        timeout_seconds=timeout_seconds,
        workspace=prepared,
        created_at=now,
        started_at=now,
        started_monotonic=time.monotonic(),
    )
    try:
        _insert_agent_run(session)
    except Exception:
        await asyncio.to_thread(cleanup_session_dir, prepared.session_dir)
        raise
    _sessions[session.id] = session
    _purge_sessions()
    try:
        session.task = asyncio.create_task(
            _run_session(session, clean_prompt), name=f"nexus-opencode-{session.id}"
        )
        session.task.add_done_callback(lambda task: _session_task_done(task, session))
    except Exception as exc:
        _sessions.pop(session.id, None)
        await asyncio.to_thread(cleanup_session_dir, prepared.session_dir)
        session.final_status = "failed"
        session.error = f"Could not launch OpenCode ACP task: {exc}"
        with contextlib.suppress(Exception):
            _finish_agent_run(session, "failed")
        raise OpenCodeError("Could not launch the OpenCode ACP session.") from exc
    return session.summary(include_events=True)


def list_sessions(project_id: str | None = None) -> list[dict[str, Any]]:
    _purge_sessions()
    result: list[dict[str, Any]] = []
    for session in sorted(_sessions.values(), key=lambda item: item.started_monotonic, reverse=True):
        if project_id and session.project_id != project_id:
            continue
        if not _project_visible(session.project_id):
            continue
        result.append(session.summary(include_events=False))
    return result[:100]


def get_session(session_id: str, *, after_id: int = 0, include_events: bool = True) -> dict[str, Any]:
    session = _sessions.get(session_id)
    if session is None or not _project_visible(session.project_id):
        raise OpenCodeNotFoundError("OpenCode session not found.")
    return session.summary(include_events=include_events, after_id=max(0, after_id))


def _session_for_cancel(session_id: str) -> OpenCodeSession:
    session = _sessions.get(session_id)
    if session is None or not _project_visible(session.project_id):
        raise OpenCodeNotFoundError("OpenCode session not found.")
    return session


async def cancel_session(session_id: str, *, reason: str = "") -> dict[str, Any]:
    session = _session_for_cancel(session_id)
    if not session.active and session.finalized:
        return session.summary(include_events=False)
    session.cancel_requested = True
    if reason.strip():
        session.cancel_reason = reason.strip()[:240]
    elif not session.cancel_reason:
        session.cancel_reason = "Cancelled by user."
    client = session.client
    if client is not None and session.acp_session_id:
        with contextlib.suppress(Exception):
            await client.notify("session/cancel", {"sessionId": session.acp_session_id})
    task = session.task
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, asyncio.TimeoutError, Exception):
            await asyncio.wait_for(asyncio.shield(task), timeout=8.0)
        if not task.done() and session.client is not None:
            with contextlib.suppress(Exception):
                await session.client.close()
            with contextlib.suppress(asyncio.CancelledError, asyncio.TimeoutError, Exception):
                await asyncio.wait_for(asyncio.shield(task), timeout=3.0)
    if not session.finalized:
        session.final_status = "cancelled" if session.final_status not in TERMINAL_STATUSES else session.final_status
        if not session.cancel_reason:
            session.cancel_reason = "Cancelled by user."
        await _finalize_session(session)
    return session.summary(include_events=False)


def active_session_ids() -> list[str]:
    return [session_id for session_id, session in _sessions.items() if session.active]


async def cancel_all_opencode_sessions(reason: str = "runtime_shutdown") -> int:
    reason_text = {
        "emergency_stop": "Cancelled by global emergency stop.",
        "runtime_shutdown": "Cancelled by runtime shutdown.",
    }.get(reason, reason.strip() or "Cancelled.")
    ids = [session_id for session_id, session in _sessions.items() if session.active]
    count = 0
    for session_id in ids:
        try:
            await cancel_session(session_id, reason=reason_text)
            count += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not cancel OpenCode session %s during cleanup.", session_id)
    return count


def recover_stale_opencode_sessions() -> int:
    """Fail OpenCode agent runs left running by a crash and remove stale copies."""
    now = utc_now()
    recovered = 0
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM agent_runs WHERE role = ? AND provider_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
            (ROLE, PROVIDER_ID),
        ).fetchall()
        for row in rows:
            connection.execute(
                "UPDATE agent_runs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                (
                    "Interrupted by a runtime restart before the OpenCode session finished.",
                    now,
                    row["id"],
                ),
            )
            record_audit(
                connection,
                "opencode.session.recovered",
                row["id"],
                "OpenCode agent run marked failed after runtime restart.",
            )
            recovered += 1
    cleanup_all_session_dirs()
    return recovered


async def stream_session_events(session_id: str, *, after_id: int = 0) -> AsyncIterator[str]:
    session = _session_for_cancel(session_id)
    cursor = max(0, after_id)
    while True:
        events, _last_id, active, _dropped = await session.wait_events(cursor, 15.0)
        if events:
            for event in events:
                payload = {"type": "event", "event": event}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                cursor = max(cursor, int(event["id"]))
            continue
        if not active:
            payload = {
                "type": "complete",
                "session": session.summary(include_events=False),
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            break
        yield ": ping\n\n"
