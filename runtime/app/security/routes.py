"""Security Center API: overview, audit logs, diagnostics, and emergency stop."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.security.schemas import GlobalStopRequest
from app.security.service import (
    clear_global_stop,
    get_diagnostics,
    get_security_overview,
    list_audit_logs,
    trigger_global_stop,
)

router = APIRouter(prefix="/api/v1/security", tags=["security"])


@router.get("/overview")
async def security_overview() -> dict[str, Any]:
    return get_security_overview()


@router.get("/audit")
async def security_audit(
    action: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=200, ge=1, le=1000),
    before_id: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    logs = list_audit_logs(action=action, limit=limit, before_id=before_id)
    return {"logs": logs, "count": len(logs), "limit": limit}


@router.get("/audit/export")
async def security_audit_export(
    action: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    logs = list_audit_logs(action=action, limit=limit)
    return {"exported_at": logs[0]["created_at"] if logs else None, "format": "nexus-audit-v1", "count": len(logs), "logs": logs}


@router.get("/diagnostics")
async def security_diagnostics() -> dict[str, Any]:
    return get_diagnostics()


@router.post("/stop-all")
async def security_stop_all(payload: GlobalStopRequest) -> dict[str, Any]:
    return await trigger_global_stop(payload.reason)


@router.post("/resume-all")
async def security_resume_all() -> dict[str, Any]:
    return clear_global_stop()
