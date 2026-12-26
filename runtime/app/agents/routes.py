"""Agent role catalog and run history API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.agents.roles import AGENT_ROLES, ROLE_ORDER
from app.core.utils import json_loads
from app.database.connection import get_connection
from app.orchestrator.service import list_agent_runs

router = APIRouter(prefix="/api/v1/agents", tags=["agents"])


@router.get("/roles")
async def list_roles() -> list[dict[str, Any]]:
    return [
        {
            "id": role.id,
            "name": role.name,
            "description": role.description,
            "task_type": role.task_type,
            "can_propose_files": role.can_propose_files,
            "focus": role.focus,
        }
        for role in (AGENT_ROLES[role_id] for role_id in ROLE_ORDER)
    ]


@router.get("/runs")
async def agent_runs(
    project_id: str | None = Query(default=None, max_length=80),
    role: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_agent_runs(project_id, limit=limit, role=role)


@router.get("/runs/{agent_run_id}")
async def agent_run_detail(agent_run_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM agent_runs WHERE id = ?", (agent_run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Agent run not found.")
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "workflow_run_id": row["workflow_run_id"],
        "project_id": row["project_id"],
        "role": row["role"],
        "provider_id": row["provider_id"],
        "model": row["model"],
        "status": row["status"],
        "error": row["error"],
        "contract": json_loads(row["contract_json"], {}),
        "output": json_loads(row["output_json"], {}),
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
