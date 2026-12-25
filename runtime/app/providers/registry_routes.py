"""Unified local provider registry and model routing endpoints."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.providers.registry import discover_local_catalog, route_local_model

router = APIRouter(tags=["AI model registry"])


class LocalModelRouteRequest(BaseModel):
    task_type: Literal["chat", "coding", "reasoning"] = "chat"
    preferred_provider: Literal["ollama", "openai_compatible"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)


@router.get("/api/v1/providers")
async def local_provider_catalog() -> dict:
    return await discover_local_catalog()


@router.get("/api/v1/models")
async def local_model_catalog() -> dict:
    return await discover_local_catalog()


@router.post("/api/v1/models/route")
async def recommend_local_model(payload: LocalModelRouteRequest) -> dict:
    try:
        return await route_local_model(
            task_type=payload.task_type,
            preferred_provider=payload.preferred_provider,
            model_name=payload.model,
        )
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
