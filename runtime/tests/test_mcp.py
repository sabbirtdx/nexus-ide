from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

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


def test_mcp_status_declares_supported_and_unsupported_transports(
    client: TestClient,
) -> None:
    overview = client.get("/api/v1/mcp")
    assert overview.status_code == 200
    body = overview.json()
    status = body["status"]
    assert status["transports"]["stdio"]["supported"] is True
    assert status["transports"]["http"]["supported"] is False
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

    tool_payload = {"server_id": server_id, "tool_name": "echo", "arguments": {"text": "hi"}}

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
        client, "mcp_tool_call", server_id, {"server_id": server_id, "tool_name": "echo", "arguments": {"text": "other"}}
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


def test_mcp_http_transport_is_not_implemented(client: TestClient) -> None:
    created = client.post(
        "/api/v1/mcp/servers",
        json={"name": "Remote MCP", "transport": "http", "url": "https://example.com/mcp"},
    )
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]

    connect = client.post(f"/api/v1/mcp/servers/{server_id}/connect", json={})
    assert connect.status_code == 400
    assert "not implemented" in connect.json()["detail"].lower()

    call = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": {}},
    )
    assert call.status_code == 400
    assert "not implemented" in call.json()["detail"].lower()

    requirements = client.get(f"/api/v1/mcp/servers/{server_id}/requirements")
    assert requirements.status_code == 200
    assert requirements.json()["kind"] == "mcp_connect"
    assert requirements.json()["payload"]["transport"] == "http"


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
