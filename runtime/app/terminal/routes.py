"""Terminal status, history, and approval-gated execution API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.terminal import interactive
from app.terminal.schemas import TerminalExecuteRequest, TerminalInputRequest, TerminalSessionRequest
from app.terminal.service import (
    SandboxUnavailableError,
    TerminalApprovalRequiredError,
    TerminalError,
    detect_sandbox,
    execute_command,
    get_terminal_run,
    get_terminal_status,
    list_terminal_runs,
)

router = APIRouter(prefix="/api/v1/terminal", tags=["terminal"])


@router.get("/status")
async def terminal_status() -> dict[str, Any]:
    return get_terminal_status()


@router.post("/status/probe")
async def terminal_probe() -> dict[str, Any]:
    detect_sandbox(force=True)
    return get_terminal_status()


@router.get("/runs")
async def terminal_runs(
    project_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_terminal_runs(project_id, limit)


@router.get("/runs/{run_id}")
async def terminal_run_detail(run_id: str) -> dict[str, Any]:
    try:
        return get_terminal_run(run_id)
    except TerminalError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/execute")
async def terminal_execute(payload: TerminalExecuteRequest) -> dict[str, Any]:
    try:
        return await execute_command(
            payload.project_id,
            payload.command,
            timeout_seconds=payload.timeout_seconds,
            approval_id=payload.approval_id,
        )
    except TerminalApprovalRequiredError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SandboxUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TerminalError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


def _session_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, TerminalApprovalRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, SandboxUnavailableError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, interactive.SessionNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, interactive.SessionLimitError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TerminalError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Unexpected session error.")


@router.post("/sessions")
async def terminal_session_create(payload: TerminalSessionRequest) -> dict:
    try:
        return await interactive.create_session(payload.project_id, payload.approval_id)
    except (TerminalError, SandboxUnavailableError) as exc:
        raise _session_http_error(exc) from exc


@router.get("/sessions")
async def terminal_sessions(
    project_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    return interactive.list_sessions(project_id, limit)


@router.get("/sessions/{session_id}")
async def terminal_session_detail(
    session_id: str,
    cursor: int = Query(default=0, ge=0),
) -> dict:
    try:
        return interactive.get_session(session_id, cursor)
    except TerminalError as exc:
        raise _session_http_error(exc) from exc


@router.get("/sessions/{session_id}/stream")
async def terminal_session_stream(session_id: str) -> StreamingResponse:
    try:
        # Validate before starting the stream so errors are plain JSON.
        interactive.get_session(session_id)
    except TerminalError as exc:
        raise _session_http_error(exc) from exc
    return StreamingResponse(
        interactive.stream_events(session_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/input")
async def terminal_session_input(session_id: str, payload: TerminalInputRequest) -> dict:
    try:
        return await interactive.send_input(session_id, payload.data)
    except TerminalError as exc:
        raise _session_http_error(exc) from exc


@router.delete("/sessions/{session_id}")
async def terminal_session_close(session_id: str) -> dict:
    try:
        return await interactive.close_session(session_id)
    except TerminalError as exc:
        raise _session_http_error(exc) from exc
