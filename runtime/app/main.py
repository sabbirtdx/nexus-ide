"""FastAPI application entry point for NEXUS IDE."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import router
from app.core.config import settings
from app.database.connection import initialize_database
from app.projects.routes import router as projects_router
from app.providers.routes import router as providers_router
from app.providers.compatible_routes import router as compatible_providers_router
from app.providers.registry_routes import router as registry_router
from app.tasks.routes import router as tasks_router
from app.tasks.proposal_routes import router as proposals_router
from app.tasks.orchestrator_routes import router as orchestrator_router
from app.tasks.agent_proposal_routes import router as agent_proposals_router
from app.tasks.terminal_routes import router as terminal_router
from app.tasks.terminal_execution import recover_interrupted_executions
from app.tasks.service import recover_interrupted_tasks
from app.tasks.orchestrator_run_store import recover_interrupted_runs
from app.workspace.routes import router as workspace_router


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    initialize_database()
    recover_interrupted_tasks()
    recover_interrupted_runs()
    recover_interrupted_executions()
    application.state.started_at = time.monotonic()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.version,
    description=(
        "Local-first API foundation for NEXUS IDE. "
        "Only implemented capabilities are exposed as active features."
    ),
    docs_url="/docs",
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=list(settings.allowed_hosts),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Accept", "Content-Type"],
)

app.include_router(router)
app.include_router(projects_router)
app.include_router(workspace_router)
app.include_router(tasks_router)
app.include_router(proposals_router)
app.include_router(orchestrator_router)
app.include_router(agent_proposals_router)
app.include_router(terminal_router)
app.include_router(providers_router)
app.include_router(compatible_providers_router)
app.include_router(registry_router)


@app.get("/", include_in_schema=False)
async def root() -> dict[str, str]:
    return {
        "name": "NEXUS IDE Local Runtime",
        "docs": "/docs",
        "health": "/api/v1/health",
    }
