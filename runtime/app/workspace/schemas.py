"""Response models for read-only workspace operations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class WorkspaceEntry(BaseModel):
    name: str
    path: str
    kind: Literal["directory", "file"]
    size_bytes: int | None
    modified_at: str


class WorkspaceListing(BaseModel):
    project_id: str
    current_path: str
    parent_path: str | None
    entries: list[WorkspaceEntry]
    truncated: bool


class WorkspaceFileContent(BaseModel):
    project_id: str
    path: str
    size_bytes: int
    content: str
    encoding: Literal["utf-8"] = "utf-8"
