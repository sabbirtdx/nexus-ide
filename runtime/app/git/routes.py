"""Read-only local Git inspection API."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.git.service import (
    GitApprovalRequiredError,
    GitInspectionError,
    git_branches,
    git_commit,
    git_commit_preview,
    git_diff,
    git_push,
    git_push_preview,
    git_remotes,
    git_status,
)

router = APIRouter(prefix="/api/v1/git", tags=["git"])


class GitCommitPreviewRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)


class GitCommitRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    approval_id: str = Field(min_length=1, max_length=80)


class GitPushPreviewRequest(BaseModel):
    remote: str = Field(min_length=1, max_length=64)


class GitPushRequest(BaseModel):
    remote: str = Field(min_length=1, max_length=64)
    approval_id: str = Field(min_length=1, max_length=80)


def _git_http(exc: Exception) -> HTTPException:
    if isinstance(exc, GitApprovalRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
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



@router.post("/projects/{project_id}/commit/preview")
async def project_git_commit_preview(project_id: str, payload: GitCommitPreviewRequest) -> dict[str, Any]:
    try:
        return await git_commit_preview(project_id, payload.message)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.post("/projects/{project_id}/commit")
async def project_git_commit(project_id: str, payload: GitCommitRequest) -> dict[str, Any]:
    try:
        return await git_commit(project_id, payload.message, payload.approval_id)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.get("/projects/{project_id}/remotes")
async def project_git_remotes(project_id: str) -> dict[str, Any]:
    try:
        return await git_remotes(project_id)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.post("/projects/{project_id}/push/preview")
async def project_git_push_preview(project_id: str, payload: GitPushPreviewRequest) -> dict[str, Any]:
    try:
        return await git_push_preview(project_id, payload.remote)
    except Exception as exc:
        raise _git_http(exc) from exc


@router.post("/projects/{project_id}/push")
async def project_git_push(project_id: str, payload: GitPushRequest) -> dict[str, Any]:
    try:
        return await git_push(project_id, payload.remote, payload.approval_id)
    except Exception as exc:
        raise _git_http(exc) from exc
