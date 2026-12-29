"""Approval-gated local development preview API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.preview.service import (
    PreviewApprovalRequiredError,
    PreviewError,
    PreviewLimitError,
    PreviewNotFoundError,
    get_preview_logs,
    list_preview_servers,
    preview_start_plan,
    start_preview_server,
    stop_preview_server,
)
from app.projects.service import ProjectNotFoundError
from app.terminal.service import SandboxUnavailableError

router = APIRouter(prefix="/api/v1/preview", tags=["preview"])


class PreviewStartRequest(BaseModel):
    port: int = Field(ge=43100, le=43149)
    approval_id: str = Field(min_length=1, max_length=80)


def _preview_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PreviewApprovalRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (SandboxUnavailableError, PreviewLimitError, PreviewError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (PreviewNotFoundError, ProjectNotFoundError)):
        return HTTPException(status_code=404, detail="Preview server or project not found.")
    return HTTPException(status_code=500, detail="Unexpected preview error.")


@router.get("/projects/{project_id}/plan")
def project_preview_plan(project_id: str) -> dict[str, Any]:
    try:
        return preview_start_plan(project_id)
    except Exception as exc:
        raise _preview_http_error(exc) from exc


@router.post("/projects/{project_id}/servers")
async def project_preview_start(project_id: str, payload: PreviewStartRequest) -> dict[str, Any]:
    try:
        return await start_preview_server(project_id, payload.port, payload.approval_id)
    except Exception as exc:
        raise _preview_http_error(exc) from exc


@router.get("/projects/{project_id}/servers")
def project_preview_servers(project_id: str) -> dict[str, Any]:
    try:
        return list_preview_servers(project_id)
    except Exception as exc:
        raise _preview_http_error(exc) from exc


@router.get("/servers/{server_id}/logs")
def project_preview_logs(server_id: str, cursor: int = Query(default=0, ge=0)) -> dict[str, Any]:
    try:
        return get_preview_logs(server_id, cursor)
    except Exception as exc:
        raise _preview_http_error(exc) from exc


@router.delete("/servers/{server_id}")
async def project_preview_stop(server_id: str) -> dict[str, Any]:
    try:
        return await stop_preview_server(server_id)
    except Exception as exc:
        raise _preview_http_error(exc) from exc
