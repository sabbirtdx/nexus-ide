"""Workflow API schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class WorkflowCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    project_id: str | None = Field(default=None, max_length=80)
    steps: list[dict[str, Any]] = Field(min_length=1, max_length=30)
    schedule: dict[str, Any] | None = None


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    project_id: str | None = Field(default=None, max_length=80)
    steps: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=30)
    schedule: dict[str, Any] | None = None


class WorkflowRunCreate(BaseModel):
    context: dict[str, Any] = Field(default_factory=dict)


class WorkflowResumeRequest(BaseModel):
    approval_id: str | None = Field(default=None, max_length=80)
