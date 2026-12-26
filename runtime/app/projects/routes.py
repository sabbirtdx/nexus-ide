"""Project registry API."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status

from app.auth.principal import get_principal
from app.projects.schemas import ProjectCreate, ProjectResponse
from app.projects.service import ProjectNotFoundError, create_project, get_project, list_projects

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("", response_model=list[ProjectResponse])
async def list_project_records(request: Request) -> list[dict[str, object]]:
    principal = get_principal(request)
    if principal.kind == "user" and principal.role != "admin":
        return list_projects(owner_id=principal.user_id)
    return list_projects()


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project_record(payload: ProjectCreate, request: Request) -> dict[str, object]:
    principal = get_principal(request)
    owner_id = principal.user_id if principal.kind == "user" else None
    try:
        return create_project(payload.name, payload.description, owner_id=owner_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project_record(project_id: UUID) -> dict[str, str]:
    try:
        return get_project(str(project_id))
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
