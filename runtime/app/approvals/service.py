"""Explicit approval records for sensitive or destructive actions."""

from __future__ import annotations

from typing import Any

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
    "plugin_install": "Install a plugin from the local marketplace catalog.",
}


class ApprovalError(Exception):
    """Raised when an approval is missing, invalid, or already used."""


def _row_to_approval(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "subject_id": row["subject_id"],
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
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO approvals (
                id, kind, subject_id, status, requested_by, reason, payload_json, created_at
            ) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            (
                approval_id,
                kind,
                subject_id.strip(),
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
    return _row_to_approval(row) if row is not None else None


def list_approvals(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with get_connection() as connection:
        if status:
            rows = connection.execute(
                "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM approvals ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
    return [_row_to_approval(row) for row in rows]


def decide_approval(approval_id: str, approved: bool, note: str = "") -> dict[str, Any]:
    now = utc_now()
    new_status = "approved" if approved else "denied"
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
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
        if row is None:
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
