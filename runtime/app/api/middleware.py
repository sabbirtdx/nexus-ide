"""HTTP middleware: security headers, access tokens, and per-IP rate limiting."""

from __future__ import annotations

import hmac
import ipaddress
import math
import os
import re
import time
from collections import deque

from app.auth.principal import (
    LOCAL_ADMIN,
    SERVICE_ADMIN,
    SERVICE_READ,
    Principal,
    reset_current_principal,
    set_current_principal,
)
from app.auth.service import resolve_session
from app.core.config import access_token, loopback_bypass_disabled, read_token, token_enforcement_active

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

DEFAULT_RATE_LIMIT_PER_MINUTE = 600
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
EXEMPT_PATHS = frozenset({"/api/v1/health", "/openapi.json"})
API_CSP = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
    "img-src 'none'; style-src 'none'; script-src 'none'"
)

# Sliding-window hit stamps keyed by client IP. Module-level so the limiter
# survives per-request middleware construction and can be reset explicitly.
_HITS: dict[str, deque[float]] = {}


def reset_rate_limit_state() -> None:
    """Clear recorded rate-limit windows (used by tests and config reloads)."""
    _HITS.clear()


def _rate_limit_setting(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(0, value)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach defensive headers to every response; strict CSP for API responses."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        # Workspace preview responses are framed by the frontend origin inside a
        # sandboxed iframe; they carry their own CSP with frame-ancestors (for
        # documents) and need no blanket deny/same-origin headers or API CSP.
        is_preview = "/files/preview/" in request.url.path
        if not is_preview:
            headers.setdefault("X-Frame-Options", "DENY")
            headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
            if request.url.path.startswith("/api/"):
                headers.setdefault("Content-Security-Policy", API_CSP)
        return response


LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1", "localhost"})
# A same-host reverse proxy connects from loopback but forwards external clients.
# Loopback peers sending any of these headers are never auto-trusted as the local
# operator; they must authenticate like any other remote peer.
_FORWARDED_HEADERS = frozenset(
    {
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-forwarded-port",
        "x-real-ip",
    }
)


def _peer_is_loopback(peer: str) -> bool:
    if peer in LOOPBACK_PEERS:
        return True
    try:
        return ipaddress.ip_address(peer).is_loopback
    except ValueError:
        return False


def _has_forwarded_headers(request: Request) -> bool:
    return any(name in request.headers for name in _FORWARDED_HEADERS)
# Non-API GET/HEAD paths may serve the built frontend bundle (static code only,
# no user data). Top-level browser navigation cannot attach a bearer header, so
# the SPA shell and its assets stay reachable in remote mode; every /api call
# still needs a valid token.
_STATIC_GUARDED_ONLY = frozenset({"/docs", "/openapi.json", "/redoc"})


def _is_public_static(request: Request) -> bool:
    path = request.url.path
    if request.method not in {"GET", "HEAD"}:
        return False
    if path.startswith("/api/") or path in _STATIC_GUARDED_ONLY:
        return False
    return True


# Public account endpoints reachable by remote browsers before authentication.
_PUBLIC_AUTH_ROUTES = frozenset({("POST", "/api/v1/auth/login"), ("GET", "/api/v1/auth/status")})
_PROJECT_PATH_RE = re.compile(
    r"^/api/v1/projects/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:/|$)"
)
# System administration, secrets-adjacent integrations, backups, audit logs, and
# user management are admin-only for every method.
_ADMIN_ONLY_PREFIXES = (
    "/api/v1/auth/users",
    "/api/v1/connections/github",
    "/api/v1/mcp",
    "/api/v1/backups",
    "/api/v1/security",
)
# (path prefix, mutating methods) allowed only for the admin role.
_ADMIN_ONLY_MUTATIONS = (
    ("/api/v1/providers", frozenset({"POST", "PUT", "PATCH", "DELETE"})),
    ("/api/v1/marketplace", frozenset({"POST", "PUT", "PATCH", "DELETE"})),
    ("/api/v1/router/settings", frozenset({"POST", "PUT", "PATCH", "DELETE"})),
    ("/api/v1/tools/permissions", frozenset({"POST", "PUT", "PATCH", "DELETE"})),
    ("/api/v1/usage/budgets", frozenset({"POST", "PUT", "PATCH", "DELETE"})),
)


def _is_public_auth(method: str, path: str) -> bool:
    return (method, path) in _PUBLIC_AUTH_ROUTES


def _matches_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def authorize_request(principal: Principal, method: str, path: str) -> tuple[int, str] | None:
    """Role-based method/path gate for authenticated session and token principals."""
    if any(_matches_prefix(path, prefix) for prefix in _ADMIN_ONLY_PREFIXES) and principal.role != "admin":
        return (403, "Admin role required for this operation.")
    if method in {"GET", "HEAD", "OPTIONS"}:
        return None
    if principal.role == "viewer":
        return (403, "Read-only access: this role cannot modify state.")
    if principal.role == "admin":
        return None
    for prefix, methods in _ADMIN_ONLY_MUTATIONS:
        if method in methods and _matches_prefix(path, prefix):
            return (403, "Admin role required for this operation.")
    return None


def _project_access_denied(principal: Principal, path: str) -> bool:
    """Non-admin account sessions may only touch projects they own."""
    if principal.kind != "user" or principal.role == "admin" or principal.user_id is None:
        return False
    match = _PROJECT_PATH_RE.match(path)
    if not match:
        return False
    from app.projects.service import ProjectNotFoundError, project_owner_id

    try:
        owner = project_owner_id(match.group(1))
    except ProjectNotFoundError:
        return False  # let the route return its own 404
    return owner != principal.user_id


class AccessTokenMiddleware(BaseHTTPMiddleware):
    """Authenticate remote peers and enforce role/project access rules.

    Direct loopback peers stay trusted as the local operator (role admin) so the
    local UI keeps working without a token. Loopback requests carrying proxy
    forwarding headers, and all requests when NEXUS_DISABLE_LOOPBACK_BYPASS=1,
    are not auto-trusted (a same-host reverse proxy must not bypass auth), and
    they fail closed with 401 when remote access is not enabled. Remote peers
    must present NEXUS_ACCESS_TOKEN
    (service admin), NEXUS_READ_TOKEN (service read-only: GET/HEAD only), or a
    user session token from POST /api/v1/auth/login. Session roles are enforced
    by role/path rules (viewer read-only; editor blocked from user, provider,
    backup, GitHub/MCP/audit/security, and emergency-stop operations; admin
    everything), and non-admin sessions can only reach resources they own.
    Enforcement reads
    the environment per request so operators and tests can configure it without
    a restart, and secrets are compared in constant time.
    """

    async def _call_with_principal(self, request: Request, call_next, principal: Principal) -> Response:
        request.state.principal = principal
        token = set_current_principal(principal)
        try:
            return await call_next(request)
        finally:
            reset_current_principal(token)

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method == "OPTIONS":
            return await call_next(request)
        path = request.url.path
        if _is_public_static(request) or _is_public_auth(request.method, path):
            return await call_next(request)
        peer = request.client.host if request.client else ""
        if _peer_is_loopback(peer) and not _has_forwarded_headers(request) and not loopback_bypass_disabled():
            return await self._call_with_principal(request, call_next, LOCAL_ADMIN)
        if not token_enforcement_active():
            if _peer_is_loopback(peer):
                return JSONResponse(
                    {
                        "detail": (
                            "This runtime only trusts direct loopback connections. Enable "
                            "NEXUS_REMOTE_ACCESS=1 with NEXUS_ACCESS_TOKEN (min 16 characters) "
                            "to accept remote or reverse-proxied requests."
                        )
                    },
                    status_code=401,
                    headers={"WWW-Authenticate": 'Bearer realm="nexus"'},
                )
            return await self._call_with_principal(request, call_next, LOCAL_ADMIN)

        admin = access_token()
        read_only = read_token()
        if not admin:
            # Fail closed: exposure is enabled but no valid token exists.
            return JSONResponse(
                {"detail": "Remote access is enabled but NEXUS_ACCESS_TOKEN is not configured."},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="nexus"'},
            )

        auth_header = request.headers.get("authorization", "")
        presented = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        if not presented:
            presented = request.headers.get("x-nexus-token", "").strip()

        principal: Principal | None = None
        if presented and hmac.compare_digest(presented, admin):
            principal = SERVICE_ADMIN
        elif read_only and presented and hmac.compare_digest(presented, read_only):
            principal = SERVICE_READ
        elif presented:
            user = resolve_session(presented)
            if user is not None:
                principal = Principal(
                    kind="user",
                    role=user["role"],
                    user_id=user["id"],
                    username=user["username"],
                )
        if principal is None:
            return JSONResponse(
                {"detail": "A valid NEXUS_ACCESS_TOKEN bearer token or user session is required for remote access."},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="nexus"'},
            )

        denied = authorize_request(principal, request.method, path)
        if denied is not None:
            return JSONResponse({"detail": denied[1]}, status_code=denied[0])
        if _project_access_denied(principal, path):
            # 404 (not 403) so other users' project ids are not confirmed.
            return JSONResponse({"detail": "Project not found."}, status_code=404)
        return await self._call_with_principal(request, call_next, principal)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window per-client-IP rate limiting with 429 and Retry-After.

    The per-minute limit and window are read from the environment on every
    request so operators (and tests) can tune them without a restart. A limit
    of 0 disables limiting. Health probes and the OpenAPI document are exempt
    so liveness checks never trip the limiter.
    """

    def _limit(self) -> int:
        return _rate_limit_setting("NEXUS_RATE_LIMIT_PER_MINUTE", DEFAULT_RATE_LIMIT_PER_MINUTE)

    def _window_seconds(self) -> float:
        raw = os.getenv("NEXUS_RATE_LIMIT_WINDOW_SECONDS", "").strip()
        try:
            value = float(raw) if raw else DEFAULT_RATE_LIMIT_WINDOW_SECONDS
        except ValueError:
            value = DEFAULT_RATE_LIMIT_WINDOW_SECONDS
        return value if value > 0 else DEFAULT_RATE_LIMIT_WINDOW_SECONDS

    def _prune(self, now: float, window_seconds: float) -> None:
        if len(_HITS) > 10_000:
            stale = [key for key, stamps in _HITS.items() if not stamps or now - stamps[-1] >= window_seconds]
            for key in stale:
                del _HITS[key]
        if len(_HITS) > 10_000:
            _HITS.clear()

    async def dispatch(self, request: Request, call_next) -> Response:
        limit = self._limit()
        if limit <= 0 or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        window_seconds = self._window_seconds()
        now = time.monotonic()
        client = request.client.host if request.client else "unknown"
        self._prune(now, window_seconds)

        stamps = _HITS.setdefault(client, deque())
        cutoff = now - window_seconds
        while stamps and stamps[0] <= cutoff:
            stamps.popleft()

        if len(stamps) >= limit:
            retry_after = max(1, math.ceil(window_seconds - (now - stamps[0])))
            return JSONResponse(
                status_code=429,
                content={
                    "detail": (
                        f"Rate limit exceeded: at most {limit} requests per {int(window_seconds)}s "
                        f"from this client. Retry after {retry_after}s."
                    )
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        stamps.append(now)
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, limit - len(stamps)))
        return response
