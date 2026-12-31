"""OpenCode ACP status, diagnostics, and session API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.opencode_acp import service
from app.opencode_acp.isolation import OpenCodeWorkspaceError
from app.opencode_acp.schemas import (
    OpenCodeApprovalRequirementsRequest,
    OpenCodeSessionCreateRequest,
)

router = APIRouter(prefix="/api/v1/opencode", tags=["opencode"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, service.OpenCodeApprovalRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, service.OpenCodeNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (service.OpenCodeLimitError, service.OpenCodeUnavailableError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (service.OpenCodeValidationError, service.OpenCodeError, OpenCodeWorkspaceError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Unexpected OpenCode ACP error.")


@router.get("/status")
async def opencode_status() -> dict[str, Any]:
    return await service.get_status()


@router.post("/diagnose")
async def opencode_diagnose() -> dict[str, Any]:
    return await service.diagnose()


@router.post("/sessions/approval-requirements")
async def opencode_approval_requirements(
    payload: OpenCodeApprovalRequirementsRequest,
) -> dict[str, Any]:
    try:
        return service.approval_requirements(payload.project_id, payload.prompt)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.post("/sessions")
async def opencode_session_create(payload: OpenCodeSessionCreateRequest) -> dict[str, Any]:
    try:
        return await service.create_session(
            payload.project_id,
            payload.prompt,
            payload.approval_id,
            timeout_seconds=payload.timeout_seconds,
        )
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/sessions")
async def opencode_sessions(
    project_id: str | None = Query(default=None, max_length=80),
) -> list[dict[str, Any]]:
    return service.list_sessions(project_id)


@router.get("/sessions/{session_id}")
async def opencode_session_detail(
    session_id: str,
    after_id: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        return service.get_session(session_id, after_id=after_id, include_events=True)
    except Exception as exc:
        raise _http_error(exc) from exc


@router.get("/sessions/{session_id}/stream")
async def opencode_session_stream(
    session_id: str,
    after_id: int = Query(default=0, ge=0),
) -> StreamingResponse:
    try:
        service.get_session(session_id, include_events=False)
    except Exception as exc:
        raise _http_error(exc) from exc
    return StreamingResponse(
        service.stream_session_events(session_id, after_id=after_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/cancel")
async def opencode_session_cancel(session_id: str) -> dict[str, Any]:
    try:
        return await service.cancel_session(session_id, reason="Cancelled by user from the Agents page.")
    except Exception as exc:
        raise _http_error(exc) from exc
