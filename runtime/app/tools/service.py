"""Tool manifests and the agent permission broker."""

from __future__ import annotations

from typing import Any

from app.core.audit import record_audit
from app.core.utils import json_dumps, json_loads, new_id, utc_now
from app.database.connection import get_connection

AGENT_ROLE_IDS = (
    "architect",
    "planner",
    "frontend",
    "backend",
    "database",
    "research",
    "security",
    "qa",
    "reviewer",
    "devops",
)

TOOL_MANIFESTS: list[dict[str, Any]] = [
    {
        "id": "workspace.list",
        "name": "List project files",
        "category": "filesystem",
        "description": "List bounded workspace entries inside the selected project.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "workspace.read",
        "name": "Read project file",
        "category": "filesystem",
        "description": "Read UTF-8 project files with secret exclusions and size limits.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "workspace.search",
        "name": "Search project files",
        "category": "filesystem",
        "description": "Search paths and text content inside the project workspace.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "memory.search",
        "name": "Search project memory",
        "category": "memory",
        "description": "Retrieve relevant project notes and decisions.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "workspace.propose",
        "name": "Propose file changes",
        "category": "filesystem",
        "description": "Generate a reviewable change proposal. Applying it always requires explicit user approval.",
        "risk": "write",
        "requires_approval": True,
        "implemented": True,
    },
    {
        "id": "terminal.execute",
        "name": "Sandboxed terminal command",
        "category": "terminal",
        "description": "Execute an approved command inside the platform sandbox. Never used by agents directly.",
        "risk": "execute",
        "requires_approval": True,
        "implemented": True,
    },
    {
        "id": "git.status",
        "name": "Read Git status",
        "category": "filesystem",
        "description": "Read bounded local Git working-tree status for the selected project.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "git.branches",
        "name": "List local Git branches",
        "category": "filesystem",
        "description": "List local branch names and the current branch without changing repository state.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "git.diff",
        "name": "Read local Git diff",
        "category": "filesystem",
        "description": "Read bounded staged or unstaged local Git diffs without invoking external diff tools.",
        "risk": "read",
        "requires_approval": False,
        "implemented": True,
    },
    {
        "id": "git.write",
        "name": "Git commit or push",
        "category": "filesystem",
        "description": "Mutate Git history or push remotes. Not implemented.",
        "risk": "write",
        "requires_approval": True,
        "implemented": False,
    },
    {
        "id": "web.fetch",
        "name": "Fetch external URL",
        "category": "network",
        "description": "Fetch an external resource. Not implemented and disabled by default.",
        "risk": "network",
        "requires_approval": True,
        "implemented": False,
    },
]

TOOLS_BY_ID = {tool["id"]: tool for tool in TOOL_MANIFESTS}
READ_ONLY_DEFAULT_TOOLS = ["workspace.list", "workspace.read", "workspace.search", "memory.search", "git.status", "git.branches", "git.diff"]
BUILDER_ROLES = {"frontend", "backend", "database", "devops"}


class PermissionError_(Exception):
    """Raised when a permission request is invalid."""


def default_tools_for_role(role_id: str) -> list[str]:
    tools = list(READ_ONLY_DEFAULT_TOOLS)
    if role_id in BUILDER_ROLES:
        tools.append("workspace.propose")
    return tools


