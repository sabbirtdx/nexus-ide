"""Request and response schemas for accounts and sessions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Role = Literal["admin", "editor", "viewer"]


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=33)
    password: str = Field(min_length=10, max_length=256)
    role: Role = "editor"
    display_name: str = Field(default="", max_length=80)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    role: Role | None = None
    password: str | None = Field(default=None, min_length=10, max_length=256)
    disabled: bool | None = None


class UserResponse(BaseModel):
    id: str
    username: str
    display_name: str
    role: Role
    disabled: bool
    created_at: str
    updated_at: str


class SessionResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: str
    user: UserResponse


class AuthStatusResponse(BaseModel):
    accounts_enabled: bool
    user_count: int
    roles: list[str]
    session_ttl_hours: int


class MeResponse(BaseModel):
    kind: str
    role: str
    user_id: str | None = None
    username: str | None = None
    can_write: bool


class DeletedResponse(BaseModel):
    deleted: bool
    id: str


class RevokedResponse(BaseModel):
    revoked: int
