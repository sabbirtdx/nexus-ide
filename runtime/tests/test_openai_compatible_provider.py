from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_OPENAI_COMPAT_URL", "http://127.0.0.1:1234/v1")
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client


def mock_server(monkeypatch: pytest.MonkeyPatch, handler):
    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self.handler = handler

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            response = self.handler("GET", url, None)
            response.request = httpx.Request("GET", url)
            return response

        async def post(self, url, json):
            response = self.handler("POST", url, json)
            response.request = httpx.Request("POST", url)
            return response

    monkeypatch.setattr("app.providers.openai_compatible.httpx.AsyncClient", FakeAsyncClient)


def test_compatible_status_and_models(client, monkeypatch):
    def handler(method, url, payload):
        return httpx.Response(200, json={"data": [{"id": "local-model"}, {"id": "coder-model"}]})
    mock_server(monkeypatch, handler)

    status = client.get("/api/v1/providers/openai-compatible/status")
    models = client.get("/api/v1/providers/openai-compatible/models")
    assert status.status_code == 200
    assert status.json()["status"] == "connected"
    assert status.json()["model_count"] == 2
    assert models.json()["models"] == [{"name": "local-model"}, {"name": "coder-model"}]


def test_compatible_chat_uses_non_streaming_chat_completions(client, monkeypatch):
    captured = {}
    def handler(method, url, payload):
        captured.update(method=method, url=url, payload=payload)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Local compatible response"}}],
            "usage": {"total_tokens": 17},
        })
    mock_server(monkeypatch, handler)

    response = client.post(
        "/api/v1/providers/openai-compatible/chat",
        json={"model": "local-model", "prompt": "Explain a function"},
    )
    assert response.status_code == 200
    assert response.json()["response"] == "Local compatible response"
    assert response.json()["total_tokens"] == 17
    assert captured["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert captured["payload"]["stream"] is False


def test_compatible_provider_rejects_non_loopback_endpoint(client, monkeypatch):
    for endpoint in (
        "http://example.com/v1",
        "https://127.0.0.1:1234/v1",
        "http://192.168.1.10:1234/v1",
        "http://127.0.0.1:1234",
    ):
        monkeypatch.setenv("NEXUS_OPENAI_COMPAT_URL", endpoint)
        response = client.get("/api/v1/providers/openai-compatible/models")
        assert response.status_code == 400


def test_compatible_chat_rejects_empty_prompt(client):
    response = client.post(
        "/api/v1/providers/openai-compatible/chat",
        json={"model": "local-model", "prompt": " "},
    )
    assert response.status_code == 422
