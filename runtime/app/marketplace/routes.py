"""Local plugin marketplace API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.marketplace.schemas import PluginInstallRequest, PluginPermissionCreate
from app.marketplace.service import (
    PluginApprovalRequiredError,
    PluginConflictError,
    PluginError,
    PluginNotFoundError,
    get_installed,
    grant_plugin_permission,
    install_plugin,
    plugin_permission_report,
    revoke_plugin_permission,
    scan_catalog,
    set_plugin_enabled,
    uninstall_plugin,
)

router = APIRouter(prefix="/api/v1/marketplace", tags=["marketplace"])


def _plugin_http(exc: Exception) -> HTTPException:
    message = str(exc)
    if isinstance(exc, PluginNotFoundError):
        return HTTPException(status_code=404, detail=message)
    if isinstance(exc, PluginConflictError):
        return HTTPException(status_code=409, detail=message)
    if isinstance(exc, PluginApprovalRequiredError):
        return HTTPException(status_code=403, detail=message)
    if isinstance(exc, PluginError):
        return HTTPException(status_code=400, detail=message)
    return HTTPException(status_code=500, detail="Marketplace operation failed.")


@router.get("")
async def marketplace_overview() -> dict[str, Any]:
    return scan_catalog()


@router.get("/plugins/{plugin_id}")
async def plugin_detail(plugin_id: str) -> dict[str, Any]:
    try:
        record = get_installed(plugin_id)
        report = plugin_permission_report(plugin_id)
    except PluginError as exc:
        raise _plugin_http(exc) from exc
    return {**record, "permissions": report}


@router.post("/plugins/{plugin_id}/install", status_code=201)
async def plugin_install(plugin_id: str, body: PluginInstallRequest) -> dict[str, Any]:
    try:
        return install_plugin(plugin_id, body.approval_id)
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.post("/plugins/{plugin_id}/enable")
async def plugin_enable(plugin_id: str) -> dict[str, Any]:
    try:
        return set_plugin_enabled(plugin_id, True)
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.post("/plugins/{plugin_id}/disable")
async def plugin_disable(plugin_id: str) -> dict[str, Any]:
    try:
        return set_plugin_enabled(plugin_id, False)
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.delete("/plugins/{plugin_id}")
async def plugin_uninstall(plugin_id: str) -> dict[str, Any]:
    try:
        return uninstall_plugin(plugin_id)
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.get("/plugins/{plugin_id}/permissions")
async def plugin_permissions(plugin_id: str) -> dict[str, Any]:
    try:
        return plugin_permission_report(plugin_id)
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.post("/plugins/{plugin_id}/permissions", status_code=201)
async def plugin_grant(plugin_id: str, body: PluginPermissionCreate) -> dict[str, Any]:
    try:
        return grant_plugin_permission(
            plugin_id,
            body.subject_type,
            body.subject_id,
            body.tool_name,
            body.permission,
        )
    except PluginError as exc:
        raise _plugin_http(exc) from exc


@router.delete("/plugins/{plugin_id}/permissions/{permission_id}")
async def plugin_revoke(plugin_id: str, permission_id: str) -> dict[str, Any]:
    try:
        return {"revoked": revoke_plugin_permission(plugin_id, permission_id)}
    except PluginError as exc:
        raise _plugin_http(exc) from exc
