"""Router request schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RouterSettingsUpdate(BaseModel):
    local_first: bool | None = None
    preferred_providers: list[str] | None = None
    allowed_providers: list[str] | None = None
    blocked_providers: list[str] | None = None
    allowed_models: list[str] | None = None
    blocked_models: list[str] | None = None
    require_tested_providers: bool | None = None


class RouterSelectRequest(BaseModel):
    task_type: str = Field(default="general", max_length=40)
    mode: Literal["free", "pro"] = "pro"
    project_id: str | None = Field(default=None, max_length=80)
    required_context: int = Field(default=0, ge=0, le=10_000_000)
    requires_tools: bool = False
    manual_provider: str | None = Field(default=None, max_length=80)
    manual_model: str | None = Field(default=None, max_length=200)
