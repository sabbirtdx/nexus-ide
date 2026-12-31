"""Autonomous run API schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RunCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    goal: str = Field(min_length=4, max_length=4000)
    mode: Literal["quick", "full"] = "full"
    model_mode: Literal["free", "pro"] = "free"
    chat_id: str | None = Field(default=None, max_length=80)
