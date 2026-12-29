"""Agent role catalog and run history API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.agents.roles import AGENT_ROLES, ROLE_ORDER
from app.orchestrator.service import RunNotFoundError, get_agent_run, list_agent_runs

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
    try:
        return get_agent_run(agent_run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
