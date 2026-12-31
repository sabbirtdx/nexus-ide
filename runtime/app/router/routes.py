"""Model router settings and selection preview API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.projects.service import ProjectNotFoundError, get_project
from app.router.schemas import RouterSelectRequest, RouterSettingsUpdate
from app.router.service import RouterError, get_settings, select_model, update_settings

router = APIRouter(prefix="/api/v1/router", tags=["router"])


@router.get("/settings")
async def read_router_settings() -> dict[str, Any]:
    return get_settings()


@router.put("/settings")
async def write_router_settings(payload: RouterSettingsUpdate) -> dict[str, Any]:
    try:
        return update_settings(payload.model_dump(exclude_unset=True))
    except RouterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/select")
async def preview_model_selection(payload: RouterSelectRequest) -> dict[str, Any]:
    if payload.project_id:
        try:
            get_project(payload.project_id)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc
    return select_model(
        task_type=payload.task_type,
        mode=payload.mode,
        project_id=payload.project_id,
        required_context=payload.required_context,
        requires_tools=payload.requires_tools,
        manual_provider=payload.manual_provider,
        manual_model=payload.manual_model,
    )
