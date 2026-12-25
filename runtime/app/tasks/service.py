"""SQLite-backed task lifecycle with explicit approval and cancellation."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone

from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project


class TaskNotFoundError(Exception):
    """Raised when a task identifier does not exist."""


class TaskStateConflictError(Exception):
    """Raised when a task cannot perform the requested transition."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _task_from_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "prompt": row["prompt"],
        "status": row["status"],
        "project_id": row["project_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "result": row["result"],
        "execution_provider": row["execution_provider"],
        "execution_model": row["execution_model"],
        "error": row["error"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
    }


def create_task(title: str, prompt: str, project_id: str | None = None) -> dict:
    normalized_title = title.strip()
    normalized_prompt = prompt.strip()
    if not normalized_title or not normalized_prompt:
        raise ValueError("Task title and prompt must not be blank.")
    if project_id is not None:
        get_project(project_id)

    task_id = str(uuid.uuid4())
    now = _now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                id, title, prompt, status, project_id, created_at, updated_at
            ) VALUES (?, ?, ?, 'awaiting_approval', ?, ?, ?)
            """,
            (task_id, normalized_title, normalized_prompt, project_id, now, now),
        )
        connection.execute(
            """
            INSERT INTO task_events (
                task_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, 'created', NULL, 'awaiting_approval',
                      'Task created and requires explicit approval.', ?)
            """,
            (task_id, now),
        )
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise RuntimeError("Created task could not be read back.")
        return _task_from_row(row)


def list_tasks(limit: int = 50) -> list[dict]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [_task_from_row(row) for row in rows]


def get_task(task_id: str) -> dict:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(task_id)
        task = _task_from_row(row)
        task["events"] = [
            dict(event)
            for event in connection.execute(
                """
                SELECT id, event_type, from_status, to_status, message, created_at
                FROM task_events WHERE task_id = ? ORDER BY id ASC
                """,
                (task_id,),
            ).fetchall()
        ]
        return task


def _transition(task_id: str, target: str, event_type: str, message: str) -> dict:
    now = _now()
    with get_connection() as connection:
        # The write lock makes state validation and update one atomic operation.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(task_id)

        current = row["status"]
        allowed = {
            "awaiting_approval": {"queued", "cancelled"},
            "queued": {"cancelled"},
            "running": {"cancelled"},
            "succeeded": set(),
            "failed": set(),
            "cancelled": set(),
        }
        if target == current:
            return _task_from_row(row)
        if target not in allowed.get(current, set()):
            raise TaskStateConflictError(
                f"Task cannot transition from '{current}' to '{target}'."
            )

        connection.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
            (target, now, task_id, current),
        )
        connection.execute(
            """
            INSERT INTO task_events (
                task_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_id, event_type, current, target, message, now),
        )
        updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if updated is None:
            raise RuntimeError("Updated task could not be read back.")
        return _task_from_row(updated)


def approve_task(task_id: str) -> dict:
    return _transition(
        task_id,
        "queued",
        "approved",
        "User approved the task for future local execution.",
    )


def cancel_task(task_id: str) -> dict:
    return _transition(task_id, "cancelled", "cancelled", "Task cancelled by user.")


def start_task(task_id: str, provider: str, model: str) -> dict:
    """Atomically claim a queued task for one local execution."""
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(task_id)
        if row["status"] != "queued":
            raise TaskStateConflictError(
                f"Only queued tasks can start; current status is '{row['status']}'."
            )
        connection.execute(
            """
            UPDATE tasks
            SET status = 'running', execution_provider = ?, execution_model = ?,
                started_at = ?, updated_at = ?, error = NULL, result = NULL,
                completed_at = NULL
            WHERE id = ? AND status = 'queued'
            """,
            (provider, model, now, now, task_id),
        )
        connection.execute(
            """
            INSERT INTO task_events (
                task_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, 'execution_started', 'queued', 'running', ?, ?)
            """,
            (task_id, f"Local execution started with {provider} / {model}.", now),
        )
        updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if updated is None:
            raise RuntimeError("Started task could not be read back.")
        return _task_from_row(updated)


def finish_task(task_id: str, result: str, *, provider: str, model: str) -> dict:
    """Persist a successful result only while the task remains running."""
    now = _now()
    normalized_result = result[:100_000]
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(task_id)
        if row["status"] != "running":
            return _task_from_row(row)
        connection.execute(
            """
            UPDATE tasks SET status = 'succeeded', result = ?, error = NULL,
                execution_provider = ?, execution_model = ?, completed_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'running'
            """,
            (normalized_result, provider, model, now, now, task_id),
        )
        connection.execute(
            """
            INSERT INTO task_events (
                task_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, 'execution_succeeded', 'running', 'succeeded', ?, ?)
            """,
            (task_id, "Local model execution completed.", now),
        )
        updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if updated is None:
            raise RuntimeError("Completed task could not be read back.")
        return _task_from_row(updated)


def fail_task(task_id: str, error: str) -> dict:
    """Persist a bounded execution error only while the task remains running."""
    now = _now()
    safe_error = error[:1000] or "Local model execution failed."
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(task_id)
        if row["status"] != "running":
            return _task_from_row(row)
        connection.execute(
            """
            UPDATE tasks SET status = 'failed', error = ?, completed_at = ?,
                updated_at = ?
            WHERE id = ? AND status = 'running'
            """,
            (safe_error, now, now, task_id),
        )
        connection.execute(
            """
            INSERT INTO task_events (
                task_id, event_type, from_status, to_status, message, created_at
            ) VALUES (?, 'execution_failed', 'running', 'failed', ?, ?)
            """,
            (task_id, safe_error, now),
        )
        updated = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if updated is None:
            raise RuntimeError("Failed task could not be read back.")
        return _task_from_row(updated)


def recover_interrupted_tasks() -> int:
    """Mark tasks left running by a previous process as failed on startup."""
    now = _now()
    message = "Runtime restarted before this local task could finish."
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("SELECT id FROM tasks WHERE status = 'running'").fetchall()
        for row in rows:
            task_id = row["id"]
            connection.execute(
                """
                UPDATE tasks SET status = 'failed', error = ?, completed_at = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'running'
                """,
                (message, now, now, task_id),
            )
            connection.execute(
                """
                INSERT INTO task_events (
                    task_id, event_type, from_status, to_status, message, created_at
                ) VALUES (?, 'execution_interrupted', 'running', 'failed', ?, ?)
                """,
                (task_id, message, now),
            )
        return len(rows)
