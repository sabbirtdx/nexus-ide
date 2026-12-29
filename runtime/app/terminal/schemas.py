"""Terminal API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TerminalExecuteRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=4000)
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    approval_id: str | None = Field(default=None, max_length=80)


class TerminalSessionRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    approval_id: str | None = Field(default=None, max_length=80)


class TerminalInputRequest(BaseModel):
    data: str = Field(min_length=1, max_length=4000)
