from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.mcp.service import McpConnectionError, _http_post
from app.providers.http import set_transport_override

from .conftest import approve

FAKE_MCP_SCRIPT = '''\
import json
import sys


def send(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        message = json.loads(line)
    except ValueError:
        continue
    method = message.get("method")
    request_id = message.get("id")
    if method == "initialize":
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fake-mcp", "version": "1.0.0"},
                },
            }
        )
    elif method == "tools/list":
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echo the provided text back.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"text": {"type": "string"}},
                                "required": ["text"],
                            },
                        }
                    ]
                },
            }
        )
    elif method == "tools/call":
        params = message.get("params") or {}
        arguments = params.get("arguments") or {}
        if arguments.get("fail"):
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32000, "message": "api_key=sk-abcdefghijklmnop"},
                }
            )
            continue
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": str(arguments.get("text", ""))}],
                    "isError": False,
                },
            }
        )
    elif request_id is not None:
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "Method not found"},
            }
        )
'''


def _create_stdio_server(client: TestClient, tmp_path: Path, *, enabled: bool = True) -> dict[str, Any]:
    script = tmp_path / "fake_mcp_server.py"
    script.write_text(FAKE_MCP_SCRIPT, encoding="utf-8")
    created = client.post(
        "/api/v1/mcp/servers",
        json={
            "name": "Fake MCP",
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(script)],
            "enabled": enabled,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_mcp_status_declares_supported_transports(
    client: TestClient,
) -> None:
    overview = client.get("/api/v1/mcp")
    assert overview.status_code == 200
    body = overview.json()
    status = body["status"]
    assert status["transports"]["stdio"]["supported"] is True
    assert status["transports"]["http"]["supported"] is True
    assert "HTTPS is required" in status["transports"]["http"]["security"]
    assert status["approval_required"] is True
    assert status["agent_direct_access"] is False
    assert body["servers"] == []


def test_mcp_connect_and_tool_call_require_fresh_matching_approvals(
    client: TestClient, tmp_path: Path
) -> None:
    server = _create_stdio_server(client, tmp_path)
    server_id = server["id"]
    connect_payload = {
        "server_id": server_id,
        "transport": "stdio",
        "command": server["command"],
        "args": server["args"],
    }

    no_approval = client.post(f"/api/v1/mcp/servers/{server_id}/connect", json={})
    assert no_approval.status_code == 403
    assert "mcp_connect" in no_approval.json()["detail"]

    approval_id = approve(client, "mcp_connect", server_id, connect_payload)
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": approval_id}
    )
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["last_status"] == "connected"
    assert body["last_error"] == ""
    assert [tool["name"] for tool in body["tools"]] == ["echo"]
    assert body["tools"][0]["input_schema"]["properties"]["text"]["type"] == "string"
    assert body["server_info"]["name"] == "fake-mcp"

    consumed = client.get(f"/api/v1/approvals/{approval_id}")
    assert consumed.json()["status"] == "consumed"

    tool_payload = {
        "server_id": server_id,
        "transport": "stdio",
        "command": server["command"],
        "args": server["args"],
        "tool_name": "echo",
        "arguments": {"text": "hi"},
    }

    call_no_approval = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}},
    )
    assert call_no_approval.status_code == 403
    assert "mcp_tool_call" in call_no_approval.json()["detail"]

    unknown_tool = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "nope", "arguments": {}},
    )
    assert unknown_tool.status_code == 400
    assert "discovered tool list" in unknown_tool.json()["detail"]

    tool_approval = approve(client, "mcp_tool_call", server_id, tool_payload)
    called = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}, "approval_id": tool_approval},
    )
    assert called.status_code == 200, called.text
    result = called.json()
    assert result["is_error"] is False
    assert result["result"]["content"][0]["text"] == "hi"

    replay = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}, "approval_id": tool_approval},
    )
    assert replay.status_code == 403

    wrong_arguments = approve(
        client, "mcp_tool_call", server_id, {**tool_payload, "arguments": {"text": "other"}}
    )
    mismatched = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}, "approval_id": wrong_arguments},
    )
    assert mismatched.status_code == 403


def test_mcp_disabled_server_cannot_connect(client: TestClient, tmp_path: Path) -> None:
    server = _create_stdio_server(client, tmp_path, enabled=False)
    approval_id = approve(
        client,
        "mcp_connect",
        server["id"],
        {
            "server_id": server["id"],
            "transport": "stdio",
            "command": server["command"],
            "args": server["args"],
        },
    )
    response = client.post(
        f"/api/v1/mcp/servers/{server['id']}/connect", json={"approval_id": approval_id}
    )
    assert response.status_code == 400
    assert "Enable" in response.json()["detail"]


