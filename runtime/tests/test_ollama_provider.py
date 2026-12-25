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
    monkeypatch.setenv("NEXUS_OLLAMA_URL", "http://127.0.0.1:11434")
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client


def mock_ollama(monkeypatch: pytest.MonkeyPatch, handler):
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

    monkeypatch.setattr("app.providers.ollama.httpx.AsyncClient", FakeAsyncClient)


def test_ollama_status_reports_connected_and_model_count(client, monkeypatch):
    def handler(method, url, payload):
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.2"}]})
    mock_ollama(monkeypatch, handler)

    response = client.get("/api/v1/providers/ollama/status")
    assert response.status_code == 200
    assert response.json()["status"] == "connected"
    assert response.json()["model_count"] == 2


def test_ollama_models_returns_only_valid_model_fields(client, monkeypatch):
    def handler(method, url, payload):
        return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b", "size": 123, "modified_at": "today"}, {"name": 42}]})
    mock_ollama(monkeypatch, handler)

    response = client.get("/api/v1/providers/ollama/models")
    assert response.status_code == 200
    assert response.json()["models"] == [{"name": "qwen2.5:7b", "size": 123, "modified_at": "today"}]


def test_ollama_chat_sends_non_streaming_prompt_and_returns_response(client, monkeypatch):
    captured = {}
    def handler(method, url, payload):
        captured.update(method=method, url=url, payload=payload)
        return httpx.Response(200, json={"message": {"content": "Hello from local model."}, "done": True, "total_duration": 99})
    mock_ollama(monkeypatch, handler)

    response = client.post("/api/v1/providers/ollama/chat", json={"model": "qwen2.5:7b", "prompt": "Say hello"})
    assert response.status_code == 200
    assert response.json()["response"] == "Hello from local model."
    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured["payload"]["stream"] is False
    assert captured["payload"]["messages"][0]["content"] == "Say hello"


def test_ollama_rejects_non_loopback_endpoint(client, monkeypatch):
    monkeypatch.setenv("NEXUS_OLLAMA_URL", "http://example.com:11434")
    response = client.get("/api/v1/providers/ollama/models")
    assert response.status_code == 400


def test_ollama_rejects_remote_and_https_urls_with_local_only_policy(client, monkeypatch):
    for endpoint in ("https://127.0.0.1:11434", "http://192.168.1.5:11434", "http://127.0.0.1:11434/api"):
        monkeypatch.setenv("NEXUS_OLLAMA_URL", endpoint)
        response = client.get("/api/v1/providers/ollama/models")
        assert response.status_code == 400


def test_ollama_chat_validates_prompt_limits(client):
    response = client.post("/api/v1/providers/ollama/chat", json={"model": "qwen2.5", "prompt": " "})
    assert response.status_code == 422
    too_long = client.post("/api/v1/providers/ollama/chat", json={"model": "qwen2.5", "prompt": "x" * 20_001})
    assert too_long.status_code == 422
