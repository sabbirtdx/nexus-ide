"""Schemas for OpenCode ACP endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.opencode_acp.service import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_PROMPT_CHARS,
    MAX_TIMEOUT_SECONDS,
    MIN_TIMEOUT_SECONDS,
)


class OpenCodeApprovalRequirementsRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)


class OpenCodeSessionCreateRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)
    approval_id: str | None = Field(default=None, max_length=80)
    timeout_seconds: int = Field(
        default=DEFAULT_TIMEOUT_SECONDS,
        ge=MIN_TIMEOUT_SECONDS,
        le=MAX_TIMEOUT_SECONDS,
    )
