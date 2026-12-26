"""MCP server configuration, discovery, and approved tool call API."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from app.mcp.schemas import McpConnectRequest, McpServerCreate, McpServerUpdate, McpToolCallRequest
from app.mcp.service import (
    McpApprovalRequiredError,
    McpConnectionError,
    McpError,
    McpNotFoundError,
    call_tool,
    connect_server,
    create_server,
    delete_server,
    get_server,
    list_servers,
    mcp_status,
    setup_requirements,
    update_server,
)

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])


def _mcp_http(exc: Exception) -> HTTPException:
    message = str(exc)
    if isinstance(exc, McpNotFoundError):
        return HTTPException(status_code=404, detail=message)
    if isinstance(exc, McpApprovalRequiredError):
        return HTTPException(status_code=403, detail=message)
    if isinstance(exc, McpConnectionError):
        return HTTPException(status_code=502, detail=message)
    if isinstance(exc, McpError):
        return HTTPException(status_code=400, detail=message)
    return HTTPException(status_code=500, detail="MCP operation failed.")


@router.get("")
async def mcp_overview() -> dict[str, Any]:
    return {"status": mcp_status(), "servers": list_servers()}


@router.get("/servers")
async def mcp_servers() -> list[dict[str, Any]]:
    return list_servers()


@router.post("/servers", status_code=201)
async def mcp_server_create(payload: McpServerCreate) -> dict[str, Any]:
    try:
        return create_server(
            payload.name,
            payload.transport,
            command=payload.command,
            args=payload.args,
            url=payload.url,
            enabled=payload.enabled,
        )
    except McpError as exc:
        raise _mcp_http(exc) from exc


@router.get("/servers/{server_id}")
async def mcp_server_detail(server_id: str) -> dict[str, Any]:
    try:
        server = get_server(server_id)
        server["requirements"] = {"connect": setup_requirements(server, "mcp_connect"), "call": setup_requirements(server, "mcp_tool_call")}
        return server
    except McpError as exc:
        raise _mcp_http(exc) from exc


@router.patch("/servers/{server_id}")
async def mcp_server_update(server_id: str, payload: McpServerUpdate) -> dict[str, Any]:
    try:
        return update_server(server_id, payload.model_dump(exclude_unset=True))
    except McpError as exc:
        raise _mcp_http(exc) from exc


@router.delete("/servers/{server_id}")
async def mcp_server_delete(server_id: str) -> dict[str, bool]:
    return {"deleted": delete_server(server_id)}


@router.get("/servers/{server_id}/requirements")
async def mcp_requirements(
    server_id: str,
    kind: Literal["mcp_connect", "mcp_tool_call"] = Query(default="mcp_connect"),
) -> dict[str, Any]:
    try:
        return setup_requirements(get_server(server_id), kind)
    except McpError as exc:
        raise _mcp_http(exc) from exc


@router.post("/servers/{server_id}/connect")
async def mcp_server_connect(server_id: str, payload: McpConnectRequest) -> dict[str, Any]:
    try:
        server = await connect_server(server_id, payload.approval_id)
        server["requirements"] = {"connect": setup_requirements(server, "mcp_connect"), "call": setup_requirements(server, "mcp_tool_call")}
        return server
    except McpError as exc:
        raise _mcp_http(exc) from exc


@router.post("/servers/{server_id}/tools/call")
async def mcp_tool_call(server_id: str, payload: McpToolCallRequest) -> dict[str, Any]:
    try:
        return await call_tool(server_id, payload.tool_name, payload.arguments, payload.approval_id)
    except McpError as exc:
        raise _mcp_http(exc) from exc
