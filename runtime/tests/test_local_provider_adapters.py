from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from .conftest import openai_chat_response, openai_models_response, set_mock


def _configure_local_provider(
    client: TestClient,
    provider_id: str,
    *,
    base_url: str,
    model: str,
) -> dict:
    response = client.put(
        f"/api/v1/providers/{provider_id}",
        json={
            "enabled": True,
            "base_url": base_url,
            "default_model": model,
            "priority": 1,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["classification"] == "local"
    assert body["requires_paid_opt_in"] is False
    return body


def _send_message(client: TestClient, content: str = "ping") -> dict:
    created = client.post("/api/v1/chats", json={})
    assert created.status_code == 201, created.text
    sent = client.post(
        f"/api/v1/chats/{created.json()['id']}/messages",
        json={"content": content},
    )
    assert sent.status_code == 200, sent.text
    return sent.json()


def test_ollama_native_discovery_and_chat_without_api_key(client: TestClient) -> None:
    _configure_local_provider(
        client,
        "ollama",
        base_url="http://127.0.0.1:11434",
        model="qwen2.5-coder:7b",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5-coder:7b",
                            "details": {"context_length": 32768},
                            "capabilities": ["tools"],
                        }
                    ]
                },
            )
        if request.url.path == "/api/chat":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["model"] == "qwen2.5-coder:7b"
            return httpx.Response(
                200,
                json={
                    "model": payload["model"],
                    "message": {"role": "assistant", "content": "Ollama local response"},
                    "prompt_eval_count": 12,
                    "eval_count": 4,
                },
            )
        raise AssertionError(f"Unexpected Ollama request: {request.url}")

    set_mock(handler)

    tested = client.post("/api/v1/providers/ollama/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert tested.json()["models"][0]["id"] == "qwen2.5-coder:7b"
    assert tested.json()["models"][0]["context_window"] == 32768

    result = _send_message(client)
    assert result["provider_id"] == "ollama"
    assert result["model"] == "qwen2.5-coder:7b"
    assert result["assistant_message"]["content"] == "Ollama local response"


def test_ollama_streaming_uses_native_ndjson_protocol(client: TestClient) -> None:
    _configure_local_provider(
        client,
        "ollama",
        base_url="http://127.0.0.1:11434",
        model="llama3.2",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["stream"] is True
        body = (
            '{"message":{"role":"assistant","content":"local "},"done":false}\n'
            '{"message":{"role":"assistant","content":"stream"},"done":false}\n'
            '{"done":true,"prompt_eval_count":8,"eval_count":2}\n'
        )
        return httpx.Response(
            200,
            content=body.encode("utf-8"),
            headers={"content-type": "application/x-ndjson"},
        )

    set_mock(handler)

    created = client.post("/api/v1/chats", json={})
    assert created.status_code == 201, created.text
    response = client.post(
        f"/api/v1/chats/{created.json()['id']}/messages/stream",
        json={"content": "stream please"},
    )
    assert response.status_code == 200, response.text
    assert '"type":"delta"' in response.text
    assert "local " in response.text
    assert "stream" in response.text
    assert '"provider_id":"ollama"' in response.text


def test_lm_studio_openai_compatible_discovery_and_chat_without_api_key(
    client: TestClient,
) -> None:
    _configure_local_provider(
        client,
        "lm_studio",
        base_url="http://127.0.0.1:1234/v1",
        model="local-coder",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=openai_models_response("local-coder"))
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["model"] == "local-coder"
            return httpx.Response(
                200,
                json=openai_chat_response("LM Studio local response", "local-coder"),
            )
        raise AssertionError(f"Unexpected LM Studio request: {request.url}")

    set_mock(handler)

    tested = client.post("/api/v1/providers/lm_studio/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert tested.json()["models"][0]["id"] == "local-coder"

    result = _send_message(client)
    assert result["provider_id"] == "lm_studio"
    assert result["model"] == "local-coder"
    assert result["assistant_message"]["content"] == "LM Studio local response"
