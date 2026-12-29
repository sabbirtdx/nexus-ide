"""Usage dashboard and budget API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.projects.service import ProjectNotFoundError, get_project
from app.usage.schemas import BudgetUpdate
from app.usage.service import (
    check_budget,
    delete_budget,
    list_budgets,
    set_budget,
    summarize_usage,
)

router = APIRouter(prefix="/api/v1/usage", tags=["usage"])


@router.get("")
async def usage_overview(
    project_id: str | None = Query(default=None, max_length=80),
) -> dict[str, Any]:
    try:
        return summarize_usage(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc


@router.get("/budgets")
async def read_budgets() -> dict[str, Any]:
    return {"budgets": list_budgets()}


@router.put("/budgets")
async def write_budget(payload: BudgetUpdate) -> dict[str, Any]:
    try:
        return set_budget(payload.scope, payload.scope_id, payload.limit_usd, payload.limit_tokens)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/budgets")
async def remove_budget(
    scope: str = Query(pattern=r"^(global|project|task)$"),
    scope_id: str = Query(default="global", max_length=120),
) -> dict[str, bool]:
    return {"deleted": delete_budget(scope, scope_id)}


@router.get("/check")
async def budget_status(
    project_id: str | None = Query(default=None, max_length=80),
    task_id: str | None = Query(default=None, max_length=80),
) -> dict[str, Any]:
    try:
        if project_id:
            get_project(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    if task_id:
        from app.orchestrator.service import RunNotFoundError, get_task

        try:
            get_task(task_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Task not found.") from exc
    return check_budget(project_id, task_id)
