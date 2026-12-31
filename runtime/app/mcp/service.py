"""MCP server configuration, discovery, and tool invocation over stdio or HTTP JSON-RPC."""

from __future__ import annotations

import asyncio
import json
import os
import signal
from typing import Any

import httpx

from app.approvals.service import ApprovalError, consume_approval
from app.core.audit import record_audit
from app.core.netguard import UnsafeUrlError, validate_http_url
from app.core.utils import json_dumps, json_loads, new_id, redact_text, truncate, utc_now
from app.database.connection import get_connection
from app.providers.http import build_http_client

PROTOCOL_VERSION = "2025-03-26"
MAX_TOOLS = 200
MAX_ARGUMENT_BYTES = 10_000
MAX_RESULT_CHARS = 100_000
MAX_HTTP_RESPONSE_BYTES = 2_000_000
MAX_TOOL_SCHEMA_BYTES = 20_000
INIT_TIMEOUT = 12.0
LIST_TIMEOUT = 12.0
CALL_TIMEOUT = 60.0


class McpError(Exception):
    """Base MCP error."""


class McpNotFoundError(McpError):
    """Raised when an MCP server does not exist."""


class McpApprovalRequiredError(McpError):
    """Raised when an MCP action is missing a valid approval."""


class McpConnectionError(McpError):
    """Raised when an MCP server session cannot be established or fails."""


