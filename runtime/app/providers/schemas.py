"""Provider configuration request schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProviderUpdate(BaseModel):
    enabled: bool | None = None
    base_url: str | None = Field(default=None, max_length=500)
    default_model: str | None = Field(default=None, max_length=200)
    api_key: str | None = Field(default=None, max_length=1000)
    clear_api_key: bool | None = None
    paid_opt_in: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=1000)

class ProviderChatTest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    message: str = Field(
        default="Reply with exactly: NEXUS provider test OK.",
        min_length=1,
        max_length=500,
    )


class ProviderGenerationTest(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    approval_id: str | None = Field(default=None, max_length=100)
