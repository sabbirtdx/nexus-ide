"""Live loopback integration tests: real sockets and a real MCP subprocess.

These tests do not use mocked httpx transports. They start small stub servers
on 127.0.0.1 ephemeral ports and speak real HTTP over loopback, and they spawn
the shipped ``plugins/hello-mcp/server.py`` as a real MCP stdio subprocess.
They exercise the runtime's own adapters, approval gates, and streaming code
end to end on this host. They do NOT contact third-party services: real
Ollama / LM Studio / OpenAI / GitHub endpoints still require user credentials
and network access and remain unverified by the developer.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from .conftest import approve

REPO_ROOT = Path(__file__).resolve().parents[2]
HELLO_MCP_SERVER = REPO_ROOT / "plugins" / "hello-mcp" / "server.py"


class _StubServer:
    def __init__(self, handler: type[BaseHTTPRequestHandler]):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload).encode("utf-8")


@pytest.fixture
def openai_stub() -> Iterator[dict[str, Any]]:
    hits: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:  # silence test output
            return

        def _reply(self, status: int, payload: Any) -> None:
            raw = _json_bytes(payload)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            hits.append({"method": "GET", "path": self.path})
            if self.path.rstrip("/").endswith("/models"):
                self._reply(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {"id": "stub-good", "object": "model", "context_length": 8192},
                            {"id": "stub-bad", "object": "model", "context_length": 8192},
                        ],
                    },
                )
            else:
                self._reply(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("content-length", "0") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                body = {}
            hits.append({"method": "POST", "path": self.path, "body": body})
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self._reply(404, {"error": {"message": "not found"}})
                return
            model = str(body.get("model") or "stub-good")
            if model == "stub-bad":
                self._reply(503, {"error": {"message": "stub-bad is overloaded"}})
                return
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                for chunk in ("pong ", "from ", "loopback"):
                    payload = {
                        "id": "cmpl-live",
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": chunk}, "finish_reason": None}],
                    }
                    self.wfile.write(b"data: " + _json_bytes(payload) + b"\n\n")
                    self.wfile.flush()
                final = {
                    "id": "cmpl-live",
                    "object": "chat.completion.chunk",
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7},
                }
                self.wfile.write(b"data: " + _json_bytes(final) + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            self._reply(
                200,
                {
                    "id": "cmpl-live",
                    "object": "chat.completion",
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "pong from loopback"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 6, "completion_tokens": 3, "total_tokens": 9},
                },
            )

    server = _StubServer(Handler)
    try:
        yield {"base_url": f"{server.base_url}/v1", "hits": hits}
    finally:
        server.close()


@pytest.fixture
def mcp_http_stub() -> Iterator[dict[str, Any]]:
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:
            return

        def _reply(self, status: int, payload: Any | None = None) -> None:
            raw = b"" if payload is None else _json_bytes(payload)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("content-length", "0") or 0)
            try:
                message = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                message = {}
            if self.path != "/mcp":
                self._reply(404, {"detail": "not found"})
                return
            method = message.get("method")
            msg_id = message.get("id")
            hits.append(str(method))
            if method == "initialize":
                self._reply(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "live-http-mcp", "version": "1.0.0"},
                        },
                    },
                )
            elif method == "notifications/initialized":
                self._reply(202, None)
            elif method == "tools/list":
                self._reply(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "tools": [
                                {
                                    "name": "ping",
                                    "description": "Ping over HTTP.",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"text": {"type": "string"}},
                                        "required": ["text"],
                                    },
                                }
                            ]
                        },
                    },
                )
            elif method == "tools/call":
                params = message.get("params") or {}
                arguments = params.get("arguments") or {}
                self._reply(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {
                            "content": [
                                {"type": "text", "text": f"http-mcp pong: {arguments.get('text', '')}"}
                            ],
                            "isError": False,
                        },
                    },
                )
            else:
                self._reply(
                    200,
                    {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": "Method not found"}},
                )

    server = _StubServer(Handler)
    try:
        yield {"url": f"{server.base_url}/mcp", "hits": hits}
    finally:
        server.close()


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_openai_compatible_provider_over_real_loopback_http(
    client: TestClient, openai_stub: dict[str, Any]
) -> None:
    configured = client.put(
        "/api/v1/providers/openai_compatible",
        json={
            "enabled": True,
            "base_url": openai_stub["base_url"],
            "default_model": "stub-good",
            "priority": 1,
        },
    )
    assert configured.status_code == 200, configured.text

    tested = client.post("/api/v1/providers/openai_compatible/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["status"] == "connected"
    assert any(hit["method"] == "GET" and hit["path"].endswith("/models") for hit in openai_stub["hits"])

    discovered = client.post("/api/v1/providers/openai_compatible/discover")
    assert discovered.status_code == 200, discovered.text
    assert {item["id"] for item in discovered.json()["models"]} == {"stub-good", "stub-bad"}

    chat = client.post("/api/v1/chats", json={"title": "Live stub chat"})
    assert chat.status_code == 201
    chat_id = chat.json()["id"]

    sent = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "ping"})
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["provider_id"] == "openai_compatible"
    assert body["model"] == "stub-good"
    assert body["assistant_message"]["content"] == "pong from loopback"
    assert body["usage"]["total_tokens"] == 9

    streamed = client.post(
        f"/api/v1/chats/{chat_id}/messages/stream", json={"content": "stream please"}
    )
    assert streamed.status_code == 200, streamed.text
    assert "text/event-stream" in streamed.headers["content-type"]
    text = streamed.text
    assert '"type":"start"' in text and '"type":"done"' in text
    assert "pong " in text and "loopback" in text

    fetched = client.get(f"/api/v1/chats/{chat_id}").json()
    assistants = [m for m in fetched["messages"] if m["role"] == "assistant"]
    assert assistants[-1]["content"] == "pong from loopback"
    assert assistants[-1]["status"] == "complete"

    chat_posts = [hit for hit in openai_stub["hits"] if hit["path"].endswith("/chat/completions")]
    assert len(chat_posts) == 2
    assert chat_posts[0]["body"]["stream"] is False
    assert chat_posts[1]["body"]["stream"] is True


def test_retryable_failure_falls_back_to_next_model_over_real_sockets(
    client: TestClient, openai_stub: dict[str, Any]
) -> None:
    configured = client.put(
        "/api/v1/providers/openai_compatible",
        json={
            "enabled": True,
            "base_url": openai_stub["base_url"],
            "default_model": "stub-bad",
            "priority": 1,
        },
    )
    assert configured.status_code == 200, configured.text
    assert client.post("/api/v1/providers/openai_compatible/discover").status_code == 200

    chat_id = client.post("/api/v1/chats", json={}).json()["id"]
    sent = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "try fallback"})
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["provider_id"] == "openai_compatible"
    assert body["model"] == "stub-good"
    assert body["assistant_message"]["content"] == "pong from loopback"
    assert body["fallback"]["used"] is True

    models_tried = [
        hit["body"]["model"]
        for hit in openai_stub["hits"]
        if hit.get("path", "").endswith("/chat/completions")
    ]
    # The retryable model is retried with backoff before falling back to stub-good.
    assert len(models_tried) >= 2
    assert models_tried[0] == "stub-bad" and models_tried[-1] == "stub-good"
    assert set(models_tried[:-1]) == {"stub-bad"}


def test_unreachable_provider_is_reported_honestly(client: TestClient) -> None:
    port = _closed_port()
    configured = client.put(
        "/api/v1/providers/openai_compatible",
        json={
            "enabled": True,
            "base_url": f"http://127.0.0.1:{port}/v1",
            "default_model": "stub-good",
            "priority": 1,
        },
    )
    assert configured.status_code == 200, configured.text

    tested = client.post("/api/v1/providers/openai_compatible/test")
    assert tested.status_code == 200, tested.text
    test_body = tested.json()
    assert test_body["ok"] is False
    assert test_body["status"] == "error"
    assert test_body["error"]
    assert test_body["model_count"] == 0

    chat_id = client.post("/api/v1/chats", json={}).json()["id"]
    failed = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "ping"})
    assert failed.status_code == 502
    assert failed.json()["detail"]
    messages = client.get(f"/api/v1/chats/{chat_id}").json()["messages"]
    assert messages[-1]["role"] == "assistant" and messages[-1]["status"] == "error"
    assert messages[-1]["error"]


def test_shipped_hello_mcp_stdio_server_over_real_subprocess(client: TestClient) -> None:
    assert HELLO_MCP_SERVER.is_file(), "the repository ships plugins/hello-mcp/server.py"
    created = client.post(
        "/api/v1/mcp/servers",
        json={
            "name": "Hello MCP (real subprocess)",
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(HELLO_MCP_SERVER)],
            "enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]

    requirements = client.get(f"/api/v1/mcp/servers/{server_id}/requirements")
    assert requirements.status_code == 200
    connect_approval = approve(client, "mcp_connect", server_id, requirements.json()["payload"])
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": connect_approval}
    )
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["last_status"] == "connected"
    assert [tool["name"] for tool in body["tools"]] == ["echo"]
    assert body["server_info"]["name"] == "hello-mcp"

    arguments = {"message": "from a real stdio subprocess"}
    tool_approval = approve(
        client,
        "mcp_tool_call",
        server_id,
        {
            "server_id": server_id,
            "transport": "stdio",
            "command": created.json()["command"],
            "args": created.json()["args"],
            "tool_name": "echo",
            "arguments": arguments,
        },
    )
    called = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "echo", "arguments": arguments, "approval_id": tool_approval},
    )
    assert called.status_code == 200, called.text
    result = called.json()
    assert result["is_error"] is False
    assert result["result"]["content"][0]["text"] == "hello-mcp says: from a real stdio subprocess"


def test_mcp_http_transport_over_real_loopback_http(
    client: TestClient, mcp_http_stub: dict[str, Any]
) -> None:
    created = client.post(
        "/api/v1/mcp/servers",
        json={
            "name": "Live HTTP MCP",
            "transport": "http",
            "url": mcp_http_stub["url"],
            "enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    server_id = created.json()["id"]

    requirements = client.get(f"/api/v1/mcp/servers/{server_id}/requirements")
    assert requirements.status_code == 200
    connect_approval = approve(client, "mcp_connect", server_id, requirements.json()["payload"])
    connected = client.post(
        f"/api/v1/mcp/servers/{server_id}/connect", json={"approval_id": connect_approval}
    )
    assert connected.status_code == 200, connected.text
    body = connected.json()
    assert body["last_status"] == "connected"
    assert [tool["name"] for tool in body["tools"]] == ["ping"]
    assert body["server_info"]["name"] == "live-http-mcp"

    arguments = {"text": "hello over loopback"}
    tool_approval = approve(
        client,
        "mcp_tool_call",
        server_id,
        {
            "server_id": server_id,
            "transport": "http",
            "url": mcp_http_stub["url"],
            "tool_name": "ping",
            "arguments": arguments,
        },
    )
    called = client.post(
        f"/api/v1/mcp/servers/{server_id}/tools/call",
        json={"tool_name": "ping", "arguments": arguments, "approval_id": tool_approval},
    )
    assert called.status_code == 200, called.text
    result = called.json()
    assert result["is_error"] is False
    assert result["result"]["content"][0]["text"] == "http-mcp pong: hello over loopback"
    assert mcp_http_stub["hits"].count("initialize") >= 2
    assert "tools/list" in mcp_http_stub["hits"]
    assert "tools/call" in mcp_http_stub["hits"]
