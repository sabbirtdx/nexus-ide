from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override
from app.proposals import service as proposal_service
from app.workspace.service import read_workspace_text_file, write_workspace_text_file

from .conftest import (
    configure_mock_provider,
    create_project,
    openai_chat_response,
    sse_response,
)


def test_chat_crud_search_and_title_update(client: TestClient) -> None:
    project = create_project(client, "Chat Project")
    created = client.post(
        "/api/v1/chats", json={"project_id": project["id"], "title": "  Planning chat  "}
    )
    assert created.status_code == 201, created.text
    chat = created.json()
    assert chat["title"] == "Planning chat"

    listed = client.get("/api/v1/chats")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["message_count"] == 0

    updated = client.patch(
        f"/api/v1/chats/{chat['id']}", json={"title": "Renamed chat"}
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Renamed chat"

    blank = client.patch(f"/api/v1/chats/{chat['id']}", json={"title": "   "})
    assert blank.status_code == 400

    filtered = client.get("/api/v1/chats", params={"q": "Renamed"})
    assert len(filtered.json()) == 1
    miss = client.get("/api/v1/chats", params={"q": "no-such-term"})
    assert miss.json() == []

    missing = client.get("/api/v1/chats/00000000-0000-4000-8000-000000000000")
    assert missing.status_code == 404

    deleted = client.delete(f"/api/v1/chats/{chat['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    unknown_project = client.post(
        "/api/v1/chats", json={"project_id": "00000000-0000-4000-8000-000000000000"}
    )
    assert unknown_project.status_code == 404


def test_chat_without_provider_fails_honestly(client: TestClient) -> None:
    chat = client.post("/api/v1/chats", json={})
    chat_id = chat.json()["id"]

    response = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "hi"})
    assert response.status_code == 503
    assert "provider" in response.json()["detail"].lower()

    fetched = client.get(f"/api/v1/chats/{chat_id}")
    messages = fetched.json()["messages"]
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["status"] == "error"
    assert messages[1]["error"]

    empty = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "   "})
    assert empty.status_code == 400


