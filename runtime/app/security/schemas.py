"""Security Center API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GlobalStopRequest(BaseModel):
    reason: str = Field(default="", max_length=300)
