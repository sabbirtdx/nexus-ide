from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override

from .conftest import (
    configure_mock_provider,
    openai_chat_response,
    openai_models_response,
    set_mock,
    sse_response,
)


def _configure_ollama(client: TestClient) -> None:
    response = client.put(
        "/api/v1/providers/ollama",
        json={
            "enabled": True,
            "base_url": "http://127.0.0.1:9998/",
            "default_model": "llama-fallback",
            "priority": 1,
        },
    )
    assert response.status_code == 200, response.text


def _send(client: TestClient, content: str = "ping") -> dict:
    chat = client.post("/api/v1/chats", json={})
    assert chat.status_code == 201, chat.text
    sent = client.post(f"/api/v1/chats/{chat.json()['id']}/messages", json={"content": content})
    assert sent.status_code == 200, sent.text
    return sent.json()


def test_complete_falls_back_to_next_model_on_retryable_failure(client: TestClient) -> None:
    configure_mock_provider(client, model="model-a")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            payload = openai_models_response("model-a")
            payload["data"].append(
                {
                    "id": "model-b",
                    "name": "model-b",
                    "context_length": 8192,
                    "supported_parameters": [],
                    "pricing": {"prompt": "0", "completion": "0"},
                }
            )
            return httpx.Response(200, json=payload)
        body = json.loads(request.content.decode("utf-8"))
        if body.get("model") == "model-a":
            return httpx.Response(503, json={"error": {"message": "primary model unavailable"}})
        return httpx.Response(200, json=openai_chat_response("served by fallback", model=str(body.get("model"))))

    set_mock(handler)
    discovered = client.post("/api/v1/providers/openai_compatible/discover")
    assert discovered.status_code == 200, discovered.text
    assert {item["id"] for item in discovered.json()["models"]} >= {"model-a", "model-b"}

    body = _send(client)
    assert body["provider_id"] == "openai_compatible"
    assert body["model"] == "model-b"
    assert body["assistant_message"]["content"] == "served by fallback"
    assert body["fallback"]["used"] is True
    assert body["fallback"]["prior_attempts"][0]["model"] == "model-a"
    assert "503" in body["fallback"]["prior_attempts"][0]["error"] or "unavailable" in body["fallback"]["prior_attempts"][0]["error"]


def test_complete_falls_back_to_next_provider_when_primary_is_down(client: TestClient) -> None:
    configure_mock_provider(client, model="mock-model", priority=1)
    _configure_ollama(client)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/chat"):
            return httpx.Response(503, json={"error": "ollama unavailable"})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json=openai_models_response("mock-model"))
        return httpx.Response(200, json=openai_chat_response("served by secondary provider"))

    set_mock(handler)

    body = _send(client)
    assert body["provider_id"] == "openai_compatible"
    assert body["assistant_message"]["content"] == "served by secondary provider"
    assert body["fallback"]["used"] is True
    assert body["fallback"]["prior_attempts"][0]["provider_id"] == "ollama"


def test_stream_falls_back_before_first_delta(client: TestClient) -> None:
    configure_mock_provider(client, model="model-a")
    _configure_ollama(client)

    def handler(request: httpx.Request) -> httpx.Response:
        body_text = request.content.decode("utf-8")
        if request.url.path.endswith("/api/chat"):
            return httpx.Response(503, json={"error": "ollama unavailable"})
        if '"stream":true' in body_text or '"stream": true' in body_text:
            return sse_response(
                [
                    {"choices": [{"delta": {"content": "streamed "}}]},
                    {"choices": [{"delta": {"content": "fallback"}}]},
                    {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}},
                ]
            )
        return httpx.Response(200, json=openai_chat_response("non-stream fallback"))

    set_mock(handler)

    chat = client.post("/api/v1/chats", json={})
    chat_id = chat.json()["id"]
    streamed = client.post(f"/api/v1/chats/{chat_id}/messages/stream", json={"content": "stream please"})
    assert streamed.status_code == 200, streamed.text
    text = streamed.text
    assert '"type":"fallback"' in text
    assert '"type":"meta"' in text
    assert '"text":"streamed "' in text
    assert '"text":"fallback"' in text
    assert '"type":"done"' in text

    fetched = client.get(f"/api/v1/chats/{chat_id}")
    assistants = [m for m in fetched.json()["messages"] if m["role"] == "assistant"]
    assert assistants[-1]["status"] == "complete"
    assert assistants[-1]["content"] == "streamed fallback"
    assert assistants[-1]["provider_id"] == "openai_compatible"


def test_manual_selection_never_falls_back(client: TestClient) -> None:
    configure_mock_provider(client, model="mock-model")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "manual provider down"}})

    set_mock(handler)

    chat = client.post("/api/v1/chats", json={})
    chat_id = chat.json()["id"]
    sent = client.post(
        f"/api/v1/chats/{chat_id}/messages",
        json={"content": "ping", "provider_id": "openai_compatible", "model": "mock-model"},
    )
    assert sent.status_code == 502, sent.text
    fetched = client.get(f"/api/v1/chats/{chat_id}")
    assistants = [m for m in fetched.json()["messages"] if m["role"] == "assistant"]
    assert assistants[-1]["status"] == "error"


def test_stream_fallback_respects_project_budget(client: TestClient, monkeypatch) -> None:
    configure_mock_provider(client, model="mock-model", priority=100)
    _configure_ollama(client)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path.endswith("/api/chat"):
            return httpx.Response(503, json={"error": "ollama unavailable"})
        return httpx.Response(200, json=openai_chat_response("should not be called"))

    set_mock(handler)
    monkeypatch.setattr(
        "app.providers.runtime.check_budget",
        lambda project_id, task_id=None: {"allowed": False, "reason": "Project budget exhausted."},
    )

    chat = client.post("/api/v1/chats", json={})
    chat_id = chat.json()["id"]
    streamed = client.post(
        f"/api/v1/chats/{chat_id}/messages/stream",
        json={"content": "budget guard"},
    )
    assert streamed.status_code == 200, streamed.text
    assert '"code":"budget"' in streamed.text
    assert "Project budget exhausted." in streamed.text
    assert requests == ["/api/chat"]