def test_chat_message_and_streaming_through_mocked_provider(
    client: TestClient,
) -> None:
    configure_mock_provider(client)

    async def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        if b'"stream":true' in body or b'"stream": true' in body:
            return sse_response(
                [
                    {"choices": [{"delta": {"content": "Hello "}}]},
                    {"choices": [{"delta": {"content": "from mock"}}]},
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
                    },
                ]
            )
        return httpx.Response(200, json=openai_chat_response("Hello from mock"))

    set_transport_override(httpx.MockTransport(handler))

    chat = client.post("/api/v1/chats", json={})
    chat_id = chat.json()["id"]

    sent = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "ping"})
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["provider_id"] == "openai_compatible"
    assert body["model"] == "mock-model"
    assert body["assistant_message"]["content"] == "Hello from mock"
    assert body["usage"]["total_tokens"] == 15

    streamed = client.post(
        f"/api/v1/chats/{chat_id}/messages/stream", json={"content": "stream please"}
    )
    assert streamed.status_code == 200
    assert "text/event-stream" in streamed.headers["content-type"]
    text = streamed.text
    assert '"type":"start"' in text
    assert '"type":"meta"' in text
    assert '"type":"delta"' in text
    assert "Hello " in text
    assert '"type":"done"' in text

    fetched = client.get(f"/api/v1/chats/{chat_id}")
    messages = fetched.json()["messages"]
    assistant_messages = [m for m in messages if m["role"] == "assistant"]
    assert len(assistant_messages) == 2
    assert assistant_messages[1]["content"] == "Hello from mock"
    assert assistant_messages[1]["status"] == "complete"
    assert assistant_messages[1]["model"] == "mock-model"

    listed = client.get("/api/v1/chats")
    item = listed.json()[0]
    assert item["message_count"] == 4
    assert "stream please" in item["last_message"].lower() or item["last_message"]

    cancelled = client.post(f"/api/v1/chats/{chat_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["cancelled"] == 0

    stream_missing = client.post(
        "/api/v1/chats/00000000-0000-4000-8000-000000000000/messages/stream",
        json={"content": "hi"},
    )
    assert stream_missing.status_code == 404

    stream_empty = client.post(
        f"/api/v1/chats/{chat_id}/messages/stream", json={"content": " "}
    )
    assert stream_empty.status_code == 400


def test_approval_kinds_and_decision_lifecycle(client: TestClient) -> None:
    kinds = client.get("/api/v1/approvals/kinds")
    assert kinds.status_code == 200
    required = {
        "run_execute",
        "proposal_apply",
        "file_delete",
        "file_rename",
        "terminal_command",
        "backup_restore",
        "backup_delete",
        "workflow_gate",
        "paid_usage",
        "mcp_connect",
        "mcp_tool_call",
        "credential_delete",
    }
    assert required <= set(kinds.json())

    unknown_kind = client.post(
        "/api/v1/approvals",
        json={"kind": "launch_missiles", "subject_id": "x", "payload": {}},
    )
    assert unknown_kind.status_code == 400

    blank_subject = client.post(
        "/api/v1/approvals", json={"kind": "proposal_apply", "subject_id": "  "}
    )
    assert blank_subject.status_code == 400

    created = client.post(
        "/api/v1/approvals",
        json={
            "kind": "file_delete",
            "subject_id": "proj-1",
            "payload": {"path": "a.txt", "expected_sha256": "0" * 64},
            "reason": "clean up",
        },
    )
    assert created.status_code == 201
    approval = created.json()
    assert approval["status"] == "pending"
    assert approval["payload"]["path"] == "a.txt"

    pending = client.get("/api/v1/approvals", params={"status": "pending"})
    assert any(item["id"] == approval["id"] for item in pending.json())

    decided = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"approved": True, "note": "looks fine"},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["decision_note"] == "looks fine"

    again = client.post(
        f"/api/v1/approvals/{approval['id']}/decision", json={"approved": False}
    )
    assert again.status_code == 409

    missing = client.post(
        "/api/v1/approvals/00000000-0000-4000-8000-000000000000/decision",
        json={"approved": True},
    )
    assert missing.status_code == 409

    denied = client.post(
        "/api/v1/approvals",
        json={"kind": "paid_usage", "subject_id": "model", "payload": {}},
    )
    denied_id = denied.json()["id"]
    client.post(
        f"/api/v1/approvals/{denied_id}/decision", json={"approved": False, "note": "no"}
    )
    approved_filter = client.get("/api/v1/approvals", params={"status": "denied"})
    assert any(item["id"] == denied_id for item in approved_filter.json())

    fetched = client.get(f"/api/v1/approvals/{approval['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "approved"

    unknown_approval = client.get("/api/v1/approvals/00000000-0000-4000-8000-000000000000")
    assert unknown_approval.status_code == 404



def test_partial_proposal_retry_skips_files_already_applied(client: TestClient, monkeypatch) -> None:
    project = create_project(client, "Partial proposal retry")
    project_id = project["id"]
    write_workspace_text_file(project_id, "one.txt", "old one", None, create_parents=True)
    write_workspace_text_file(project_id, "two.txt", "old two", None, create_parents=True)
    proposal = proposal_service.create_proposal(
        project_id,
        "Two file change",
        [
            {"path": "one.txt", "content": "new one"},
            {"path": "two.txt", "content": "new two"},
        ],
    )

    original_write = proposal_service.write_workspace_text_file
    fail_second = True
    calls: list[str] = []

    def flaky_write(project_id_arg, path, content, expected_sha256, *, create_parents=False):
        nonlocal fail_second
        calls.append(path)
        if path == "two.txt" and fail_second:
            raise OSError("simulated disk interruption")
        return original_write(
            project_id_arg, path, content, expected_sha256, create_parents=create_parents
        )

    monkeypatch.setattr(proposal_service, "write_workspace_text_file", flaky_write)

    first_approval = client.post(
        "/api/v1/approvals",
        json={"kind": "proposal_apply", "subject_id": proposal["id"], "payload": {}},
    ).json()
    decided = client.post(
        f"/api/v1/approvals/{first_approval['id']}/decision",
        json={"approved": True, "note": "reviewed"},
    )
    assert decided.status_code == 200

    first_result = proposal_service.apply_proposal(proposal["id"], first_approval["id"])
    assert first_result["status"] == "partially_applied"
    assert {item["path"]: item["status"] for item in first_result["changes"]} == {
        "one.txt": "applied",
        "two.txt": "failed",
    }

    fail_second = False
    second_approval = client.post(
        "/api/v1/approvals",
        json={"kind": "proposal_apply", "subject_id": proposal["id"], "payload": {}},
    ).json()
    decided = client.post(
        f"/api/v1/approvals/{second_approval['id']}/decision",
        json={"approved": True, "note": "retry reviewed"},
    )
    assert decided.status_code == 200

    second_result = proposal_service.apply_proposal(proposal["id"], second_approval["id"])
    assert second_result["status"] == "applied"
    assert calls.count("one.txt") == 1
    assert calls.count("two.txt") == 2


def test_proposal_rejects_duplicate_normalized_paths(client: TestClient) -> None:
    project = create_project(client, "Duplicate proposal paths")

    with pytest.raises(proposal_service.ProposalError, match="Duplicate path"):
        proposal_service.create_proposal(
            project["id"],
            "Ambiguous duplicate changes",
            [
                {"path": "src/App.tsx", "content": "first version"},
                {"path": "src/./App.tsx", "content": "second version"},
            ],
        )

    assert client.get("/api/v1/proposals", params={"project_id": project["id"]}).json() == []


def test_proposal_preview_reports_competing_proposals_for_same_file(client: TestClient) -> None:
    project = create_project(client, "Cross proposal conflict")
    first = proposal_service.create_proposal(
        project["id"],
        "Frontend update",
        [{"path": "src/App.tsx", "content": "export default function App() { return null; }"}],
    )
    second = proposal_service.create_proposal(
        project["id"],
        "Integration update",
        [{"path": "src/App.tsx", "content": "export default function App() { return <main />; }"}],
    )

    preview = proposal_service.preview_proposal(first["id"])
    assert preview["files"][0]["proposal_conflicts"] == [
        {
            "proposal_id": second["id"],
            "title": "Integration update",
            "status": "pending",
        }
    ]
    assert preview["has_conflicts"] is True


def test_proposal_apply_blocks_unresolved_cross_proposal_conflict_before_consuming_approval(
    client: TestClient,
) -> None:
    project = create_project(client, "Cross proposal apply guard")
    first = proposal_service.create_proposal(
        project["id"], "Frontend update", [{"path": "src/App.tsx", "content": "first"}]
    )
    second = proposal_service.create_proposal(
        project["id"], "Backend integration", [{"path": "src/App.tsx", "content": "second"}]
    )
    approval = client.post(
        "/api/v1/approvals",
        json={"kind": "proposal_apply", "subject_id": first["id"], "payload": {}},
    ).json()
    decision = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"approved": True, "note": "reviewed"},
    )
    assert decision.status_code == 200

    with pytest.raises(proposal_service.ProposalError, match="unresolved proposal"):
        proposal_service.apply_proposal(first["id"], approval["id"])

    approval_after = client.get(f"/api/v1/approvals/{approval['id']}")
    assert approval_after.status_code == 200
    assert approval_after.json()["status"] == "approved"

    proposal_service.reject_proposal(second["id"])
    applied = proposal_service.apply_proposal(first["id"], approval["id"])
    assert applied["status"] == "applied"


def test_stale_proposal_does_not_consume_approval(client: TestClient) -> None:
    project = create_project(client, "Stale proposal approval")
    project_id = project["id"]
    write_workspace_text_file(project_id, "src/App.tsx", "original", None, create_parents=True)
    proposal = proposal_service.create_proposal(
        project_id, "Update app", [{"path": "src/App.tsx", "content": "proposed"}]
    )
    current = read_workspace_text_file(project_id, "src/App.tsx")
    write_workspace_text_file(
        project_id, "src/App.tsx", "changed after proposal", current["sha256"], create_parents=False
    )

    approval = client.post(
        "/api/v1/approvals",
        json={"kind": "proposal_apply", "subject_id": proposal["id"], "payload": {}},
    ).json()
    decision = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"approved": True, "note": "reviewed before file changed"},
    )
    assert decision.status_code == 200

    result = proposal_service.apply_proposal(proposal["id"], approval["id"])
    assert result["status"] == "conflict"
    assert result["apply_error"]
    approval_after = client.get(f"/api/v1/approvals/{approval['id']}")
    assert approval_after.status_code == 200
    assert approval_after.json()["status"] == "approved"
