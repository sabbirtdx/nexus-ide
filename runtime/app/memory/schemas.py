"""Memory API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MemoryCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=100_000)
    kind: str = Field(default="note", max_length=40)
    tags: list[str] = Field(default_factory=list, max_length=20)
    source: str = Field(default="", max_length=300)


class MemoryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=100_000)
    kind: str | None = Field(default=None, max_length=40)
    tags: list[str] | None = Field(default=None, max_length=20)
    source: str | None = Field(default=None, max_length=300)


class MemoryIndexRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
