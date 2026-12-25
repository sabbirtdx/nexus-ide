"""Read-only local orchestrator planning API."""
from __future__ import annotations
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.tasks.orchestrator import PlanValidationError, create_local_plan
from app.tasks.orchestrator_store import (PlanNotFoundError, PlanStateConflictError, approve_plan, cancel_plan, get_plan, list_plans, save_plan)
router = APIRouter(prefix="/api/v1/orchestrator", tags=["orchestrator"])

class PlanRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    provider: Literal["ollama", "openai_compatible"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
@router.post("/plan")
async def create_plan(payload: PlanRequest) -> dict:
    """Generate a validated dependency graph; this endpoint never executes nodes."""
    try:
        plan = await create_local_plan(payload.prompt, preferred_provider=payload.provider,
                                        model_name=payload.model)
        return save_plan(plan)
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
