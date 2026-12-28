"""FastAPI application entry point for NEXUS IDE."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.middleware import AccessTokenMiddleware, RateLimitMiddleware, SecurityHeadersMiddleware

from app.agents.routes import router as agents_router
from app.api.routes import router
from app.approvals.routes import router as approvals_router
from app.auth.routes import router as auth_router
from app.backups.routes import router as backups_router
from app.backups.service import backup_scheduler_loop, recover_stale_backups
from app.chats.routes import router as chats_router
from app.chats.service import cancel_all_chat_streams
from app.connections.routes import router as connections_router
from app.core.config import settings
from app.database.connection import get_connection, initialize_database, verify_database_integrity
from app.core.audit import record_audit
from app.core.utils import truncate
from app.mcp.routes import router as mcp_router
from app.marketplace.routes import router as marketplace_router
from app.memory.routes import router as memory_router
from app.orchestrator.routes import router as orchestrator_router
from app.orchestrator.service import cancel_all_runs, recover_stale_runs
from app.projects.routes import router as projects_router
from app.proposals.routes import router as proposals_router
from app.providers.routes import router as providers_router
from app.router.routes import router as router_settings_router
from app.security.routes import router as security_router
from app.terminal.routes import router as terminal_router
from app.terminal.interactive import close_all_sessions
from app.terminal.service import terminate_active_terminals
from app.tools.routes import router as tools_router
from app.usage.routes import router as usage_router
from app.workflows.routes import router as workflows_router
from app.workflows.service import cancel_all_workflow_runs, recover_stale_workflow_runs, workflow_scheduler_loop
from app.web.static import ROOT_INFO, serve_web_ui
from app.workspace.routes import router as workspace_router


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    application.state.started_at = time.monotonic()
    application.state.integrity = verify_database_integrity(quick=True)
    if not application.state.integrity["ok"]:
        with get_connection() as connection:
            record_audit(
                connection,
                "database.integrity_failed",
                "database",
                truncate(str(application.state.integrity["detail"]), 300),
            )
    application.state.recovered = {
        "runs": recover_stale_runs(),
        "workflow_runs": recover_stale_workflow_runs(),
        "backups": recover_stale_backups(),
    }
    stop_event = asyncio.Event()
    application.state.stop_event = stop_event
    background = [
        asyncio.create_task(backup_scheduler_loop(stop_event), name="nexus-backup-scheduler"),
        asyncio.create_task(workflow_scheduler_loop(stop_event), name="nexus-workflow-scheduler"),
    ]
    try:
        yield
    finally:
        stop_event.set()
        for task in background:
            task.cancel()
        with suppress(Exception):
            await asyncio.gather(*background, return_exceptions=True)
        # Keep shutdown best-effort: one failing subsystem must not prevent the
        # remaining services from releasing processes, sessions, and run state.
        for label, cleanup in (
            ("chat stream cleanup", cancel_all_chat_streams),
            ("terminal process cleanup", terminate_active_terminals),
        ):
            try:
                cleanup()
            except Exception:
                logger.exception("Runtime %s failed during shutdown.", label)

        for label, cleanup in (
            ("interactive terminal session cleanup", close_all_sessions),
            ("agent run cancellation", cancel_all_runs),
            ("workflow run cancellation", cancel_all_workflow_runs),
        ):
            try:
                await cleanup()
            except Exception:
                logger.exception("Runtime %s failed during shutdown.", label)


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    description=(
        "Local-first runtime for NEXUS IDE. Capabilities are exposed only when implemented; "
        "inspect /api/v1/capabilities for verification states and host blockers."
    ),
    docs_url="/docs",
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=list(settings.allowed_hosts),
)

# Added first so CORS wraps auth + the rate limiter: 401/429 responses still get CORS headers.
app.add_middleware(RateLimitMiddleware)

# Between CORS and the rate limiter: preflights are answered by CORS before
# auth, and remote 401/403 responses still carry CORS headers.
app.add_middleware(AccessTokenMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Content-Type", "Authorization"],
)

# Outermost: security headers apply to every response, including 429s.
app.add_middleware(SecurityHeadersMiddleware)

for _router in (
    router,
    projects_router,
    workspace_router,
    approvals_router,
    providers_router,
    router_settings_router,
    usage_router,
    chats_router,
    proposals_router,
    tools_router,
    memory_router,
    orchestrator_router,
    agents_router,
    terminal_router,
    backups_router,
    workflows_router,
    mcp_router,
    marketplace_router,
    connections_router,
    security_router,
    auth_router,
):
    app.include_router(_router)


# Catch-all registered last: serves the built frontend bundle (SPA fallback,
# strict CSP) when frontend/dist exists, otherwise the JSON root pointer. API
# routes and the generated docs are matched before this handler.
@app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def web_ui(full_path: str) -> Response:
    return serve_web_ui(full_path)
