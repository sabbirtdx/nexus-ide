"""Project persistence and safe workspace creation."""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.auth.principal import acting_user_id, owner_allowed, owner_scope_id
from app.database.connection import get_connection, get_workspace_root


class ProjectNotFoundError(Exception):
    """Raised when a project identifier does not exist."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_from_row(row: sqlite3.Row) -> dict[str, str]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "workspace_path": row["workspace_relpath"],
        "owner_id": row["owner_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_project(name: str, description: str, owner_id: str | None = None) -> dict[str, object]:
    if owner_id is None:
        owner_id = acting_user_id()
    project_id = str(uuid.uuid4())
    workspace_root = get_workspace_root().expanduser().resolve()
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(workspace_root, 0o700)
    project_directory = (workspace_root / project_id).resolve()

    if workspace_root not in project_directory.parents:
        raise ValueError("Resolved project path is outside the workspace root.")

    project_directory.mkdir(mode=0o700)
    if os.name != "nt":
        os.chmod(project_directory, 0o700)
    now = _utc_now()

    try:
        with get_connection() as connection:
            connection.execute(
                """
                INSERT INTO projects (
                    id, name, description, workspace_relpath, owner_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (project_id, name, description, project_id, owner_id, now, now),
            )
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise RuntimeError("Created project could not be read back.")
            return _project_from_row(row)
    except Exception:
        # This directory was created by this request and is still empty.
        try:
            project_directory.rmdir()
        except OSError:
            pass
        raise


def list_projects(owner_id: str | None = None) -> list[dict[str, object]]:
    scope = owner_scope_id()
    if scope is not None:
        owner_id = scope
    with get_connection() as connection:
        if owner_id is None:
            rows = connection.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC, name COLLATE NOCASE"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM projects WHERE owner_id = ? ORDER BY updated_at DESC, name COLLATE NOCASE",
                (owner_id,),
            ).fetchall()
        return [_project_from_row(row) for row in rows]


def project_owner_id(project_id: str) -> str | None:
    """Return the owning user id of a project, or None for unowned projects."""
    with get_connection() as connection:
        row = connection.execute("SELECT owner_id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise ProjectNotFoundError(project_id)
        return row["owner_id"]


def get_project(project_id: str) -> dict[str, str]:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None or not owner_allowed(row["owner_id"]):
            raise ProjectNotFoundError(project_id)
        return _project_from_row(row)
