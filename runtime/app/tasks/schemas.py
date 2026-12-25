"""Request and response models for persistent task operations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


TaskStatus = Literal[
    "awaiting_approval", "queued", "running", "succeeded", "failed", "cancelled"
]


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=20_000)
    project_id: str | None = None


class TaskResponse(BaseModel):
    id: str
    title: str
    prompt: str
    status: TaskStatus
    project_id: str | None
    created_at: str
    updated_at: str
    result: str | None = None
    execution_provider: str | None = None
    execution_model: str | None = None
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class TaskEventResponse(BaseModel):
    id: int
    event_type: str
    from_status: str | None
    to_status: str
    message: str
    created_at: str


class TaskDetailResponse(TaskResponse):
    events: list[TaskEventResponse]



class CodeProposalResponse(BaseModel):
    id: str
    task_id: str | None = None
    run_id: str | None = None
    project_id: str
    path: str
    original_sha256: str | None
    original_content: str
    proposed_content: str
    status: Literal["pending", "approved", "applied", "rejected", "conflict"]
    applied_sha256: str | None
    created_at: str
    updated_at: str
