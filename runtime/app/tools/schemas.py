"""Tool permission API schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ToolPermissionCreate(BaseModel):
    subject_type: Literal["agent_role", "project"]
    subject_id: str = Field(min_length=1, max_length=80)
    tool_name: str = Field(min_length=1, max_length=120)
    permission: Literal["allow", "deny"]
    scope: dict[str, Any] = Field(default_factory=dict)