def _mcp_http_handler(request: httpx.Request) -> httpx.Response:
    message = json.loads(request.content.decode("utf-8"))
    method = message.get("method")
    request_id = message.get("id")
    if method == "notifications/initialized":
        return httpx.Response(202)
    if method == "initialize":
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fake-http-mcp", "version": "1.0.0"},
                },
            },
            headers={"mcp-session-id": "session-1"},
        )
    if method == "tools/list":
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo the provided text back.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}},
                            "required": ["text"],
                        },
                    }
                ]
            },
        }
        # Exercise the text/event-stream response parser.
        return httpx.Response(
            200,
            text="event: message\ndata: " + json.dumps(payload) + "\n\n",
            headers={"content-type": "text/event-stream"},
        )
    if method == "tools/call":
        if request.headers.get("mcp-session-id") != "session-1":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32602, "message": "missing or wrong session id"},
                },
            )
        params = message.get("params") or {}
        arguments = params.get("arguments") or {}
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": str(arguments.get("text", ""))}],
                    "isError": False,
                },
            },
        )
    return httpx.Response(
        200,
        json={"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}},
    )


def test_mcp_http_connect_and_tool_call_with_mock_transport(client: TestClient) -> None:
    set_transport_override(httpx.MockTransport(_mcp_http_handler))
    url = "http://127.0.0.1:8765/mcp"
    created = client.post(
        "/api/v1/mcp/servers",
        json={"name": "Remote MCP", "transport": "http", "url": url, "enabled": True},
    )
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]
    connect_payload = {"server_id": server_id, "transport": "http", "url": url}

    requirements = client.get(f"/api/v1/mcp/servers/{server_id}/requirements")
    assert requirements.status_code == 200
    assert requirements.json()["kind"] == "mcp_connect"
    assert requirements.json()["payload"] == connect_payload

    no_approval = client.post(f"/api/v1/mcp/servers/{server_id}/connect", json={})
    assert no_approval.status_code == 403
    assert "mcp_connect" in no_approval.json()["detail"]
    assert url in no_approval.json()["detail"]

    approval_id = approve(client, "mcp_connect", server_id, connect_payload)
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": approval_id}
    )
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["last_status"] == "connected"
    assert body["last_error"] == ""
    assert [tool["name"] for tool in body["tools"]] == ["echo"]
    assert body["tools"][0]["input_schema"]["properties"]["text"]["type"] == "string"
    assert body["server_info"]["name"] == "fake-http-mcp"

    consumed = client.get(f"/api/v1/approvals/{approval_id}")
    assert consumed.json()["status"] == "consumed"

    tool_payload = {
        "server_id": server_id,
        "transport": "http",
        "url": url,
        "tool_name": "echo",
        "arguments": {"text": "hi"},
    }
    call_no_approval = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}},
    )
    assert call_no_approval.status_code == 403
    assert "mcp_tool_call" in call_no_approval.json()["detail"]

    tool_approval = approve(client, "mcp_tool_call", server_id, tool_payload)
    called = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}, "approval_id": tool_approval},
    )
    assert called.status_code == 200, called.text
    result = called.json()
    assert result["is_error"] is False
    assert result["result"]["content"][0]["text"] == "hi"


def test_mcp_http_rejects_unsafe_urls(client: TestClient) -> None:
    cases = [
        {"url": "http://169.254.169.254/latest/meta-data/", "expected": "Link-local"},
        {"url": "http://example.com/mcp", "expected": "HTTPS"},
        {"url": "https://user:pass@example.com/mcp", "expected": "credentials"},
        {"url": "ftp://example.com/mcp", "expected": "http:// or https://"},
    ]
    for index, case in enumerate(cases):
        created = client.post(
            "/api/v1/mcp/servers",
            json={"name": f"Unsafe {index}", "transport": "http", "url": case["url"]},
        )
        assert created.status_code == 400, created.text
        assert case["expected"] in created.json()["detail"], created.json()["detail"]


def test_mcp_server_crud_and_validation(client: TestClient, tmp_path: Path) -> None:
    script = tmp_path / "server.py"
    script.write_text(FAKE_MCP_SCRIPT, encoding="utf-8")

    missing_command = client.post(
        "/api/v1/mcp/servers",
        json={"name": "No command", "transport": "stdio", "enabled": True},
    )
    assert missing_command.status_code == 400

    missing_url = client.post(
        "/api/v1/mcp/servers",
        json={"name": "No url", "transport": "http"},
    )
    assert missing_url.status_code == 400

    server = _create_stdio_server(client, tmp_path)
    server_id = server["id"]

    updated = client.patch(
        f"/api/v1/mcp/servers/{server_id}",
        json={"enabled": False, "name": "Renamed Fake MCP"},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Renamed Fake MCP"
    assert updated.json()["enabled"] is False

    requirements = client.get(f"/api/v1/mcp/servers/{server_id}/requirements")
    assert requirements.status_code == 200
    assert requirements.json()["kind"] == "mcp_connect"

    listed = client.get("/api/v1/mcp/servers")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = client.delete(f"/api/v1/mcp/servers/{server_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    missing = client.get(f"/api/v1/mcp/servers/{server_id}")
    assert missing.status_code == 404


def test_mcp_stdio_tool_error_redacts_remote_credentials(client: TestClient, tmp_path: Path) -> None:
    server = _create_stdio_server(client, tmp_path)
    server_id = server["id"]
    connect_payload = {
        "server_id": server_id,
        "transport": "stdio",
        "command": server["command"],
        "args": server["args"],
    }
    connect_approval = approve(client, "mcp_connect", server_id, connect_payload)
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": connect_approval}
    )
    assert connected.status_code == 200, connected.text

    arguments = {"fail": True}
    tool_payload = {
        "server_id": server_id,
        "transport": "stdio",
        "command": server["command"],
        "args": server["args"],
        "tool_name": "echo",
        "arguments": arguments,
    }
    tool_approval = approve(client, "mcp_tool_call", server_id, tool_payload)
    response = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": arguments, "approval_id": tool_approval},
    )
    assert response.status_code == 502
    assert "sk-abcdefghijklmnop" not in response.json()["detail"]
    assert "[REDACTED]" in response.json()["detail"]


