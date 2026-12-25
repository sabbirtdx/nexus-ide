"""Project-scoped, approval-gated local terminal execution API."""
from __future__ import annotations
from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from app.projects.service import ProjectNotFoundError
from app.tasks.proposals import ProposalNotFoundError
from app.tasks.terminal_execution import (
    InvalidTerminalCommandError, SandboxUnavailableError,
    TerminalExecutionNotFoundError, TerminalExecutionStateError,
    approve_execution, cancel_execution, create_execution, get_execution,
    launch_execution, list_executions, sandbox_capability,
)

router = APIRouter(tags=["terminal"])

class TerminalCommandRequest(BaseModel):
    command: str = Field(min_length=1, max_length=4096)
    proposal_id: str | None = Field(default=None, min_length=1, max_length=100)

@router.get("/api/v1/terminal/capabilities")
async def get_terminal_capabilities() -> dict:
    return sandbox_capability()

@router.get("/api/v1/terminal/commands")
async def get_terminal_commands(
    project_id: str | None = Query(default=None, min_length=1, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    try:
        return list_executions(project_id, limit)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc

@router.post("/api/v1/projects/{project_id}/terminal/commands", status_code=201)
async def submit_terminal_command(project_id: str, payload: TerminalCommandRequest) -> dict:
    try:
        return create_execution(project_id, payload.command, payload.proposal_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Code proposal not found.") from exc
    except TerminalExecutionStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidTerminalCommandError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.get("/api/v1/terminal/commands/{execution_id}")
async def get_terminal_command(execution_id: str) -> dict:
    try:
        return get_execution(execution_id)
    except TerminalExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Command request not found.") from exc

@router.post("/api/v1/terminal/commands/{execution_id}/approve")
async def approve_terminal_command(execution_id: str) -> dict:
    try:
        return approve_execution(execution_id)
    except TerminalExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Command request not found.") from exc
    except TerminalExecutionStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.post("/api/v1/terminal/commands/{execution_id}/execute", status_code=202)
async def execute_terminal_command(execution_id: str) -> dict:
    try:
        launch_execution(execution_id)
        return get_execution(execution_id)
    except TerminalExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Command request not found.") from exc
    except TerminalExecutionStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.post("/api/v1/terminal/commands/{execution_id}/cancel")
async def cancel_terminal_command(execution_id: str) -> dict:
    try:
        return cancel_execution(execution_id)
    except TerminalExecutionNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Command request not found.") from exc
    except TerminalExecutionStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
