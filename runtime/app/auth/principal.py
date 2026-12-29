"""Resolved request principal and request-scoped ownership context."""

from __future__ import annotations

from contextvars import ContextVar, Token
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

_current_principal: ContextVar[Principal | None] = ContextVar(
    "nexus_current_principal", default=None
)


def get_principal(request: Request) -> Principal:
    """Return the middleware-resolved principal (loopback admin fallback)."""
    principal = getattr(request.state, "principal", None)
    return principal if isinstance(principal, Principal) else LOCAL_ADMIN


def current_principal() -> Principal | None:
    """Return the request principal propagated to services, if any."""
    return _current_principal.get()


def set_current_principal(principal: Principal | None) -> Token[Principal | None]:
    """Bind a principal to the current request context."""
    return _current_principal.set(principal)


def reset_current_principal(token: Token[Principal | None]) -> None:
    """Restore the previous request principal context."""
    _current_principal.reset(token)


def owner_scope_id() -> str | None:
    """Return the user id a non-admin account session is restricted to.

    Local/service principals and admin sessions are unscoped. Background jobs
    started outside a request also run unscoped; callers that create a task
    from an account request must only act on resources already authorized.
    """
    principal = current_principal()
    if principal is None or principal.kind != "user" or principal.is_admin:
        return None
    return principal.user_id or ""


def acting_user_id() -> str | None:
    """Return the signed-in account id (including admins) for ownership stamps."""
    principal = current_principal()
    if principal is None or principal.kind != "user":
        return None
    return principal.user_id


def owner_allowed(owner_id: str | None) -> bool:
    """Whether the current principal may access a record with this owner."""
    scope = owner_scope_id()
    return scope is None or (owner_id is not None and owner_id == scope)


def can_view_secret_metadata() -> bool:
    """Only admin principals may see masked credential hints and profiles."""
    principal = current_principal()
    return principal is None or principal.is_admin
