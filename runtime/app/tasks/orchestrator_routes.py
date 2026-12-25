"""Read-only local orchestrator planning API."""
from __future__ import annotations
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.tasks.orchestrator import PlanValidationError, create_local_plan
from app.projects.service import ProjectNotFoundError
from app.tasks.orchestrator_store import (PlanNotFoundError, PlanStateConflictError, approve_plan, cancel_plan, get_plan, list_plans, save_plan)
router = APIRouter(prefix="/api/v1/orchestrator", tags=["orchestrator"])

class PlanRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    provider: Literal["ollama", "openai_compatible"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    project_id: str | None = Field(default=None, min_length=1, max_length=100)
@router.post("/plan")
async def create_plan(payload: PlanRequest) -> dict:
    """Generate a validated dependency graph; this endpoint never executes nodes."""
    try:
        plan = await create_local_plan(payload.prompt, preferred_provider=payload.provider,
                                        model_name=payload.model, project_id=payload.project_id)
        return save_plan(plan)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except PlanValidationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502,
                            detail="Local planning failed. Check the selected model provider.") from exc


@router.get("/plans")
async def list_plan_records(limit: int = 50) -> list[dict]:
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 100.")
    return list_plans(limit)


@router.get("/plans/{plan_id}")
async def get_plan_record(plan_id: str) -> dict:
    try:
        return get_plan(plan_id)
    except PlanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Plan not found.") from exc


@router.post("/plans/{plan_id}/approve")
async def approve_plan_record(plan_id: str) -> dict:
    try:
        return approve_plan(plan_id)
    except PlanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Plan not found.") from exc
    except PlanStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/plans/{plan_id}/cancel")
async def cancel_plan_record(plan_id: str) -> dict:
    try:
        return cancel_plan(plan_id)
    except PlanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Plan not found.") from exc
    except PlanStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


from app.providers.registry import route_local_model
from app.tasks.orchestrator_execution import launch_run, relaunch_run, cancel_run_execution
from app.tasks.orchestrator_run_store import (
    RunNotFoundError, RunStateConflictError, cancel_run, create_run,
    get_plan_run, get_run, retry_run,
)


@router.post("/plans/{plan_id}/execute", status_code=202)
async def execute_approved_plan(plan_id: str) -> dict:
    try:
        plan = get_plan(plan_id)
        if plan["status"] != "approved":
            raise HTTPException(status_code=409, detail="Approve this plan before starting agents.")
        route = await route_local_model(task_type="agent")
        run = create_run(plan_id, route["provider"], route["model"])
        launch_run(run["id"])
        return run
    except PlanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Plan not found.") from exc
    except (PlanStateConflictError, RunStateConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/plans/{plan_id}/run")
async def get_plan_run_record(plan_id: str) -> dict:
    try:
        get_plan(plan_id)
        run = get_plan_run(plan_id)
        if run is None:
            raise HTTPException(status_code=404, detail="This plan has no execution run.")
        return run
    except PlanNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Plan not found.") from exc


@router.get("/runs/{run_id}")
async def get_run_record(run_id: str) -> dict:
    try:
        return get_run(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Execution run not found.") from exc


@router.post("/runs/{run_id}/cancel")
async def cancel_run_record(run_id: str) -> dict:
    try:
        updated = cancel_run(run_id)
        cancel_run_execution(run_id)
        return updated
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Execution run not found.") from exc
    except RunStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/runs/{run_id}/retry", status_code=202)
async def retry_agent_run(run_id: str) -> dict:
    try:
        updated = retry_run(run_id)
        await relaunch_run(run_id)
        return updated
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Execution run not found.") from exc
    except RunStateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