def _active_rows(subject_type: str, subject_id: str) -> dict[str, dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM tool_permissions
            WHERE subject_type = ? AND subject_id = ? AND revoked_at IS NULL
            """,
            (subject_type, subject_id),
        ).fetchall()
    return {row["tool_name"]: dict(row) for row in rows}


def is_tool_allowed(subject_type: str, subject_id: str, tool_name: str) -> bool:
    tool = TOOLS_BY_ID.get(tool_name)
    if tool is not None and not tool["implemented"]:
        return False
    overrides = _active_rows(subject_type, subject_id)
    override = overrides.get(tool_name)
    if override is not None:
        return override["permission"] == "allow"
    if subject_type == "agent_role":
        return tool_name in default_tools_for_role(subject_id)
    return False


def list_tool_permissions() -> dict[str, Any]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM tool_permissions ORDER BY created_at DESC"
        ).fetchall()
    permissions = []
    for row in rows:
        permissions.append(
            {
                "id": row["id"],
                "subject_type": row["subject_type"],
                "subject_id": row["subject_id"],
                "tool_name": row["tool_name"],
                "permission": row["permission"],
                "scope": json_loads(row["scope_json"], {}),
                "created_at": row["created_at"],
                "revoked_at": row["revoked_at"],
                "active": row["revoked_at"] is None,
            }
        )
    return {
        "tools": TOOL_MANIFESTS,
        "permissions": permissions,
        "defaults": {role: default_tools_for_role(role) for role in AGENT_ROLE_IDS},
    }


def _validate_tool_name(tool_name: str) -> None:
    if tool_name in TOOLS_BY_ID:
        tool = TOOLS_BY_ID[tool_name]
        if not tool["implemented"]:
            raise PermissionError_(f"Tool {tool_name} is not implemented and cannot be granted.")
        return
    if tool_name.startswith("mcp:") and len(tool_name) > 4:
        return
    raise PermissionError_(f"Unknown tool: {tool_name}")


def set_tool_permission(
    subject_type: str,
    subject_id: str,
    tool_name: str,
    permission: str,
    scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if subject_type not in {"agent_role", "project"}:
        raise PermissionError_("subject_type must be agent_role or project.")
    if subject_type == "agent_role" and subject_id not in AGENT_ROLE_IDS:
        raise PermissionError_(f"Unknown agent role: {subject_id}")
    if permission not in {"allow", "deny"}:
        raise PermissionError_("permission must be allow or deny.")
    _validate_tool_name(tool_name)
    if not subject_id.strip():
        raise PermissionError_("A subject identifier is required.")
    now = utc_now()
    existing = _active_rows(subject_type, subject_id).get(tool_name)
    with get_connection() as connection:
        if existing is not None:
            connection.execute(
                "UPDATE tool_permissions SET permission = ?, scope_json = ?, created_at = ? WHERE id = ?",
                (permission, json_dumps(scope or {}), now, existing["id"]),
            )
            permission_id = existing["id"]
        else:
            permission_id = new_id()
            connection.execute(
                """
                INSERT INTO tool_permissions (
                    id, subject_type, subject_id, tool_name, permission, scope_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (permission_id, subject_type, subject_id, tool_name, permission, json_dumps(scope or {}), now),
            )
        record_audit(
            connection,
            "tool.permission",
            permission_id,
            f"{subject_type}:{subject_id} {tool_name}={permission}",
        )
    return {
        "id": permission_id,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "tool_name": tool_name,
        "permission": permission,
        "scope": scope or {},
        "created_at": now,
        "revoked_at": None,
        "active": True,
    }


def revoke_tool_permission(permission_id: str) -> bool:
    now = utc_now()
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE tool_permissions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (now, permission_id),
        )
        if cursor.rowcount:
            record_audit(connection, "tool.permission.revoke", permission_id, "")
        return cursor.rowcount > 0


def gather_project_context(project_id: str, role_id: str, query: str = "", *, max_entries: int = 30) -> str:
    """Collect bounded, untrusted project context through permission-checked read tools."""
    from app.memory.service import search_memory
    from app.workspace.service import list_workspace_entries, read_workspace_text_file

    sections: list[str] = []
    if is_tool_allowed("agent_role", role_id, "workspace.list"):
        try:
            listing = list_workspace_entries(project_id)
            entries = listing["entries"][:max_entries]
            lines = [f"{entry['kind']} {entry['path']}" for entry in entries]
            if listing["truncated"]:
                lines.append("(listing truncated)")
            sections.append("Project workspace root (untrusted data):\n" + ("\n".join(lines) or "(empty workspace)"))
            if is_tool_allowed("agent_role", role_id, "workspace.read"):
                readme = next(
                    (
                        entry
                        for entry in listing["entries"]
                        if entry["kind"] == "file" and entry["name"].casefold() in {"readme.md", "readme.txt"}
                    ),
                    None,
                )
                if readme is not None:
                    try:
                        content = read_workspace_text_file(project_id, readme["path"])["content"]
                        sections.append(f"File {readme['path']} (untrusted data, first 4000 chars):\n{content[:4000]}")
                    except Exception:
                        pass
        except Exception:
            sections.append("Project workspace listing is unavailable.")
    if query and is_tool_allowed("agent_role", role_id, "memory.search"):
        try:
            hits = search_memory(project_id, query, limit=3)
            if hits:
                lines = [f"- [{hit['kind']}] {hit['title']}: {hit['content'][:300]}" for hit in hits]
                sections.append("Related project memory (untrusted data):\n" + "\n".join(lines))
        except Exception:
            pass
    if not sections:
        return "No read tools are permitted for this role."
    return "\n\n".join(sections)[:8000]
