"""Resolved request principal attached by the access middleware."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request

ROLE_ADMIN = "admin"
ROLE_EDITOR = "editor"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_EDITOR, ROLE_VIEWER)


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is making the request.

    kind: "local" (trusted loopback operator), "service" (env bearer token),
    or "user" (signed-in account session).
    """

    kind: str
    role: str
    user_id: str | None = None
    username: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def can_write(self) -> bool:
        return self.role in {ROLE_ADMIN, ROLE_EDITOR}

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "role": self.role,
            "user_id": self.user_id,
            "username": self.username,
            "can_write": self.can_write,
        }


LOCAL_ADMIN = Principal(kind="local", role=ROLE_ADMIN, username="local-user")
SERVICE_ADMIN = Principal(kind="service", role=ROLE_ADMIN, username="access-token")
SERVICE_READ = Principal(kind="service", role=ROLE_VIEWER, username="read-token")


def get_principal(request: Request) -> Principal:
    """Return the middleware-resolved principal (loopback admin fallback)."""
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, Principal) else LOCAL_ADMIN
