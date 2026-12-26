"""Schemas for approval requests."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ApprovalCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=60)
    subject_id: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=500)
    payload: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecision(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=500)
