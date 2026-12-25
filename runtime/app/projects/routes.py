"""Project registry API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.projects.schemas import ProjectCreate, ProjectResponse
from app.projects.service import ProjectNotFoundError, create_project, get_project, list_projects

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("", response_model=list[ProjectResponse])
async def list_project_records() -> list[dict[str, str]]:
    return list_projects()


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project_record(payload: ProjectCreate) -> dict[str, str]:
    try:
        return create_project(payload.name, payload.description)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project_record(project_id: UUID) -> dict[str, str]:
    try:
        return get_project(str(project_id))
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
