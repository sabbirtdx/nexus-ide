"""FastAPI application entry point for NEXUS IDE."""

from __future__ import annotations

import asyncio
import inspect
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
from app.git.routes import router as git_router
from app.core.config import settings
from app.database.connection import get_connection, initialize_database, verify_database_integrity
from app.core.audit import record_audit
from app.core.utils import truncate
from app.mcp.routes import router as mcp_router
from app.marketplace.routes import router as marketplace_router
from app.memory.routes import router as memory_router
from app.opencode_acp.routes import router as opencode_router
from app.opencode_acp.service import cancel_all_opencode_sessions, recover_stale_opencode_sessions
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
SHUTDOWN_TIMEOUT_SECONDS = 20.0
SHUTDOWN_STEP_TIMEOUT_SECONDS = 3.0
BACKGROUND_SHUTDOWN_TIMEOUT_SECONDS = 2.0


def _consume_shutdown_task(task: asyncio.Task[object]) -> None:
    """Retrieve late task exceptions so timed-out cleanup does not warn at loop close."""
    with suppress(asyncio.CancelledError, Exception):
        task.exception()


async def _wait_for_shutdown_task(
    task: asyncio.Task[object], *, label: str, deadline: float
) -> None:
    remaining = max(0.0, deadline - asyncio.get_running_loop().time())
    if remaining <= 0:
        task.cancel()
        task.add_done_callback(_consume_shutdown_task)
        logger.warning("Runtime %s skipped: shutdown deadline reached.", label)
        return
    done, pending = await asyncio.wait({task}, timeout=remaining)
    if pending:
        task.cancel()
        task.add_done_callback(_consume_shutdown_task)
        logger.warning("Runtime %s exceeded the shutdown deadline; cancellation requested.", label)
        return
    try:
        task.result()
    except asyncio.CancelledError:
        logger.debug("Runtime %s was cancelled during shutdown.", label)
    except Exception:
        logger.exception("Runtime %s failed during shutdown.", label)


async def _run_shutdown_cleanup(label: str, cleanup: object, deadline: float) -> None:
    """Run one cleanup step without letting it consume the remaining shutdown indefinitely."""
    if deadline <= asyncio.get_running_loop().time():
        logger.warning("Runtime %s skipped: shutdown deadline reached.", label)
        return
    step_deadline = min(
        deadline,
        asyncio.get_running_loop().time() + SHUTDOWN_STEP_TIMEOUT_SECONDS,
    )
    try:
        if inspect.iscoroutinefunction(cleanup):
            awaitable = cleanup()
        else:
            awaitable = asyncio.to_thread(cleanup)
        task = asyncio.create_task(awaitable, name=f"nexus-shutdown-{label.replace(' ', '-')}")
    except Exception:
        logger.exception("Runtime %s could not start during shutdown.", label)
        return
    await _wait_for_shutdown_task(task, label=label, deadline=step_deadline)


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
    application.state.recovered = {}
    application.state.recovery_errors = {}
    for label, recovery in (
        ("runs", recover_stale_runs),
        ("workflow_runs", recover_stale_workflow_runs),
        ("backups", recover_stale_backups),
    ):
        try:
            application.state.recovered[label] = recovery()
        except Exception as exc:
            # Recovery subsystems are independent. A damaged optional recovery
            # record must not prevent the runtime and unrelated services starting.
            application.state.recovered[label] = 0
            application.state.recovery_errors[label] = type(exc).__name__
            logger.exception("Startup recovery failed for %s; continuing startup.", label)
    try:
        recover_stale_opencode_sessions()
    except Exception:
        logger.exception("Startup recovery failed for OpenCode sessions; continuing startup.")
    stop_event = asyncio.Event()
    application.state.stop_event = stop_event
    background = [
        asyncio.create_task(backup_scheduler_loop(stop_event), name="nexus-backup-scheduler"),
        asyncio.create_task(workflow_scheduler_loop(stop_event), name="nexus-workflow-scheduler"),
    ]
    try:
        yield
    finally:
        deadline = asyncio.get_running_loop().time() + SHUTDOWN_TIMEOUT_SECONDS
        stop_event.set()
        for task in background:
            task.cancel()
        if background:
            remaining = min(
                BACKGROUND_SHUTDOWN_TIMEOUT_SECONDS,
                max(0.0, deadline - asyncio.get_running_loop().time()),
            )
            done, pending = await asyncio.wait(background, timeout=remaining)
            for task in done:
                if not task.cancelled():
                    try:
                        task.result()
                    except Exception:
                        logger.exception("Runtime background task failed during shutdown.")
            for task in pending:
                task.add_done_callback(_consume_shutdown_task)
                logger.warning("Runtime background task %s did not stop before the shutdown deadline.", task.get_name())

        # A single deadline bounds the complete shutdown. Each subsystem is
        # isolated so a failure or timeout cannot prevent later cleanup steps.
        for label, cleanup in (
            ("chat stream cleanup", cancel_all_chat_streams),
            ("terminal process cleanup", terminate_active_terminals),
            ("interactive terminal session cleanup", close_all_sessions),
            ("OpenCode ACP session cleanup", cancel_all_opencode_sessions),
            ("agent run cancellation", cancel_all_runs),
            ("workflow run cancellation", cancel_all_workflow_runs),
        ):
            await _run_shutdown_cleanup(label, cleanup, deadline)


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
    opencode_router,
    terminal_router,
    backups_router,
    workflows_router,
    mcp_router,
    marketplace_router,
    connections_router,
    git_router,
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
