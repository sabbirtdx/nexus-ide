"""Autonomous run and task history API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.orchestrator.schemas import RunCreate
from app.orchestrator.service import (
    RunNotFoundError,
    RunValidationError,
    TooManyRunsError,
    cancel_run,
    create_run,
    delete_run,
    get_run,
    get_task,
    list_runs,
)

router = APIRouter(prefix="/api/v1", tags=["orchestrator"])


def _run_http(exc: Exception) -> HTTPException:
    if isinstance(exc, RunNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TooManyRunsError):
        return HTTPException(status_code=429, detail=str(exc))
    if isinstance(exc, RunValidationError):
        status = 404 if "not found" in str(exc).lower() else 400
        return HTTPException(status_code=status, detail=str(exc))
    return HTTPException(status_code=500, detail="Run operation failed.")


@router.post("/runs", status_code=201)
async def start_run(payload: RunCreate) -> dict[str, Any]:
    try:
        return create_run(payload.project_id, payload.goal, payload.mode, chat_id=payload.chat_id, model_mode=payload.model_mode)
    except (RunValidationError, TooManyRunsError) as exc:
        raise _run_http(exc) from exc


@router.get("/runs")
async def get_runs(
    project_id: str | None = Query(default=None, max_length=80),
    status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_runs(project_id, status=status, limit=limit)


@router.get("/runs/{run_id}")
async def run_detail(run_id: str) -> dict[str, Any]:
    try:
        run = get_run(run_id)
    except RunNotFoundError as exc:
        raise _run_http(exc) from exc
    for proposal in run.get("report", {}).get("proposals", []):
        try:
            from app.proposals.service import get_proposal

            fresh = get_proposal(proposal["id"], include_content=False)
            proposal["status"] = fresh["status"]
        except Exception:
            continue
    return run


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, after_id: int = Query(default=0, ge=0)) -> list[dict[str, Any]]:
    try:
        run = get_run(run_id)
    except RunNotFoundError as exc:
        raise _run_http(exc) from exc
    return [event for event in run.get("events", []) if event["id"] > after_id]


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: str) -> dict[str, Any]:
    try:
        return await cancel_run(run_id)
    except RunNotFoundError as exc:
        raise _run_http(exc) from exc


@router.delete("/runs/{run_id}")
async def remove_run(run_id: str) -> dict[str, bool]:
    try:
        deleted = delete_run(run_id)
    except RunNotFoundError as exc:
        raise _run_http(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Run not found.")
    return {"deleted": True}


@router.get("/tasks/{task_id}")
async def task_detail(task_id: str) -> dict[str, Any]:
    try:
        return get_task(task_id)
    except RunNotFoundError as exc:
        raise _run_http(exc) from exc
