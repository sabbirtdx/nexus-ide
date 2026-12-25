"""Persistent task API routes."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from app.projects.service import ProjectNotFoundError
from app.tasks.schemas import TaskCreate, TaskDetailResponse, TaskResponse
from app.tasks.service import (
    TaskNotFoundError,
    TaskStateConflictError,
    approve_task,
    cancel_task,
    create_task,
    start_task,
    get_task,
    list_tasks,
)
from app.tasks.execution import cancel_execution, launch_task
from app.providers.registry import route_local_model

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskResponse])
async def list_task_records(limit: int = Query(default=50, ge=1, le=100)) -> list[dict]:
    return list_tasks(limit)


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def create_task_record(payload: TaskCreate) -> dict:
    try:
        return create_task(payload.title, payload.prompt, payload.project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{task_id}", response_model=TaskDetailResponse)
async def get_task_record(task_id: UUID) -> dict:
    try:
        return get_task(str(task_id))
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found.") from exc


@router.post("/{task_id}/approve", response_model=TaskResponse)
async def approve_task_record(task_id: UUID) -> dict:
    try:
        return approve_task(str(task_id))
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found.") from exc
    except TaskStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{task_id}/cancel", response_model=TaskResponse)
async def cancel_task_record(task_id: UUID) -> dict:
    try:
        updated = cancel_task(str(task_id))
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found.") from exc
    except TaskStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    cancel_execution(str(task_id))
    return updated


@router.post("/{task_id}/execute", response_model=TaskResponse, status_code=status.HTTP_202_ACCEPTED)
async def execute_task_record(task_id: UUID) -> dict:
    """Start one approved task using a discovered local model only."""
    try:
        task = get_task(str(task_id))
        if task["status"] != "queued":
            raise TaskStateConflictError(
                f"Only queued tasks can execute; current status is '{task['status']}'."
            )
        route = await route_local_model(task_type="chat")
        started = start_task(
            str(task_id),
            route["provider"],
            route["model"],
        )
        try:
            launch_task(str(task_id), route["provider"], route["model"])
        except Exception as exc:
            from app.tasks.service import fail_task

            fail_task(str(task_id), str(exc))
            raise HTTPException(
                status_code=500,
                detail="The local task could not be scheduled.",
            ) from exc
        return started
    except TaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found.") from exc
    except TaskStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
