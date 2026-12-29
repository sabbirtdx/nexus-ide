"""Marketplace request schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PluginInstallRequest(BaseModel):
    approval_id: str | None = None


class PluginPermissionCreate(BaseModel):
    subject_type: Literal["agent_role", "project"]
    subject_id: str = Field(min_length=1, max_length=80)
    tool_name: str = Field(min_length=1, max_length=120)
    permission: Literal["allow", "deny"]
