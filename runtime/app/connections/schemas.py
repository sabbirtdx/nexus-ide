"""Connection API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GitHubConnectRequest(BaseModel):
    token: str = Field(min_length=1, max_length=500)


class GitHubBranchRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    branch: str = Field(min_length=1, max_length=200)
    base: str = Field(min_length=1, max_length=200)
    approval_id: str | None = Field(default=None, max_length=80)


class GitHubCommitRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    path: str = Field(min_length=1, max_length=500)
    message: str = Field(min_length=1, max_length=1000)
    content: str = Field(min_length=0, max_length=700_000)
    branch: str = Field(min_length=1, max_length=200)
    sha: str | None = Field(default=None, max_length=80)
    approval_id: str | None = Field(default=None, max_length=80)


class GitHubPullRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    head: str = Field(min_length=1, max_length=200)
    base: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=4000)
    approval_id: str | None = Field(default=None, max_length=80)
