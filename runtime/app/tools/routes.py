"""Tool manifest and permission broker API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.tools.schemas import ToolPermissionCreate
from app.tools.service import (
    AGENT_ROLE_IDS,
    PermissionError_,
    TOOL_MANIFESTS,
    default_tools_for_role,
    is_tool_allowed,
    list_tool_permissions,
    revoke_tool_permission,
    set_tool_permission,
)

router = APIRouter(prefix="/api/v1/tools", tags=["tools"])


@router.get("")
async def tools_overview() -> dict[str, Any]:
    payload = list_tool_permissions()
    payload["default_roles"] = {tool["id"]: [role for role in AGENT_ROLE_IDS if tool["id"] in default_tools_for_role(role)] for tool in TOOL_MANIFESTS}
    payload["approval_gated"] = [tool["id"] for tool in TOOL_MANIFESTS if tool["requires_approval"]]
    payload["mcp_note"] = "MCP tools are tracked under Tools & MCP and require explicit approvals; agents cannot call them automatically."
    return payload


@router.get("/permissions")
async def tools_permissions() -> dict[str, Any]:
    return list_tool_permissions()


@router.post("/permissions", status_code=201)
async def tools_set_permission(payload: ToolPermissionCreate) -> dict[str, Any]:
    try:
        return set_tool_permission(payload.subject_type, payload.subject_id, payload.tool_name, payload.permission, payload.scope)
    except PermissionError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/permissions/{permission_id}")
async def tools_revoke_permission(permission_id: str) -> dict[str, bool]:
    return {"revoked": revoke_tool_permission(permission_id)}


@router.post("/check")
async def tools_check(payload: ToolPermissionCreate) -> dict[str, Any]:
    return {
        "subject_type": payload.subject_type,
        "subject_id": payload.subject_id,
        "tool_name": payload.tool_name,
        "allowed": is_tool_allowed(payload.subject_type, payload.subject_id, payload.tool_name),
    }
