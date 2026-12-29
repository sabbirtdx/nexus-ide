"""Explicit approval records for sensitive or destructive actions."""

from __future__ import annotations

from typing import Any

from app.auth.principal import acting_user_id, owner_allowed, owner_scope_id
from app.core.audit import record_audit
from app.core.utils import json_dumps, json_loads, new_id, utc_now
from app.database.connection import get_connection

APPROVAL_KINDS: dict[str, str] = {
    "run_execute": "Execute an approved agent task plan.",
    "proposal_apply": "Apply AI-generated file changes to a project workspace.",
    "file_delete": "Delete a project file.",
    "file_rename": "Rename or move a project file.",
    "terminal_command": "Run a command inside the sandboxed terminal.",
    "terminal_interactive": "Open an interactive sandboxed shell session.",
    "backup_restore": "Restore workspace files and optionally the database from a local backup.",
    "backup_delete": "Permanently delete a local backup archive.",
    "workflow_gate": "Continue a workflow past an approval gate.",
    "paid_usage": "Allow a provider call that may incur third-party charges.",
    "mcp_connect": "Start a configured local MCP server command to discover its tools.",
    "mcp_tool_call": "Invoke a discovered MCP tool with explicit arguments.",
    "credential_delete": "Delete a stored integration credential from the local vault.",
    "github_write": "Create or update GitHub repository content (branch, file commit, or pull request).",
    "git_write": "Create a local Git commit or remote push from an exact, reviewed snapshot.",
    "preview_server_start": "Start a project development server in the loopback-only preview sandbox.",
    "plugin_install": "Install a plugin from the local marketplace catalog.",
}


class ApprovalError(Exception):
    """Raised when an approval is missing, invalid, or already used."""


_PROJECT_SUBJECT_KINDS = frozenset(
    {"file_delete", "file_rename", "terminal_command", "terminal_interactive", "git_write", "preview_server_start"}
)
_OWNED_SUBJECT_KINDS = _PROJECT_SUBJECT_KINDS | {"proposal_apply", "workflow_gate", "run_execute"}


def _derive_owner(connection: Any, kind: str, subject_id: str) -> str | None:
    if kind in _PROJECT_SUBJECT_KINDS:
        row = connection.execute(
            "SELECT owner_id FROM projects WHERE id = ?", (subject_id,)
        ).fetchone()
        return row["owner_id"] if row is not None else None
    if kind == "proposal_apply":
        row = connection.execute(
            """
            SELECT projects.owner_id FROM proposals
            JOIN projects ON projects.id = proposals.project_id
            WHERE proposals.id = ?
            """,
            (subject_id,),
        ).fetchone()
        return row["owner_id"] if row is not None else None
    if kind == "workflow_gate":
        row = connection.execute(
            """
            SELECT COALESCE(workflows.owner_id, projects.owner_id) AS owner_id
            FROM workflow_runs
            JOIN workflows ON workflows.id = workflow_runs.workflow_id
            LEFT JOIN projects ON projects.id = workflows.project_id
            WHERE workflow_runs.id = ?
            """,
            (subject_id,),
        ).fetchone()
        return row["owner_id"] if row is not None else None
    if kind == "run_execute":
        row = connection.execute(
            """
            SELECT projects.owner_id FROM task_runs
            JOIN projects ON projects.id = task_runs.project_id
            WHERE task_runs.id = ?
            """,
            (subject_id,),
        ).fetchone()
        return row["owner_id"] if row is not None else None
    return None


def _row_to_approval(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "subject_id": row["subject_id"],
        "owner_id": row["owner_id"],
        "status": row["status"],
        "requested_by": row["requested_by"],
        "reason": row["reason"],
        "payload": json_loads(row["payload_json"], {}),
        "decision_note": row["decision_note"],
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
    }


def create_approval(
    kind: str,
    subject_id: str,
    payload: dict[str, Any] | None = None,
    reason: str = "",
    requested_by: str = "local-user",
) -> dict[str, Any]:
    if kind not in APPROVAL_KINDS:
        raise ApprovalError(f"Unknown approval kind: {kind}")
    if not subject_id or not subject_id.strip():
        raise ApprovalError("An approval subject is required.")
    approval_id = new_id()
    now = utc_now()
    normalized_payload = payload or {}
    scope = owner_scope_id()
    with get_connection() as connection:
        derived_owner = _derive_owner(connection, kind, subject_id.strip())
        if scope is not None:
            if kind in _OWNED_SUBJECT_KINDS and derived_owner != scope:
                raise ApprovalError("Approval subject is not available.")
            owner_id = derived_owner if derived_owner is not None else acting_user_id()
        else:
            owner_id = derived_owner if derived_owner is not None else acting_user_id()
        connection.execute(
            """
            INSERT INTO approvals (
                id, kind, subject_id, owner_id, status, requested_by, reason, payload_json, created_at
            ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                approval_id,
                kind,
                subject_id.strip(),
                owner_id,
                requested_by,
                reason.strip()[:500],
                json_dumps(normalized_payload),
                now,
            ),
        )
        record_audit(connection, "approval.request", approval_id, f"{kind} · {subject_id}", requested_by)
        row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return _row_to_approval(row)


def get_approval(approval_id: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None or not owner_allowed(row["owner_id"]):
        return None
    return _row_to_approval(row)


def list_approvals(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("owner_id = ?")
        params.append(scope)
    if status:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM approvals {where} ORDER BY created_at DESC, id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [_row_to_approval(row) for row in rows]


def decide_approval(approval_id: str, approved: bool, note: str = "") -> dict[str, Any]:
    now = utc_now()
    new_status = "approved" if approved else "denied"
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None or not owner_allowed(row["owner_id"]):
            raise ApprovalError("Approval request was not found.")
        if row["status"] != "pending":
            raise ApprovalError(f"Approval request is already {row['status']}.")
        connection.execute(
            "UPDATE approvals SET status = ?, decision_note = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
            (new_status, note.strip()[:500], now, approval_id),
        )
        record_audit(
            connection,
            "approval.decision",
            approval_id,
            f"{row['kind']} → {new_status}",
            "local-user",
        )
        updated = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return _row_to_approval(updated)


def consume_approval(
    approval_id: str | None,
    kind: str,
    subject_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify an approved request matches the action, then mark it consumed."""
    if not approval_id:
        raise ApprovalError(
            f"Explicit approval is required for {kind}. Create and approve a request first."
        )
    expected_payload = json_dumps(payload or {})
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None or not owner_allowed(row["owner_id"]):
            raise ApprovalError("Approval request was not found.")
        if row["kind"] != kind or row["subject_id"] != subject_id:
            raise ApprovalError("Approval request does not match this action.")
        if row["status"] != "approved":
            raise ApprovalError(f"Approval request is {row['status']}; an approved request is required.")
        if json_dumps(json_loads(row["payload_json"], {})) != expected_payload:
            raise ApprovalError("Approval request payload no longer matches this action.")
        cursor = connection.execute(
            "UPDATE approvals SET status = 'consumed' WHERE id = ? AND status = 'approved'",
            (approval_id,),
        )
        if cursor.rowcount != 1:
            raise ApprovalError("Approval request was already consumed.")
        record_audit(connection, "approval.consume", approval_id, f"{kind} · {subject_id}", "local-user")
        updated = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return _row_to_approval(updated)
