"""HTTP middleware: security headers, access tokens, and per-IP rate limiting."""

from __future__ import annotations

import hmac
import math
import os
import time
from collections import deque

from app.core.config import access_token, read_token, token_enforcement_active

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


class AccessTokenMiddleware(BaseHTTPMiddleware):
    """Require bearer tokens from non-loopback peers when remote access is enabled.

    Loopback peers stay trusted so the local frontend keeps working without a
    token. Remote peers must present NEXUS_ACCESS_TOKEN (full access) or
    NEXUS_READ_TOKEN (read-only: GET/HEAD/OPTIONS only). CORS preflights
    (OPTIONS) are not authenticated; they carry no state. Enforcement reads the
    environment per request so operators and tests can configure it without a
    restart, and tokens are compared in constant time.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method == "OPTIONS" or not token_enforcement_active():
            return await call_next(request)
        if _is_public_static(request):
            return await call_next(request)
        peer = request.client.host if request.client else ""
        if peer in LOOPBACK_PEERS:
            return await call_next(request)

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
        presented = auth_header[7:] if auth_header.lower().startswith("bearer ") else ""
        if not presented:
            presented = request.headers.get("x-nexus-token", "")

        if presented and hmac.compare_digest(presented, admin):
            return await call_next(request)
        if read_only and presented and hmac.compare_digest(presented, read_only):
            if request.method in {"GET", "HEAD"}:
                return await call_next(request)
            return JSONResponse(
                {"detail": "Read-only access tokens cannot modify state."},
                status_code=403,
            )
        return JSONResponse(
            {"detail": "A valid NEXUS_ACCESS_TOKEN bearer token is required for remote access."},
            status_code=401,
            headers={"WWW-Authenticate": 'Bearer realm="nexus"'},
        )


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
