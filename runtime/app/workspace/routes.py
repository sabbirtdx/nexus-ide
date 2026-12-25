"""Project workspace file APIs with hash-guarded saves."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from app.projects.service import ProjectNotFoundError
from app.workspace.schemas import (
    WorkspaceFileContent,
    WorkspaceFileWriteRequest,
    WorkspaceFileWriteResponse,
    WorkspaceListing,
)
from app.workspace.service import (
    InvalidWorkspacePathError,
    UnsupportedTextFileError,
    WorkspaceEntryNotFoundError,
    WorkspaceFileTooLargeError,
    WorkspaceConflictError,
    list_workspace_entries,
    read_workspace_text_file,
    write_workspace_text_file,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/files", tags=["workspace"])


@router.get("", response_model=WorkspaceListing)
async def list_project_files(
    project_id: UUID,
    path: str = Query(default="", max_length=500),
) -> dict:
    try:
        return list_workspace_entries(str(project_id), path)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except WorkspaceEntryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidWorkspacePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/content", response_model=WorkspaceFileContent)
async def read_project_file(
    project_id: UUID,
    path: str = Query(..., min_length=1, max_length=500),
) -> dict:
    try:
        return read_workspace_text_file(str(project_id), path)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except WorkspaceEntryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidWorkspacePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WorkspaceFileTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except UnsupportedTextFileError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc


@router.put("/content", response_model=WorkspaceFileWriteResponse)
async def write_project_file(
    project_id: UUID,
    payload: WorkspaceFileWriteRequest,
) -> dict:
    try:
        return write_workspace_text_file(
            str(project_id),
            payload.path,
            payload.content,
            payload.expected_sha256,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except WorkspaceEntryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidWorkspacePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WorkspaceFileTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except WorkspaceConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
