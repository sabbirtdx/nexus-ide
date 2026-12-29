from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app.agents.runner import run_agent_task
from .conftest import (
    agent_output_content,
    configure_mock_provider,
    create_project,
    openai_chat_response,
    set_mock,
)


def test_agent_can_call_bounded_read_tool_then_return_final_output(client: TestClient) -> None:
    project = create_project(client, "Agent Tool Loop")
    configure_mock_provider(client)
    saved = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={"path": "src/tool-proof.txt", "content": "Verified tool loop content.\n"},
    )
    assert saved.status_code == 200, saved.text

    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.url.path.endswith("/chat/completions")
        payload = json.loads(request.content)
        calls += 1
        if calls == 1:
            content = json.dumps({
                "tool_call": {
                    "name": "workspace.read",
                    "arguments": {"path": "src/tool-proof.txt"},
                }
            })
        else:
            messages = json.dumps(payload.get("messages", []))
            assert "Verified tool loop content." in messages
            content = agent_output_content(summary="Read the project file through the approved read tool.")
        return httpx.Response(200, json=openai_chat_response(content))

    set_mock(handler)
    result = asyncio.run(
        run_agent_task(
            "frontend",
            "Inspect the proof file and summarize it.",
            "Read proof file",
            "Use the available read tool to inspect src/tool-proof.txt.",
            project_id=project["id"],
            project_name=project["name"],
        )
    )

    assert calls == 2
    assert result["output"]["summary"] == "Read the project file through the approved read tool."
    assert result["output"]["tool_calls"] == [{"name": "workspace.read", "status": "completed"}]
    assert result["usage"]["total_tokens"] >= 30


def test_agent_tool_loop_rejects_unavailable_write_or_execution_tools(client: TestClient) -> None:
    project = create_project(client, "Agent Tool Deny")
    configure_mock_provider(client)
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.url.path.endswith("/chat/completions")
        calls += 1
        if calls == 1:
            content = json.dumps({
                "tool_call": {
                    "name": "terminal.execute",
                    "arguments": {"command": "echo unsafe"},
                }
            })
        else:
            content = agent_output_content(summary="The unavailable tool was rejected.")
        return httpx.Response(200, json=openai_chat_response(content))

    set_mock(handler)
    result = asyncio.run(
        run_agent_task(
            "frontend",
            "Check that execution tools are unavailable.",
            "Reject terminal tool",
            "Do not run commands.",
            project_id=project["id"],
            project_name=project["name"],
        )
    )

    assert calls == 2
    assert result["output"]["tool_calls"] == [{"name": "terminal.execute", "status": "rejected"}]
    assert result["output"]["summary"] == "The unavailable tool was rejected."
