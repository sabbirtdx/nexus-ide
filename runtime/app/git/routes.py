"""Read-only local Git inspection API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.git.service import GitInspectionError, git_branches, git_diff, git_status

router = APIRouter(prefix="/api/v1/git", tags=["git"])


def _git_http(exc: Exception) -> HTTPException:
    if isinstance(exc, GitInspectionError):
        message = str(exc)
        status = 404 if "Project was not found" in message else 409
        return HTTPException(status_code=status, detail=message)
    return HTTPException(status_code=500, detail="Git inspection failed safely.")


@router.get("/projects/{project_id}/status")
async def project_git_status(project_id: str) -> dict[str, Any]:
    try:
        return await git_status(project_id)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.get("/projects/{project_id}/branches")
async def project_git_branches(project_id: str) -> dict[str, Any]:
    try:
        return await git_branches(project_id)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.get("/projects/{project_id}/diff")
async def project_git_diff(
    project_id: str,
    staged: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await git_diff(project_id, staged=staged)
    except Exception as exc:
        raise _git_http(exc) from exc
