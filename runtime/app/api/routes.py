"""Runtime health, status, and capability endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request

from app.core.config import settings

router = APIRouter(prefix="/api/v1")


@router.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    """Return a lightweight liveness response."""
    return {
        "status": "ok",
        "service": "nexus-ide-runtime",
        "version": settings.version,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/runtime/status", tags=["runtime"])
async def runtime_status(request: Request) -> dict[str, Any]:
    """Return the runtime process status without exposing local secrets."""
    started_at = getattr(request.app.state, "started_at", None)
    uptime_seconds = None
    if started_at is not None:
        import time

        uptime_seconds = round(max(0.0, time.monotonic() - started_at), 3)

    return {
        "status": "running",
        "mode": "local",
        "host": settings.host,
        "port": settings.port,
        "version": settings.version,
        "uptime_seconds": uptime_seconds,
    }


@router.get("/capabilities", tags=["system"])
async def capabilities() -> dict[str, Any]:
    """List only capabilities implemented by this runtime foundation."""
    return {
        "implemented": [
            "health_check",
            "runtime_status",
            "loopback_binding",
            "host_header_validation",
            "restricted_cors",
            "sqlite_migrations",
            "project_create",
            "project_list",
            "project_read",
            "project_file_list",
            "project_file_read",
            "workspace_file_write",
            "task_create",
            "task_list",
            "task_read",
            "task_approval",
            "task_cancellation",
            "task_event_history",
            "approved_local_model_task_execution",
            "ollama_provider_status",
            "ollama_model_discovery",
            "ollama_local_chat",
            "loopback_openai_compatible_status",
            "loopback_openai_compatible_model_discovery",
            "loopback_openai_compatible_chat",
            "unified_local_provider_catalog",
            "unified_local_model_catalog",
            "local_only_model_routing",
        ],
        "not_implemented": [
            "project_update_and_delete",
            "workspace_file_delete",
            "terminal_execution",
            "hosted_ai_provider_adapters",
            "task_aware_model_routing",
            "agent_driven_project_changes",
            "agent_execution",
            "memory",
            "backup_and_restore",
        ],
    }
