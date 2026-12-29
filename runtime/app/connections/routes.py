"""Connections API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.connections.schemas import (
    GitHubBranchRequest,
    GitHubCommitRequest,
    GitHubConnectRequest,
    GitHubPullRequest,
)
from app.connections.service import (
    ConnectionApprovalRequiredError,
    ConnectionError_,
    ConnectionValidationError,
    connect_github,
    connections_overview,
    disconnect_github,
    github_commit_file,
    github_create_branch,
    github_create_pull_request,
    github_requirements,
    list_github_repos,
    test_github,
)

router = APIRouter(prefix="/api/v1/connections", tags=["connections"])


def _conn_http(exc: Exception) -> HTTPException:
    if isinstance(exc, ConnectionApprovalRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ConnectionValidationError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ConnectionError_):
        message = str(exc)
        status = 400 if "not connected" in message.lower() or "provide a valid" in message.lower() else 502
        return HTTPException(status_code=status, detail=message)
    return HTTPException(status_code=500, detail="Connection operation failed.")


@router.get("")
async def connections_index() -> dict[str, Any]:
    return connections_overview()


@router.get("/github/requirements")
async def github_disconnect_requirements() -> dict[str, Any]:
    return github_requirements()


@router.post("/github/connect")
async def github_connect(payload: GitHubConnectRequest) -> dict[str, Any]:
    try:
        return await connect_github(payload.token)
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.post("/github/test")
async def github_test() -> dict[str, Any]:
    try:
        return await test_github()
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.get("/github/repos")
async def github_repos(limit: int = Query(default=30, ge=1, le=50)) -> dict[str, Any]:
    try:
        return await list_github_repos(limit)
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.post("/github/branches")
async def github_branch(payload: GitHubBranchRequest) -> dict[str, Any]:
    try:
        return await github_create_branch(
            payload.repo, payload.branch, payload.base, payload.approval_id
        )
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.post("/github/commits")
async def github_commit(payload: GitHubCommitRequest) -> dict[str, Any]:
    try:
        return await github_commit_file(
            payload.repo,
            payload.path,
            payload.message,
            payload.content,
            payload.branch,
            sha=payload.sha,
            approval_id=payload.approval_id,
        )
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.post("/github/pulls")
async def github_pull(payload: GitHubPullRequest) -> dict[str, Any]:
    try:
        return await github_create_pull_request(
            payload.repo,
            payload.title,
            payload.head,
            payload.base,
            payload.body,
            payload.approval_id,
        )
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc


@router.delete("/github")
async def github_disconnect(approval_id: str | None = Query(default=None, max_length=80)) -> dict[str, Any]:
    try:
        return disconnect_github(approval_id)
    except ConnectionError_ as exc:
        raise _conn_http(exc) from exc
