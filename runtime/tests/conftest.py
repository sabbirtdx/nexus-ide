from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.providers.http import set_transport_override


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    # Functional suites exercise many endpoints back-to-back; rate limiting gets
    # its own dedicated tests with an explicitly configured low limit.
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    set_transport_override(None)
    with TestClient(app, headers={"host": "127.0.0.1"}, client=("127.0.0.1", 50000)) as test_client:
        yield test_client
    set_transport_override(None)


def create_project(client: TestClient, name: str = "Sample Project") -> dict[str, Any]:
    response = client.post("/api/v1/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def configure_mock_provider(
    client: TestClient,
    *,
    model: str = "mock-model",
    base_url: str = "http://127.0.0.1:9999/v1",
    priority: int = 1,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "enabled": True,
        "base_url": base_url,
        "default_model": model,
        "priority": priority,
        **extra,
    }
    response = client.put("/api/v1/providers/openai_compatible", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def approve(
    client: TestClient,
    kind: str,
    subject_id: str,
    payload: dict[str, Any] | None = None,
    note: str = "approved for test",
) -> str:
    created = client.post(
        "/api/v1/approvals",
        json={"kind": kind, "subject_id": subject_id, "payload": payload or {}, "reason": "test"},
    )
    assert created.status_code == 201, created.text
    approval_id = created.json()["id"]
    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"approved": True, "note": note},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    return approval_id


def set_mock(handler: Callable[[httpx.Request], Any]) -> None:
    set_transport_override(httpx.MockTransport(handler))


def openai_chat_response(content: str, model: str = "mock-model") -> dict[str, Any]:
    return {
        "id": "chatcmpl-mock",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def openai_models_response(model: str = "mock-model") -> dict[str, Any]:
    return {
        "data": [
            {
                "id": model,
                "name": model,
                "context_length": 8192,
                "supported_parameters": ["tools"],
                "pricing": {"prompt": "0", "completion": "0"},
            }
        ]
    }


def sse_response(events: list[dict[str, Any]]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    body += "data: [DONE]\n\n"
    return httpx.Response(
        200,
        content=body.encode("utf-8"),
        headers={"content-type": "text/event-stream"},
    )


def agent_output_content(
    *,
    summary: str = "Mocked agent summary.",
    files: list[dict[str, Any]] | None = None,
) -> str:
    return json.dumps(
        {
            "summary": summary,
            "findings": ["finding-1"],
            "assumptions": ["assumption-1"],
            "verification": [
                {"item": "mock check", "status": "not_tested", "detail": "not executed in tests"}
            ],
            "files": files or [],
            "verdict": "approve",
        }
    )


def wait_for_json(
    client: TestClient,
    path: str,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 45.0,
    interval: float = 0.05,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(path)
        assert response.status_code == 200, response.text
        last = response.json()
        if predicate(last):
            return last
        time.sleep(interval)
    raise AssertionError(f"Condition not met for {path} within {timeout}s; last payload: {last}")


def blocked_sandbox(**_kwargs: Any) -> dict[str, Any]:
    return {
        "tool": "bwrap",
        "available": False,
        "reason": (
            "bubblewrap (bwrap) was not found on PATH. NEXUS IDE requires bubblewrap for "
            "sandboxed terminal commands and will not execute commands directly on the host."
        ),
        "architecture": "test",
        "network": "denied",
        "filesystem": "project-scoped when available",
        "fallback_to_host": False,
    }
