"""Request and response models for project workspace operations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SHA256_PATTERN = r"^[a-fA-F0-9]{64}$"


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
    expected_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)


class WorkspaceFileWriteResponse(BaseModel):
    project_id: str
    path: str
    size_bytes: int
    sha256: str
    created: bool


class WorkspaceDirectoryCreateRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)


class WorkspaceDirectoryResponse(BaseModel):
    project_id: str
    path: str
    kind: Literal["directory"] = "directory"


class WorkspaceFileDeleteRequest(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    expected_sha256: str = Field(pattern=SHA256_PATTERN)
    approval_id: str = Field(min_length=1, max_length=80)


class WorkspaceFileDeleteResponse(BaseModel):
    project_id: str
    path: str
    sha256: str
    deleted: bool


class WorkspaceFileRenameRequest(BaseModel):
    from_path: str = Field(min_length=1, max_length=500)
    to_path: str = Field(min_length=1, max_length=500)
    expected_sha256: str = Field(pattern=SHA256_PATTERN)
    approval_id: str = Field(min_length=1, max_length=80)


class WorkspaceFileRenameResponse(BaseModel):
    project_id: str
    from_path: str
    path: str
    sha256: str
    renamed: bool


class WorkspaceSearchMatch(BaseModel):
    path: str
    line: int
    kind: Literal["path", "content"]
    text: str


class WorkspaceSearchResponse(BaseModel):
    project_id: str
    query: str
    matches: list[WorkspaceSearchMatch]
    scanned_files: int
    truncated: bool


class WorkspaceFileDiffResponse(BaseModel):
    project_id: str
    from_path: str
    to_path: str
    lines_added: int
    lines_removed: int
    diff: list[str]


class WorkspaceImportRequest(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)


class WorkspaceImportResponse(BaseModel):
    project_id: str
    source_path: str
    imported: int
    skipped: list[str]
    total_bytes: int = 0
