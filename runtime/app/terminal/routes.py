"""Terminal status, history, and approval-gated execution API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.terminal.schemas import TerminalExecuteRequest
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
