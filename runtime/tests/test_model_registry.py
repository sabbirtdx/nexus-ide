from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.providers import registry


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client


def patch_catalog(monkeypatch, ollama_models=None, compatible_models=None):
    async def ollama_status():
        return {
            "provider": "ollama",
            "status": "connected" if ollama_models is not None else "offline",
            "endpoint": "http://127.0.0.1:11434",
            "model_count": len(ollama_models or []),
        }

    async def compatible_status():
        return {
            "provider": "openai_compatible",
            "status": "connected" if compatible_models is not None else "offline",
            "endpoint": "http://127.0.0.1:1234/v1",
            "model_count": len(compatible_models or []),
        }

    async def list_ollama():
        return ollama_models or []

    async def list_compatible():
        return compatible_models or []

    monkeypatch.setattr(registry.ollama, "get_status", ollama_status)
    monkeypatch.setattr(registry.ollama, "list_models", list_ollama)
    monkeypatch.setattr(registry.openai_compatible, "get_status", compatible_status)
    monkeypatch.setattr(registry.openai_compatible, "list_models", list_compatible)


def test_unified_catalog_lists_both_local_providers(client, monkeypatch):
    patch_catalog(
        monkeypatch,
        [{"name": "qwen-coder", "size": 123}],
        [{"name": "local-chat"}],
    )
    response = client.get("/api/v1/providers")
    assert response.status_code == 200
    body = response.json()
    assert body["policy"] == "local_only"
    assert body["model_count"] == 2
    assert [item["provider"] for item in body["models"]] == [
        "ollama",
        "openai_compatible",
    ]


def test_router_prefers_ollama_deterministically(client, monkeypatch):
    patch_catalog(
        monkeypatch,
        [{"name": "qwen-coder", "size": 123}],
        [{"name": "local-chat"}],
    )
    response = client.post("/api/v1/models/route", json={"task_type": "coding"})
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "ollama"
    assert body["model"] == "qwen-coder"
    assert body["hosted_fallback"] is False
    assert body["execution_scope"] == "local_device"


def test_router_honors_explicit_provider_and_model(client, monkeypatch):
    patch_catalog(
        monkeypatch,
        [{"name": "qwen-coder", "size": 123}],
        [{"name": "local-chat"}],
    )
    response = client.post(
        "/api/v1/models/route",
        json={
            "task_type": "chat",
            "preferred_provider": "openai_compatible",
            "model": "local-chat",
        },
    )
    assert response.status_code == 200
    assert response.json()["provider"] == "openai_compatible"
    assert response.json()["model"] == "local-chat"


def test_router_never_falls_back_when_requested_provider_offline(client, monkeypatch):
    patch_catalog(monkeypatch, [{"name": "qwen-coder", "size": 123}], None)
    response = client.post(
        "/api/v1/models/route",
        json={"preferred_provider": "openai_compatible"},
    )
    assert response.status_code == 409


def test_router_returns_conflict_when_no_local_models(client, monkeypatch):
    patch_catalog(monkeypatch, None, None)
    response = client.post("/api/v1/models/route", json={"task_type": "reasoning"})
    assert response.status_code == 409
