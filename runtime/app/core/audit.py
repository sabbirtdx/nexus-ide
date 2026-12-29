"""Append-only local audit trail with secret redaction."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.core.utils import redact_text, utc_now
from app.core.vault import known_secret_values
from app.database.connection import get_connection

SENSITIVE_ACTIONS = {
    "credential.store",
    "credential.delete",
    "provider.configure",
    "approval.decision",
    "proposal.apply",
    "terminal.execute",
    "backup.restore",
    "backup.create",
    "run.execute",
    "run.cancel",
    "workflow.run",
    "file.delete",
    "file.rename",
    "security.stop",
    "mcp.create",
    "mcp.probe",
}


def record_audit(
    connection: sqlite3.Connection,
    action: str,
    target: str = "",
    detail: str = "",
    actor: str = "local-user",
) -> None:
    connection.execute(
        "INSERT INTO audit_logs (actor, action, target, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (actor, action, target[:300], redact_text(detail)[:2000], utc_now()),
    )


def audit(action: str, target: str = "", detail: str = "", actor: str = "local-user") -> None:
    secrets = known_secret_values()
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO audit_logs (actor, action, target, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                actor,
                action,
                target[:300],
                redact_text(detail, secrets)[:2000],
                utc_now(),
            ),
        )


def list_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, actor, action, target, detail, created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
