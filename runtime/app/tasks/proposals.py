"""Persistence and approval lifecycle for AI-generated code proposals."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone

from app.database.connection import get_connection
from app.tasks.service import TaskNotFoundError, get_task
from app.tasks.orchestrator_store import get_plan
from app.tasks.orchestrator_run_store import get_run, RunNotFoundError


class ProposalNotFoundError(Exception):
    """Raised when a proposal identifier does not exist."""


class ProposalStateConflictError(Exception):
    """Raised when a proposal cannot perform the requested transition."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _proposal_from_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "run_id": row["run_id"],
        "project_id": row["project_id"],
        "path": row["path"],
        "original_sha256": row["original_sha256"],
        "original_content": row["original_content"],
        "proposed_content": row["proposed_content"],
        "status": row["status"],
        "applied_sha256": row["applied_sha256"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_proposal(
    task_id: str | None,
    project_id: str,
    path: str,
    original_sha256: str | None,
    original_content: str,
    proposed_content: str,
    *,
    run_id: str | None = None,
) -> dict:
    if (task_id is None) == (run_id is None):
        raise ProposalStateConflictError("A proposal must belong to exactly one completed task or agent run.")
    if task_id is not None:
        task = get_task(task_id)
        if task["status"] != "succeeded":
            raise ProposalStateConflictError("Only completed tasks can create code proposals.")
        if task["project_id"] != project_id:
            raise ProposalStateConflictError("Proposal project does not match the task project.")
    else:
        try:
            run = get_run(run_id or "")
        except RunNotFoundError as exc:
            raise ProposalNotFoundError("Agent run not found.") from exc
        plan = get_plan(run["plan_id"])
        if run["status"] != "succeeded":
            raise ProposalStateConflictError("Only successful agent runs can create code proposals.")
        if plan["project_id"] != project_id:
            raise ProposalStateConflictError("Proposal project does not match the agent run project.")
    if len(original_content.encode("utf-8")) > 1_048_576:
        raise ValueError("Original file exceeds the proposal size limit.")
    if len(proposed_content.encode("utf-8")) > 1_048_576:
        raise ValueError("Proposed file exceeds the proposal size limit.")

    proposal_id = str(uuid.uuid4())
    now = _now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO code_proposals (
                id, task_id, run_id, project_id, path, original_sha256,
                original_content, proposed_content, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                proposal_id, task_id, run_id, project_id, path, original_sha256,
                original_content, proposed_content, now, now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM code_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise RuntimeError("Created code proposal could not be read back.")
        return _proposal_from_row(row)


def list_proposals(task_id: str) -> list[dict]:
    get_task(task_id)
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM code_proposals
            WHERE task_id = ?
            ORDER BY created_at ASC, path COLLATE NOCASE, id
            """,
            (task_id,),
        ).fetchall()
        return [_proposal_from_row(row) for row in rows]


def list_run_proposals(run_id: str) -> list[dict]:
    get_run(run_id)
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT * FROM code_proposals
            WHERE run_id = ?
            ORDER BY created_at ASC, path COLLATE NOCASE, id""",
            (run_id,),
        ).fetchall()
        return [_proposal_from_row(row) for row in rows]


def get_proposal(proposal_id: str) -> dict:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM code_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise ProposalNotFoundError(proposal_id)
        return _proposal_from_row(row)


def transition_proposal(
    proposal_id: str,
    target: str,
    *,
    applied_sha256: str | None = None,
) -> dict:
    allowed = {
        "pending": {"approved", "rejected"},
        "approved": {"applied", "conflict", "rejected"},
        "applied": set(),
        "rejected": set(),
        "conflict": set(),
    }
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM code_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        if row is None:
            raise ProposalNotFoundError(proposal_id)
        current = row["status"]
        if target == current:
            return _proposal_from_row(row)
        if target not in allowed.get(current, set()):
            raise ProposalStateConflictError(
                f"Proposal cannot transition from '{current}' to '{target}'."
            )
        connection.execute(
            """
            UPDATE code_proposals
            SET status = ?, applied_sha256 = ?, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (target, applied_sha256, now, proposal_id, current),
        )
        updated = connection.execute(
            "SELECT * FROM code_proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        if updated is None:
            raise RuntimeError("Updated code proposal could not be read back.")
        return _proposal_from_row(updated)
