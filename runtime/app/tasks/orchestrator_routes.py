"""Read-only local orchestrator planning API."""
from __future__ import annotations
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.tasks.orchestrator import PlanValidationError, create_local_plan
router = APIRouter(prefix="/api/v1/orchestrator", tags=["orchestrator"])
class PlanRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    provider: Literal["ollama", "openai_compatible"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
@router.post("/plan")
async def create_plan(payload: PlanRequest) -> dict:
    """Generate a validated dependency graph; this endpoint never executes nodes."""
    try:
        return await create_local_plan(payload.prompt, preferred_provider=payload.provider,
                                        model_name=payload.model)
    except PlanValidationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502,
                            detail="Local planning failed. Check the selected model provider.") from exc
