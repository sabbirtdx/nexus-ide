"""MCP API schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class McpServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    transport: Literal["stdio", "http"] = "stdio"
    command: str = Field(default="", max_length=400)
    args: list[str] = Field(default_factory=list, max_length=50)
    url: str = Field(default="", max_length=500)
    enabled: bool = False


class McpServerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    command: str | None = Field(default=None, max_length=400)
    args: list[str] | None = Field(default=None, max_length=50)
    url: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class McpConnectRequest(BaseModel):
    approval_id: str | None = Field(default=None, max_length=80)


class McpToolCallRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    approval_id: str | None = Field(default=None, max_length=80)
