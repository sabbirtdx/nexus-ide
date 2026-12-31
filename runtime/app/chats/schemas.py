"""Chat request schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ChatCreate(BaseModel):
    project_id: str | None = Field(default=None, max_length=80)
    title: str | None = Field(default=None, max_length=80)


class ChatTitleUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=32_000)
    provider_id: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=200)
    mode: Literal["free", "pro"] = "pro"
    approval_id: str | None = Field(default=None, max_length=80)
