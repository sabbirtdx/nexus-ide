"""Serve the built frontend bundle and its SPA fallback from the runtime.

Enabled automatically when a built Vite bundle (``index.html``) is present in
``frontend/dist`` (override with ``NEXUS_FRONTEND_DIST``). This lets one
loopback process host the entire website (``http://127.0.0.1:8765``) with no
Vite dev server; the Vite dev server with HMR remains the development flow.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

ROOT_INFO: dict[str, str] = {
    "name": "NEXUS IDE Local Runtime",
    "docs": "/docs",
    "health": "/api/v1/health",
    "capabilities": "/api/v1/capabilities",
}

SPA_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "frame-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)

# Paths that belong to the API surface or FastAPI's generated docs; a consumed
# token must never be silently replaced by the SPA shell.
_PROTECTED_PREFIXES = ("api/",)
_PROTECTED_EXACT = frozenset({"docs", "openapi.json", "redoc"})


def frontend_dist_dir() -> Path:
    configured = os.getenv("NEXUS_FRONTEND_DIST", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "frontend" / "dist"


def serving_frontend() -> bool:
    return (frontend_dist_dir() / "index.html").is_file()


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Not Found")


def _safe_candidate(dist: Path, relative: str) -> Path | None:
    """Resolve a request path under dist, rejecting traversal and dotfiles."""
    parts = [part for part in relative.split("/") if part]
    if any(part in {".", ".."} or part.startswith(".") for part in parts):
        return None
    root = dist.resolve()
    candidate = (root / "/".join(parts)).resolve()
    if candidate != root and root not in candidate.parents:
        return None
    return candidate


def serve_web_ui(full_path: str) -> Response:
    """Return a built static asset, the SPA shell, or an honest JSON response."""
    normalized = full_path.lstrip("/")
    if normalized in _PROTECTED_EXACT or any(
        normalized == prefix.rstrip("/") or normalized.startswith(prefix)
        for prefix in _PROTECTED_PREFIXES
    ):
        raise _not_found()

    dist = frontend_dist_dir()
    index = dist / "index.html"
    if not index.is_file():
        if normalized == "":
            return JSONResponse(ROOT_INFO)
        raise _not_found()

    if normalized:
        candidate = _safe_candidate(dist, normalized)
        if candidate is None:
            raise _not_found()
        if candidate.is_file():
            headers = {"X-Content-Type-Options": "nosniff"}
            if normalized.startswith("assets/"):
                # Vite emits content-hashed asset filenames.
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                headers["Cache-Control"] = "no-cache"
            return FileResponse(candidate, headers=headers)
        # Missing files with an extension are asset requests: never mask them
        # with the SPA shell (the browser would try to execute HTML as JS/CSS).
        if "." in normalized.rsplit("/", 1)[-1]:
            raise _not_found()

    return FileResponse(
        index,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Security-Policy": SPA_CSP,
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
