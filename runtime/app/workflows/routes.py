"""Workflow definitions, runs, approvals, and scheduling API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.workflows.schemas import WorkflowCreate, WorkflowResumeRequest, WorkflowRunCreate, WorkflowUpdate
from app.workflows.service import (
    WorkflowError,
    WorkflowLimitError,
    WorkflowNotFoundError,
    WorkflowValidationError,
    cancel_workflow_run,
    create_workflow,
    delete_workflow,
    get_workflow,
    get_workflow_run,
    list_workflow_runs,
    list_workflows,
    process_pending_workflow_approvals,
    start_workflow_run,
    update_workflow,
)

router = APIRouter(prefix="/api/v1", tags=["workflows"])


def _workflow_http(exc: Exception) -> HTTPException:
    message = str(exc)
    if isinstance(exc, WorkflowNotFoundError):
        return HTTPException(status_code=404, detail=message)
    if isinstance(exc, WorkflowLimitError):
        return HTTPException(status_code=429, detail=message)
    if isinstance(exc, WorkflowValidationError):
        status = 404 if "not found" in message.lower() else 400
        return HTTPException(status_code=status, detail=message)
    if isinstance(exc, WorkflowError):
        return HTTPException(status_code=409, detail=message)
    return HTTPException(status_code=500, detail="Workflow operation failed.")


@router.get("/workflows")
async def workflows_index(
    project_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict[str, Any]]:
    return list_workflows(project_id, limit=limit)


@router.post("/workflows", status_code=201)
async def workflows_create(payload: WorkflowCreate) -> dict[str, Any]:
    try:
        return create_workflow(
            payload.name,
            payload.steps,
            project_id=payload.project_id,
            description=payload.description,
            schedule=payload.schedule,
        )
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.get("/workflows/{workflow_id}")
async def workflow_detail(workflow_id: str) -> dict[str, Any]:
    try:
        return get_workflow(workflow_id)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.patch("/workflows/{workflow_id}")
async def workflow_update(workflow_id: str, payload: WorkflowUpdate) -> dict[str, Any]:
    try:
        return update_workflow(workflow_id, payload.model_dump(exclude_unset=True))
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.delete("/workflows/{workflow_id}")
async def workflow_delete(workflow_id: str) -> dict[str, bool]:
    try:
        deleted = delete_workflow(workflow_id)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return {"deleted": True}


@router.post("/workflows/{workflow_id}/run", status_code=201)
async def workflow_run_start(workflow_id: str, payload: WorkflowRunCreate) -> dict[str, Any]:
    try:
        return start_workflow_run(workflow_id, context=payload.context)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.get("/workflows/{workflow_id}/runs")
async def workflow_run_list(
    workflow_id: str,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_workflow_runs(workflow_id=workflow_id, limit=limit)


@router.get("/workflow-runs")
async def workflow_runs_index(
    workflow_id: str | None = Query(default=None, max_length=80),
    project_id: str | None = Query(default=None, max_length=80),
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_workflow_runs(workflow_id=workflow_id, project_id=project_id, status=status, limit=limit)


@router.get("/workflow-runs/{run_id}")
async def workflow_run_detail(run_id: str) -> dict[str, Any]:
    try:
        return get_workflow_run(run_id)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.post("/workflow-runs/{run_id}/cancel")
async def workflow_run_cancel(run_id: str) -> dict[str, Any]:
    try:
        return await cancel_workflow_run(run_id)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc


@router.post("/workflow-runs/{run_id}/resume")
async def workflow_run_resume(run_id: str, payload: WorkflowResumeRequest) -> dict[str, Any]:
    try:
        get_workflow_run(run_id)
        await process_pending_workflow_approvals(run_id)
        return get_workflow_run(run_id)
    except WorkflowError as exc:
        raise _workflow_http(exc) from exc
