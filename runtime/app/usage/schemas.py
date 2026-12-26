"""Usage and budget request schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class BudgetUpdate(BaseModel):
    scope: str = Field(pattern=r"^(global|project|task)$")
    scope_id: str = Field(default="global", max_length=120)
    limit_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    limit_tokens: int | None = Field(default=None, ge=0, le=10_000_000_000)
