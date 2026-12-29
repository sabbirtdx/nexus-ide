"""Bounded, permission-checked read tools available to specialist agents.

Agent tool execution is deliberately read-only. Mutations remain reviewable
proposals, terminal commands and MCP calls remain explicit user actions.
"""
from __future__ import annotations

import json
from typing import Any

from app.core.audit import record_audit
from app.core.settings import get_setting
from app.core.utils import redact_text, truncate
from app.database.connection import get_connection
from app.git.service import git_branches, git_diff, git_status
from app.memory.service import search_memory
from app.projects.service import get_project
from app.tools.service import is_tool_allowed
from app.workspace.service import (
    list_workspace_entries,
    read_workspace_text_file,
    search_workspace_files,
)

MAX_TOOL_RESULT_CHARS = 12_000
MAX_TOOL_CALLS_PER_AGENT = 4


class AgentToolError(Exception):
    """Raised when an agent requests an unavailable or invalid tool."""


def _required_text(arguments: dict[str, Any], key: str, *, maximum: int, minimum: int = 1) -> str:
    value = arguments.get(key)
    if not isinstance(value, str):
        raise AgentToolError(f"Argument '{key}' must be a string.")
    value = value.strip()
    if not minimum <= len(value) <= maximum:
        raise AgentToolError(f"Argument '{key}' must contain {minimum}–{maximum} characters.")
    return value


async def execute_agent_tool(
    role_id: str,
    project_id: str | None,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute one safe read tool after role permission and project ownership checks."""
    if not isinstance(arguments, dict):
        raise AgentToolError("Tool arguments must be a JSON object.")
    if tool_name not in {
        "workspace.list", "workspace.read", "workspace.search", "memory.search",
        "git.status", "git.branches", "git.diff",
    }:
        raise AgentToolError("This tool is not available to autonomous agents.")
    if not project_id:
        raise AgentToolError("A project is required for this tool.")
    if not is_tool_allowed("agent_role", role_id, tool_name):
        raise AgentToolError(f"Agent role '{role_id}' is not permitted to use {tool_name}.")
    if get_setting("system.global_stop", False):
        raise AgentToolError("Global emergency stop is active; agent tool execution is blocked.")

    # get_project enforces per-owner visibility before any workspace or memory access.
    get_project(project_id)
    try:
        if tool_name == "workspace.list":
            path = arguments.get("path", "")
            if not isinstance(path, str) or len(path) > 500:
                raise AgentToolError("Argument 'path' must be a string of at most 500 characters.")
            data = list_workspace_entries(project_id, path)
            result: dict[str, Any] = {
                "project_id": project_id,
                "current_path": data.get("current_path", path),
                "entries": data.get("entries", [])[:60],
                "truncated": bool(data.get("truncated")) or len(data.get("entries", [])) > 60,
            }
        elif tool_name == "workspace.read":
            path = _required_text(arguments, "path", maximum=500)
            data = read_workspace_text_file(project_id, path)
            result = {
                "project_id": project_id,
                "path": data["path"],
                "content": data["content"][:8_000],
                "truncated": len(data["content"]) > 8_000,
            }
        elif tool_name == "workspace.search":
            query = _required_text(arguments, "query", maximum=120, minimum=2)
            data = search_workspace_files(
                project_id,
                query,
                max_matches=30,
                max_files=500,
                max_file_bytes=262_144,
            )
            result = {
                "project_id": project_id,
                "query": query,
                "matches": data["matches"][:30],
                "scanned_files": data["scanned_files"],
                "truncated": bool(data["truncated"]),
            }
        elif tool_name == "git.status":
            data = await git_status(project_id)
            result = {
                "project_id": project_id,
                "branch": data["branch"],
                "changes": data["changes"][:60],
                "change_count": data["change_count"],
                "truncated": data["truncated"],
                "read_only": True,
            }
        elif tool_name == "git.branches":
            data = await git_branches(project_id)
            result = {
                "project_id": project_id,
                "current": data["current"],
                "branches": data["branches"][:60],
                "read_only": True,
            }
        elif tool_name == "git.diff":
            staged = arguments.get("staged", False)
            if not isinstance(staged, bool):
                raise AgentToolError("Argument 'staged' must be a boolean.")
            data = await git_diff(project_id, staged=staged)
            result = {
                "project_id": project_id,
                "staged": staged,
                "diff": data["diff"][:8_000],
                "truncated": data["truncated"] or len(data["diff"]) > 8_000,
                "read_only": True,
            }
        else:
            query = _required_text(arguments, "query", maximum=300, minimum=2)
            hits = search_memory(project_id, query, limit=5)
            result = {
                "project_id": project_id,
                "query": query,
                "matches": [
                    {
                        "kind": item.get("kind", ""),
                        "title": truncate(str(item.get("title") or ""), 160),
                        "content": truncate(str(item.get("content") or ""), 1_200),
                        "updated_at": item.get("updated_at"),
                    }
                    for item in hits[:5]
                ],
            }
    except AgentToolError:
        raise
    except Exception as exc:
        # Return a bounded, redacted tool error to the model; never return a traceback.
        result = {"error": truncate(redact_text(str(exc)), 500), "tool_failed": True}

    serialized = json.dumps(result, ensure_ascii=False, default=str)
    safe_result = json.loads(redact_text(serialized))
    bounded = json.dumps(safe_result, ensure_ascii=False, default=str)
    if len(bounded) > MAX_TOOL_RESULT_CHARS:
        safe_result = {
            "project_id": project_id,
            "tool_result_truncated": True,
            "preview": bounded[:MAX_TOOL_RESULT_CHARS],
        }

    with get_connection() as connection:
        record_audit(
            connection,
            "agent.tool_call",
            project_id,
            f"role={role_id} tool={tool_name} outcome={'error' if safe_result.get('tool_failed') else 'ok'}",
        )
    return safe_result