def test_mcp_http_error_response_redacts_remote_credentials() -> None:
    async def exercise() -> str:
        transport = httpx.MockTransport(
            lambda _request: httpx.Response(502, text="upstream failed: api_key=supersecretvalue123")
        )
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(McpConnectionError) as error:
                await _http_post(client, "https://mcp.example.test/mcp", {"jsonrpc": "2.0"})
        return str(error.value)

    message = asyncio.run(exercise())
    assert "supersecretvalue123" not in message
    assert "[REDACTED]" in message


def test_mcp_configuration_change_invalidates_discovered_tools(
    client: TestClient, tmp_path: Path
) -> None:
    server = _create_stdio_server(client, tmp_path)
    server_id = server["id"]
    connect_payload = {
        "server_id": server_id,
        "transport": "stdio",
        "command": server["command"],
        "args": server["args"],
    }
    approval_id = approve(client, "mcp_connect", server_id, connect_payload)
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": approval_id}
    )
    assert connected.status_code == 200
    assert connected.json()["tools"]

    changed = client.patch(
        f"/api/v1/mcp/servers/{server_id}",
        json={"args": [*server["args"], "changed-config"]},
    )
    assert changed.status_code == 200
    assert changed.json()["tools"] == []
    assert changed.json()["last_status"] == "not_tested"

    stale_call = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {"text": "hi"}},
    )
    assert stale_call.status_code == 400
    assert "No tools are discovered" in stale_call.json()["detail"]


def test_mcp_http_response_size_is_bounded() -> None:
    from app.mcp.service import MAX_HTTP_RESPONSE_BYTES

    async def exercise() -> None:
        transport = httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                content=b"x" * (MAX_HTTP_RESPONSE_BYTES + 1),
                headers={"content-type": "application/json"},
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(McpConnectionError, match="response exceeded"):
                await _http_post(
                    client,
                    "https://mcp.example.test/mcp",
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                )

    asyncio.run(exercise())


def test_mcp_oversized_tool_schemas_are_ignored() -> None:
    from app.mcp.service import MAX_TOOL_SCHEMA_BYTES, _absorb_tools

    tools: list[dict[str, Any]] = []
    _absorb_tools(
        tools,
        [
            {"name": "safe", "inputSchema": {"type": "object"}},
            {"name": "oversized", "inputSchema": {"description": "x" * MAX_TOOL_SCHEMA_BYTES}},
        ],
    )
    assert [tool["name"] for tool in tools] == ["safe"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group cleanup")
def test_mcp_terminate_kills_stdio_child_processes(tmp_path: Path) -> None:
    from app.mcp.service import _start_session, _terminate

    child_pid_file = tmp_path / "child.pid"
    script = tmp_path / "parent_mcp.py"
    script.write_text(
        """import json
import subprocess
import sys

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write(str(child.pid))

for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({
            "jsonrpc": "2.0",
            "id": message["id"],
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "serverInfo": {"name": "parent", "version": "1"},
            },
        }), flush=True)
""",
        encoding="utf-8",
    )

    async def exercise() -> int:
        process, _ = await _start_session(sys.executable, [str(script), str(child_pid_file)], 5.0)
        deadline = time.monotonic() + 3.0
        while not child_pid_file.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert child_pid_file.exists(), "MCP child process did not start"
        child_pid = int(child_pid_file.read_text(encoding="utf-8"))
        await _terminate(process)
        return child_pid

    child_pid = asyncio.run(exercise())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        # A killed orphan may briefly remain as a zombie until reaped by init.
        stat_path = Path(f"/proc/{child_pid}/stat")
        if stat_path.exists() and stat_path.read_text(encoding="utf-8").split()[2:3] == ["Z"]:
            break
        time.sleep(0.02)
    else:
        pytest.fail("MCP child process survived process-group cleanup")
