"""Backup API schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class BackupCreateRequest(BaseModel):
    include_secrets: bool = False
    passphrase: str | None = Field(default=None, min_length=10, max_length=200)


class BackupPassphraseRequest(BaseModel):
    passphrase: str | None = Field(default=None, max_length=200)


class BackupRestoreRequest(BaseModel):
    approval_id: str = Field(min_length=1, max_length=80)
    scope: Literal["all", "project"] = "all"
    project_id: str | None = Field(default=None, max_length=80)
    passphrase: str | None = Field(default=None, max_length=200)


class BackupSettingsUpdate(BaseModel):
    auto_enabled: bool | None = None
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    retention_count: int | None = Field(default=None, ge=1, le=50)