def _server_from_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "transport": row["transport"],
        "command": row["command"],
        "args": json_loads(row["args_json"], []),
        "url": row["url"],
        "enabled": bool(row["enabled"]),
        "tools": json_loads(row["tools_json"], []),
        "last_status": row["last_status"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validate_command(command: str, args: list[str]) -> tuple[str, list[str]]:
    cleaned = command.strip()
    if not cleaned:
        raise McpError("A stdio MCP server requires a command.")
    if len(cleaned) > 400 or "\x00" in cleaned:
        raise McpError("The MCP server command is invalid.")
    if not isinstance(args, list) or len(args) > 50:
        raise McpError("MCP server args must be a list of at most 50 strings.")
    clean_args: list[str] = []
    for arg in args:
        if not isinstance(arg, str) or len(arg) > 400 or "\x00" in arg:
            raise McpError("Each MCP server arg must be a string of at most 400 characters.")
        clean_args.append(arg)
    return cleaned, clean_args


def _validate_url(url: str) -> str:
    try:
        return validate_http_url(url, purpose="MCP server URL")
    except UnsafeUrlError as exc:
        raise McpError(str(exc)) from exc


def list_servers() -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute("SELECT * FROM mcp_servers ORDER BY created_at DESC").fetchall()
    return [_server_from_row(row) for row in rows]


def get_server(server_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM mcp_servers WHERE id = ?", (server_id,)).fetchone()
    if row is None:
        raise McpNotFoundError("MCP server not found.")
    return _server_from_row(row)


def create_server(
    name: str,
    transport: str,
    *,
    command: str = "",
    args: list[str] | None = None,
    url: str = "",
    enabled: bool = False,
) -> dict[str, Any]:
    clean_name = " ".join(name.split())[:80]
    if not clean_name:
        raise McpError("MCP server name is required.")
    if transport not in {"stdio", "http"}:
        raise McpError("transport must be 'stdio' or 'http'.")
    if transport == "stdio":
        clean_command, clean_args = _validate_command(command, args or [])
        clean_url = ""
    else:
        clean_url = _validate_url(url)
        clean_command, clean_args = "", []
    server_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO mcp_servers (id, name, transport, command, args_json, url, enabled, tools_json, last_status, last_error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 'not_tested', '', ?, ?)
            """,
            (server_id, clean_name, transport, clean_command, json_dumps(clean_args), clean_url, 1 if enabled else 0, now, now),
        )
        record_audit(connection, "mcp.server.create", server_id, f"name={clean_name} transport={transport} enabled={enabled}")
    return get_server(server_id)


def update_server(server_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    current = get_server(server_id)
    name = current["name"]
    transport = current["transport"]
    command = current["command"]
    args = current["args"]
    url = current["url"]
    enabled = current["enabled"]
    if "name" in updates and updates["name"] is not None:
        name = " ".join(str(updates["name"]).split())[:80]
        if not name:
            raise McpError("MCP server name cannot be empty.")
    if "transport" in updates and updates["transport"] is not None and updates["transport"] != transport:
        raise McpError("Changing the transport of an existing MCP server is not supported. Create a new server entry.")
    if "command" in updates and updates["command"] is not None:
        command = str(updates["command"])
    if "args" in updates and updates["args"] is not None:
        args = updates["args"]
    if "url" in updates and updates["url"] is not None:
        url = str(updates["url"])
    if transport == "stdio":
        command, args = _validate_command(command, args)
        url = ""
    else:
        url = _validate_url(url)
        command, args = "", []
    if "enabled" in updates and updates["enabled"] is not None:
        enabled = bool(updates["enabled"])
    configuration_changed = (
        command != current["command"]
        or args != current["args"]
        or url != current["url"]
        or enabled != current["enabled"]
    )
    now = utc_now()
    with get_connection() as connection:
        if configuration_changed:
            connection.execute(
                """
                UPDATE mcp_servers
                SET name = ?, command = ?, args_json = ?, url = ?, enabled = ?,
                    tools_json = '[]', last_status = 'not_tested', last_error = '', updated_at = ?
                WHERE id = ?
                """,
                (name, command, json_dumps(args), url, 1 if enabled else 0, now, server_id),
            )
        else:
            connection.execute(
                """
                UPDATE mcp_servers SET name = ?, command = ?, args_json = ?, url = ?, enabled = ?, updated_at = ? WHERE id = ?
                """,
                (name, command, json_dumps(args), url, 1 if enabled else 0, now, server_id),
            )
        record_audit(connection, "mcp.server.update", server_id, f"enabled={enabled}")
    return get_server(server_id)


def delete_server(server_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,))
        if cursor.rowcount:
            record_audit(connection, "mcp.server.delete", server_id, "")
        return cursor.rowcount > 0


def connect_payload(server: dict[str, Any]) -> dict[str, Any]:
    if server["transport"] == "stdio":
        return {"server_id": server["id"], "transport": "stdio", "command": server["command"], "args": list(server["args"])}
    return {"server_id": server["id"], "transport": "http", "url": server["url"]}


def tool_call_payload(server: dict[str, Any], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "server_id": server["id"],
        "transport": server["transport"],
        "tool_name": tool_name,
        "arguments": arguments,
    }
    if server["transport"] == "http":
        payload["url"] = server["url"]
    else:
        payload["command"] = server["command"]
        payload["args"] = list(server["args"])
    return payload


def mcp_status() -> dict[str, Any]:
    return {
        "transports": {
            "stdio": {
                "supported": True,
                "security": "Spawns the configured local command on the host. Requires explicit enable and a fresh 'mcp_connect' approval for discovery.",
            },
            "http": {
                "supported": True,
                "security": (
                    "Stateless JSON-RPC POSTs to the configured URL. HTTPS is required for non-local hosts; "
                    "link-local and metadata addresses are blocked. Requires explicit enable and a fresh "
                    "'mcp_connect' approval for discovery."
                ),
            },
        },
        "approval_required": True,
        "tool_calls": {
            "supported": True,
            "note": (
                "Each call starts a short-lived session (stdio subprocess or HTTP POST sequence). Requires a fresh "
                "'mcp_tool_call' approval whose payload matches server, tool, and arguments exactly."
            ),
        },
        "agent_direct_access": False,
        "notes": [
            "MCP tools are invoked explicitly by the user with approval; agents cannot call MCP tools automatically.",
            "Tool discovery stores only names, descriptions, and input schemas.",
        ],
    }


async def _write_message(process: asyncio.subprocess.Process, message: dict[str, Any]) -> None:
    assert process.stdin is not None
    process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
    await process.stdin.drain()


async def _read_message(process: asyncio.subprocess.Process, timeout: float) -> dict[str, Any]:
    assert process.stdout is not None
    line = await asyncio.wait_for(process.stdout.readline(), timeout=timeout)
    if not line:
        raise McpConnectionError("MCP server closed stdout before responding.")
    if len(line) > 2_000_000:
        raise McpConnectionError("MCP server response exceeded the 2 MB message limit.")
    try:
        parsed = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise McpConnectionError("MCP server returned invalid JSON.") from exc
    if not isinstance(parsed, dict):
        raise McpConnectionError("MCP server returned an unexpected message shape.")
    return parsed


async def _await_response(process: asyncio.subprocess.Process, request_id: int, timeout: float) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise McpConnectionError(f"MCP server did not respond within {int(timeout)}s.")
        message = await _read_message(process, remaining)
        if message.get("id") != request_id:
            continue
        if "error" in message and message["error"]:
            error = message["error"]
            if isinstance(error, dict):
                detail = f"{error.get('code', 'error')}: {error.get('message', 'Unknown MCP error')}"
            else:
                detail = str(error)
            raise McpConnectionError(f"MCP server error: {truncate(redact_text(detail), 400)}")
        return message


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Close an MCP session and ensure its isolated process group is gone."""
    try:
        if process.stdin is not None:
            process.stdin.close()
    except (BrokenPipeError, OSError):
        pass

    # stdio sessions are launched with start_new_session=True, making the
    # leader PID the process-group ID. Signal the whole group: terminating
    # only the asyncio child leaves grandchildren running in the background.
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
        # The leader may already have exited while descendants ignored TERM.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.returncode is None:
        try:
            process.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            try:
                process.kill()
            except ProcessLookupError:
                pass

    if process.returncode is None:
        try:
            await asyncio.wait_for(process.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass


async def _start_session(command: str, args: list[str], timeout: float):
    try:
        process = await asyncio.create_subprocess_exec(
            command,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=2_200_000,
            start_new_session=True,
        )
    except OSError as exc:
        raise McpConnectionError(f"Could not start MCP server command: {exc}") from exc
    try:
        await _write_message(
            process,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "nexus-ide", "version": "0.1.0"},
                },
            },
        )
        init_message = await _await_response(process, 1, timeout)
        await _write_message(process, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    except Exception:
        await _terminate(process)
        raise
    return process, init_message.get("result") or {}


async def _request(process: asyncio.subprocess.Process, request_id: int, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
    await _write_message(process, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    return await _await_response(process, request_id, timeout)


def _absorb_tools(tools: list[dict[str, Any]], items: list[Any]) -> None:
    for tool in items:
        if len(tools) >= MAX_TOOLS:
            break
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"].strip():
            continue
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            schema = {}
        try:
            schema_size = len(json.dumps(schema, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError, RecursionError):
            continue
        if schema_size > MAX_TOOL_SCHEMA_BYTES:
            continue
        tools.append(
            {
                "name": tool["name"].strip()[:120],
                "description": truncate(str(tool.get("description") or ""), 600),
                "input_schema": schema,
            }
        )


def _rpc_result(message: dict[str, Any], what: str) -> dict[str, Any]:
    error = message.get("error")
    if error:
        if isinstance(error, dict):
            detail = f"{error.get('code', 'error')}: {error.get('message', 'Unknown MCP error')}"
        else:
            detail = str(error)
        raise McpConnectionError(f"MCP HTTP {what} error: {truncate(redact_text(detail), 400)}")
    result = message.get("result")
    if not isinstance(result, dict):
        raise McpConnectionError(f"MCP HTTP {what} returned an unexpected result shape.")
    return result


def _parse_http_body(response: httpx.Response) -> dict[str, Any] | None:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        found: dict[str, Any] | None = None
        for line in response.text.splitlines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                parsed = json.loads(data)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                found = parsed
        return found
    text = response.text.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise McpConnectionError("MCP HTTP server returned invalid JSON.") from exc
    return parsed if isinstance(parsed, dict) else None


async def _http_post(
    client: httpx.AsyncClient,
    url: str,
    message: dict[str, Any],
    *,
    session_id: str | None = None,
    timeout: float = INIT_TIMEOUT,
    expect_response: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    try:
        async with client.stream(
            "POST", url, json=message, headers=headers, timeout=timeout
        ) as streamed:
            chunks: list[bytes] = []
            received = 0
            async for chunk in streamed.aiter_bytes():
                received += len(chunk)
                if received > MAX_HTTP_RESPONSE_BYTES:
                    raise McpConnectionError(
                        f"MCP HTTP response exceeded the {MAX_HTTP_RESPONSE_BYTES}-byte limit."
                    )
                chunks.append(chunk)
            response = httpx.Response(
                streamed.status_code,
                headers=streamed.headers,
                content=b"".join(chunks),
                request=streamed.request,
            )
    except McpConnectionError:
        raise
    except httpx.HTTPError as exc:
        raise McpConnectionError(f"Could not reach the MCP HTTP server ({type(exc).__name__}).") from exc
    new_session = response.headers.get("mcp-session-id") or session_id
    if response.status_code >= 400:
        safe_body = truncate(redact_text(response.text), 300)
        raise McpConnectionError(
            f"MCP HTTP server returned HTTP {response.status_code}. {safe_body}"
        )
    if not expect_response or response.status_code in (202, 204) or not response.content:
        return None, new_session
    return _parse_http_body(response), new_session


async def _http_start_session(client: httpx.AsyncClient, url: str) -> tuple[dict[str, Any], str | None]:
    init_message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "nexus-ide", "version": "0.1.0"},
        },
    }
    message, session = await _http_post(client, url, init_message)
    if message is None:
        raise McpConnectionError("MCP HTTP server returned no initialize response.")
    init_result = _rpc_result(message, "initialize")
    try:
        await _http_post(
            client,
            url,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            session_id=session,
            expect_response=False,
        )
    except McpConnectionError:
        pass  # Best-effort: stateless servers may reject or ignore the notification.
    return init_result, session


async def _http_discover(url: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tools: list[dict[str, Any]] = []
    async with build_http_client(read_seconds=CALL_TIMEOUT) as client:
        init_result, session = await _http_start_session(client, url)
        cursor: str | None = None
        for page in range(5):
            params = {"cursor": cursor} if cursor else {}
            message, session = await _http_post(
                client,
                url,
                {"jsonrpc": "2.0", "id": 100 + page, "method": "tools/list", "params": params},
                session_id=session,
                timeout=LIST_TIMEOUT,
            )
            if message is None:
                raise McpConnectionError("MCP HTTP server returned no tools/list response.")
            result = _rpc_result(message, "tools/list")
            items = result.get("tools")
            if not isinstance(items, list):
                raise McpConnectionError("MCP tools/list returned an invalid tools array.")
            _absorb_tools(tools, items)
            cursor = result.get("nextCursor") if isinstance(result.get("nextCursor"), str) else None
            if not cursor or len(tools) >= MAX_TOOLS:
                break
    return init_result, tools


async def _http_invoke(url: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async with build_http_client(read_seconds=CALL_TIMEOUT) as client:
        _, session = await _http_start_session(client, url)
        message, _ = await _http_post(
            client,
            url,
            {
                "jsonrpc": "2.0",
                "id": 200,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            },
            session_id=session,
            timeout=CALL_TIMEOUT,
        )
        if message is None:
            raise McpConnectionError("MCP HTTP server returned no tools/call response.")
        return _rpc_result(message, "tools/call")


async def _discover_tools(command: str, args: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    process, init_result = await _start_session(command, args, INIT_TIMEOUT)
    tools: list[dict[str, Any]] = []
    try:
        cursor: str | None = None
        for page in range(5):
            params = {"cursor": cursor} if cursor else {}
            message = await _request(process, 100 + page, "tools/list", params, LIST_TIMEOUT)
            result = message.get("result") or {}
            items = result.get("tools") or []
            if not isinstance(items, list):
                raise McpConnectionError("MCP tools/list returned an invalid tools array.")
            _absorb_tools(tools, items)
            cursor = result.get("nextCursor") if isinstance(result.get("nextCursor"), str) else None
            if not cursor or len(tools) >= MAX_TOOLS:
                break
    except asyncio.TimeoutError as exc:
        raise McpConnectionError("MCP server timed out while listing tools.") from exc
    finally:
        await _terminate(process)
    return init_result, tools


async def _invoke_tool(command: str, args: list[str], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    process, _ = await _start_session(command, args, INIT_TIMEOUT)
    try:
        try:
            message = await _request(process, 200, "tools/call", {"name": tool_name, "arguments": arguments}, CALL_TIMEOUT)
        except asyncio.TimeoutError as exc:
            raise McpConnectionError(f"MCP tool call timed out after {int(CALL_TIMEOUT)}s.") from exc
        result = message.get("result")
        if not isinstance(result, dict):
            raise McpConnectionError("MCP tools/call returned an unexpected result shape.")
        return result
    finally:
        await _terminate(process)


async def connect_server(server_id: str, approval_id: str | None) -> dict[str, Any]:
    server = get_server(server_id)
    if not server["enabled"]:
        raise McpError("Enable this MCP server before requesting a connection.")
    if not approval_id:
        if server["transport"] == "http":
            action = f"Connecting an MCP server sends JSON-RPC requests to {server['url']}."
        else:
            action = "Connecting an MCP server executes its configured command on this device."
        raise McpApprovalRequiredError(
            f"{action} Create an approval with kind 'mcp_connect', "
            f"subject_id '{server_id}', and payload {json.dumps(connect_payload(server))}."
        )
    try:
        consume_approval(approval_id, "mcp_connect", server_id, connect_payload(server))
    except ApprovalError as exc:
        raise McpApprovalRequiredError(str(exc)) from exc
    now = utc_now()
    try:
        if server["transport"] == "http":
            init_result, tools = await _http_discover(server["url"])
        else:
            init_result, tools = await _discover_tools(server["command"], server["args"])
    except McpError as exc:
        message = redact_text(str(exc))[:800]
        with get_connection() as connection:
            connection.execute(
                "UPDATE mcp_servers SET last_status = 'error', last_error = ?, tools_json = '[]', updated_at = ? WHERE id = ?",
                (message, now, server_id),
            )
            record_audit(connection, "mcp.connect.failed", server_id, message)
        raise McpConnectionError(message) from exc
    with get_connection() as connection:
        connection.execute(
            "UPDATE mcp_servers SET last_status = 'connected', last_error = '', tools_json = ?, updated_at = ? WHERE id = ?",
            (json_dumps(tools), now, server_id),
        )
        record_audit(
            connection,
            "mcp.connect",
            server_id,
            f"tools={len(tools)} server={truncate(str(init_result.get('serverInfo', {}).get('name', 'unknown')), 80)}",
        )
    result = get_server(server_id)
    result["server_info"] = init_result.get("serverInfo", {}) if isinstance(init_result, dict) else {}
    return result


async def call_tool(server_id: str, tool_name: str, arguments: dict[str, Any], approval_id: str | None) -> dict[str, Any]:
    server = get_server(server_id)
    if not server["enabled"]:
        raise McpError("Enable this MCP server before calling its tools.")
    if not isinstance(arguments, dict):
        raise McpError("Tool arguments must be an object.")
    if len(json_dumps(arguments)) > MAX_ARGUMENT_BYTES:
        raise McpError(f"Tool arguments must be {MAX_ARGUMENT_BYTES} characters or fewer.")
    known = {tool["name"] for tool in server["tools"]}
    if not known:
        raise McpError("No tools are discovered for this server yet. Connect with approval to refresh its tool list.")
    if tool_name not in known:
        raise McpError(f"Tool '{tool_name}' is not in the discovered tool list for this server.")
    payload = tool_call_payload(server, tool_name, arguments)
    if not approval_id:
        raise McpApprovalRequiredError(
            "MCP tool calls require explicit approval. Create an approval with kind 'mcp_tool_call', "
            f"subject_id '{server_id}', and payload {json.dumps(payload)[:600]}."
        )
    try:
        consume_approval(approval_id, "mcp_tool_call", server_id, payload)
    except ApprovalError as exc:
        raise McpApprovalRequiredError(str(exc)) from exc
    try:
        if server["transport"] == "http":
            result = await _http_invoke(server["url"], tool_name, arguments)
        else:
            result = await _invoke_tool(server["command"], server["args"], tool_name, arguments)
    except McpError as exc:
        safe_error = redact_text(str(exc))
        with get_connection() as connection:
            record_audit(connection, "mcp.tool_call.failed", server_id, f"tool={tool_name} error={truncate(safe_error, 300)}")
        if safe_error != str(exc):
            raise McpConnectionError(safe_error) from exc
        raise
    is_error = bool(result.get("isError"))
    serialized = json_dumps(result)
    if len(serialized) > MAX_RESULT_CHARS:
        result = {"truncated": True, "preview": serialized[:MAX_RESULT_CHARS], "note": "Result exceeded the 100,000-character limit."}
    with get_connection() as connection:
        record_audit(connection, "mcp.tool_call", server_id, f"tool={tool_name} is_error={is_error}")
    return {"server_id": server_id, "tool_name": tool_name, "is_error": is_error, "result": result}


def setup_requirements(server: dict[str, Any], kind: str = "mcp_connect") -> dict[str, Any]:
    if kind == "mcp_connect":
        payload = connect_payload(server)
    else:
        payload = tool_call_payload(server, "<tool name>", {})
    return {"kind": kind, "subject_id": server["id"], "payload": payload}
