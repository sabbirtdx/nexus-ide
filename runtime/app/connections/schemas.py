"""Connection API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GitHubConnectRequest(BaseModel):
    token: str = Field(min_length=1, max_length=500)
