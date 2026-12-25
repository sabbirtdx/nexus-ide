"""Request and response models for project workspace operations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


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
    sha256: str
    encoding: Literal["utf-8"] = "utf-8"


class WorkspaceFileWriteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    content: str = Field(max_length=1_048_576)
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")


class WorkspaceFileWriteResponse(BaseModel):
    project_id: str
    path: str
    size_bytes: int
    sha256: str
    created: bool
