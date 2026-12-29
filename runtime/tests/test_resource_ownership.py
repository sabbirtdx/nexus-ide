"""Cross-user ownership isolation for private runtime resources.

These tests exercise the HTTP API as two non-admin remote users and one admin,
then check that every private record is visible only to its owner or an admin.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.utils import new_id, utc_now
from app.database.connection import get_connection

ADMIN_TOKEN = "admin-secret-token-123"
READ_TOKEN = "read-only-token-456"
REMOTE_PEER = "10.0.0.7"
PASSWORD = "correct-horse-battery"


def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("NEXUS_READ_TOKEN", READ_TOKEN)


def _create_user(local: TestClient, username: str, role: str) -> dict[str, Any]:
    response = local.post(
        "/api/v1/auth/users",
        json={"username": username, "password": PASSWORD, "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login(remote: TestClient, username: str) -> dict[str, Any]:
    response = remote.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from app.main import app

    _env(monkeypatch, tmp_path)
    with TestClient(
        app, headers={"host": "127.0.0.1"}, client=(REMOTE_PEER, 40100)
    ) as remote:
        local = TestClient(app, headers={"host": "127.0.0.1"}, client=("127.0.0.1", 40100))
        try:
            admin = _create_user(local, "admin1", "admin")
            alice = _create_user(local, "alice", "editor")
            bob = _create_user(local, "bob", "editor")
            yield {
                "local": local,
                "remote": remote,
                "admin": _auth(_login(remote, "admin1")["token"]),
                "a": _auth(_login(remote, "alice")["token"]),
                "b": _auth(_login(remote, "bob")["token"]),
                "admin_user": admin,
                "alice": alice,
                "bob": bob,
            }
        finally:
            local.close()


def _project(remote: TestClient, headers: dict[str, str], name: str) -> dict[str, Any]:
    response = remote.post("/api/v1/projects", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _seed_workflow_run(workflow_id: str, project_id: str | None) -> str:
    run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO workflow_runs (
                id, workflow_id, project_id, status, context_json, steps_state_json,
                report_json, error, created_at
            ) VALUES (?, ?, ?, 'completed', '{}', '[]', '{}', '', ?)
            """,
            (run_id, workflow_id, project_id, now),
        )
    return run_id


def _seed_orchestrator_records(project_id: str) -> dict[str, str]:
    run_id = new_id()
    task_id = new_id()
    agent_run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO task_runs (
                id, project_id, chat_id, goal, title, status, summary, report_json,
                error, created_at, updated_at
            ) VALUES (?, ?, NULL, 'Seed run goal', 'Seed run', 'completed', '', '{}', '', ?, ?)
            """,
            (run_id, project_id, now, now),
        )
        connection.execute(
            """
            INSERT INTO tasks (
                id, run_id, seq, title, description, role, status, dependencies_json,
                contract_json, result_json, error, created_at, updated_at
            ) VALUES (?, ?, 1, 'Seed task', 'Seed task description', 'architect', 'completed', '[]', '{}', '{}', '', ?, ?)
            """,
            (task_id, run_id, now, now),
        )
        connection.execute(
            "INSERT INTO task_events (run_id, task_id, type, message, data_json, created_at) VALUES (?, ?, 'run_created', 'Seeded event', '{}', ?)",
            (run_id, task_id, now),
        )
        connection.execute(
            """
            INSERT INTO agent_runs (
                id, run_id, task_id, project_id, role, status, contract_json,
                output_json, error, created_at
            ) VALUES (?, ?, ?, ?, 'architect', 'completed', '{}', '{}', '', ?)
            """,
            (agent_run_id, run_id, task_id, project_id, now),
        )
    return {"run_id": run_id, "task_id": task_id, "agent_run_id": agent_run_id}


def _seed_terminal_run(project_id: str) -> str:
    run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO terminal_runs (
                id, project_id, command, status, sandbox, created_at
            ) VALUES (?, ?, 'echo secret', 'completed', 'bwrap', ?)
            """,
            (run_id, project_id, now),
        )
    return run_id


def test_projects_workspace_and_memory_are_owner_scoped(world: dict[str, Any]) -> None:
    remote, local = world["remote"], world["local"]
    a, b, admin = world["a"], world["b"], world["admin"]
    alice = world["alice"]

    project = _project(remote, a, "Alice Project")
    project_id = project["id"]
    assert project["owner_id"] == alice["id"]
    assert all(item["id"] != project_id for item in remote.get("/api/v1/projects", headers=b).json())
    assert any(item["id"] == project_id for item in remote.get("/api/v1/projects", headers=a).json())
    assert any(item["id"] == project_id for item in remote.get("/api/v1/projects", headers=admin).json())

    assert remote.get(f"/api/v1/projects/{project_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/projects/{project_id}", headers=a).status_code == 200
    assert remote.get(f"/api/v1/projects/{project_id}", headers=admin).status_code == 200

    created_file = remote.put(
        f"/api/v1/projects/{project_id}/files/content",
        headers=a,
        json={"path": "secret.txt", "content": "workspace secret", "expected_sha256": None},
    )
    assert created_file.status_code == 200, created_file.text

    assert remote.get(f"/api/v1/projects/{project_id}/files", headers=b).status_code == 404
    assert remote.get(
        f"/api/v1/projects/{project_id}/files/content",
        headers=b,
        params={"path": "secret.txt"},
    ).status_code == 404
    assert remote.get(
        f"/api/v1/projects/{project_id}/files/search", headers=b, params={"q": "secret"}
    ).status_code == 404
    assert remote.put(
        f"/api/v1/projects/{project_id}/files/content",
        headers=b,
        json={"path": "secret.txt", "content": "tampered", "expected_sha256": None},
    ).status_code == 404
    assert remote.get(
        f"/api/v1/projects/{project_id}/files/content", headers=a, params={"path": "secret.txt"}
    ).json()["content"] == "workspace secret"

    entry = remote.post(
        "/api/v1/memory",
        headers=a,
        json={
            "project_id": project_id,
            "title": "Alice memory",
            "content": "top-secret-memory",
            "kind": "note",
        },
    )
    assert entry.status_code == 201, entry.text
    entry_id = entry.json()["id"]

    assert remote.get("/api/v1/memory", headers=b, params={"project_id": project_id}).status_code == 404
    assert remote.post(
        "/api/v1/memory",
        headers=b,
        json={"project_id": project_id, "title": "Intrusion", "content": "nope"},
    ).status_code == 404
    assert remote.get(
        "/api/v1/memory/search",
        headers=b,
        params={"project_id": project_id, "q": "secret", "scope": "all"},
    ).status_code == 404
    assert remote.get(
        "/api/v1/memory/export", headers=b, params={"project_id": project_id}
    ).status_code == 404
    assert remote.get(
        "/api/v1/memory/status", headers=b, params={"project_id": project_id}
    ).status_code == 404
    assert remote.post(
        "/api/v1/memory/index", headers=b, json={"project_id": project_id}
    ).status_code == 404
    assert remote.delete(
        "/api/v1/memory/index", headers=b, params={"project_id": project_id}
    ).status_code == 404
    assert remote.delete(f"/api/v1/memory/project/{project_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/memory/{entry_id}", headers=b).status_code == 404
    assert remote.patch(
        f"/api/v1/memory/{entry_id}", headers=b, json={"title": "Hijacked", "content": "hijacked"}
    ).status_code == 404
    assert remote.delete(f"/api/v1/memory/{entry_id}", headers=b).json() == {"deleted": False}

    still_there = remote.get(f"/api/v1/memory/{entry_id}", headers=a)
    assert still_there.status_code == 200
    assert still_there.json()["title"] == "Alice memory"
    assert remote.get(
        "/api/v1/memory", headers=a, params={"project_id": project_id}
    ).status_code == 200
    assert remote.get(
        "/api/v1/memory/search",
        headers=a,
        params={"project_id": project_id, "q": "top-secret", "scope": "all"},
    ).json()["memory"][0]["id"] == entry_id
    admin_entry = remote.get(f"/api/v1/memory/{entry_id}", headers=admin)
    assert admin_entry.status_code == 200
    assert admin_entry.json()["content"] == "top-secret-memory"
    assert local.get("/api/v1/memory", params={"project_id": project_id}).status_code == 200


def test_chats_messages_and_stream_are_owner_scoped(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, b, admin = world["a"], world["b"], world["admin"]
    alice = world["alice"]

    project = _project(remote, a, "Chat Project")
    created = remote.post(
        "/api/v1/chats",
        headers=a,
        json={"project_id": project["id"], "title": "Alice chat"},
    )
    assert created.status_code == 201, created.text
    chat_id = created.json()["id"]
    assert created.json()["owner_id"] == alice["id"]

    unlinked = remote.post("/api/v1/chats", headers=a, json={"title": "Alice unlinked"})
    assert unlinked.status_code == 201, unlinked.text
    unlinked_id = unlinked.json()["id"]
    assert unlinked.json()["owner_id"] == alice["id"]

    from app.chats.service import add_message

    add_message(chat_id, "user", "top-secret-message")
    add_message(unlinked_id, "user", "unlinked-secret")

    assert remote.get("/api/v1/chats", headers=b).json() == []
    assert remote.get("/api/v1/chats", headers=b, params={"q": "secret"}).json() == []
    assert remote.get(
        "/api/v1/chats", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/chats/{chat_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/chats/{unlinked_id}", headers=b).status_code == 404
    assert remote.patch(
        f"/api/v1/chats/{chat_id}", headers=b, json={"title": "Hijacked"}
    ).status_code == 404
    deleted = remote.delete(f"/api/v1/chats/{chat_id}", headers=b)
    assert deleted.status_code == 200 and deleted.json() == {"deleted": False}
    assert remote.post(
        f"/api/v1/chats/{chat_id}/messages", headers=b, json={"content": "hi"}
    ).status_code == 404
    assert remote.post(
        f"/api/v1/chats/{chat_id}/messages/stream", headers=b, json={"content": "hi"}
    ).status_code == 404
    assert remote.post(f"/api/v1/chats/{chat_id}/cancel", headers=b).status_code == 404
    assert remote.post(
        "/api/v1/chats", headers=b, json={"project_id": project["id"], "title": "Intrusion"}
    ).status_code == 404

    own_detail = remote.get(f"/api/v1/chats/{chat_id}", headers=a)
    assert own_detail.status_code == 200
    assert own_detail.json()["title"] == "Alice chat"
    assert own_detail.json()["messages"][0]["content"] == "top-secret-message"

    alice_chats = remote.get("/api/v1/chats", headers=a).json()
    assert {item["id"] for item in alice_chats} == {chat_id, unlinked_id}
    assert remote.get(
        "/api/v1/chats", headers=a, params={"q": "top-secret"}
    ).json()[0]["id"] == chat_id

    admin_detail = remote.get(f"/api/v1/chats/{chat_id}", headers=admin)
    assert admin_detail.status_code == 200
    assert {item["id"] for item in remote.get("/api/v1/chats", headers=admin).json()} >= {
        chat_id,
        unlinked_id,
    }

    b_chat = remote.post("/api/v1/chats", headers=b, json={"title": "Bob private"})
    assert b_chat.status_code == 201 and b_chat.json()["owner_id"] == world["bob"]["id"]
    assert remote.get(f"/api/v1/chats/{b_chat.json()['id']}", headers=a).status_code == 404
    assert {item["id"] for item in remote.get("/api/v1/chats", headers=b).json()} == {
        b_chat.json()["id"]
    }


def test_workflow_definitions_and_runs_are_owner_scoped(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, b, admin = world["a"], world["b"], world["admin"]
    alice = world["alice"]

    project = _project(remote, a, "Workflow Project")
    created = remote.post(
        "/api/v1/workflows",
        headers=a,
        json={
            "name": "Alice gate",
            "project_id": project["id"],
            "steps": [{"key": "gate", "type": "approval_gate", "message": "Continue"}],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    assert created.json()["owner_id"] == alice["id"]

    unlinked = remote.post(
        "/api/v1/workflows",
        headers=a,
        json={
            "name": "Alice unlinked",
            "steps": [
                {
                    "key": "check",
                    "type": "condition",
                    "rule": {"path": "context.flag", "operator": "exists"},
                }
            ],
        },
    )
    assert unlinked.status_code == 201, unlinked.text
    assert unlinked.json()["owner_id"] == alice["id"]

    linked_other = remote.post(
        "/api/v1/workflows",
        headers=b,
        json={
            "name": "Bob into Alice",
            "project_id": project["id"],
            "steps": [{"key": "gate", "type": "approval_gate"}],
        },
    )
    assert linked_other.status_code in {400, 404}
    assert linked_other.json()["detail"]

    assert remote.get("/api/v1/workflows", headers=b).json() == []
    assert remote.get(
        "/api/v1/workflows", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/workflows/{workflow_id}", headers=b).status_code == 404
    assert remote.patch(
        f"/api/v1/workflows/{workflow_id}", headers=b, json={"name": "Hijacked"}
    ).status_code == 404
    assert remote.delete(f"/api/v1/workflows/{workflow_id}", headers=b).status_code == 404
    assert remote.post(
        f"/api/v1/workflows/{workflow_id}/run", headers=b, json={}
    ).status_code == 404

    run_id = _seed_workflow_run(workflow_id, project["id"])
    assert remote.get("/api/v1/workflow-runs", headers=b).json() == []
    assert remote.get(
        "/api/v1/workflow-runs", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/workflows/{workflow_id}/runs", headers=b).json() == []
    assert remote.get(f"/api/v1/workflow-runs/{run_id}", headers=b).status_code == 404
    assert remote.post(f"/api/v1/workflow-runs/{run_id}/cancel", headers=b).status_code == 404
    assert remote.post(
        f"/api/v1/workflow-runs/{run_id}/resume", headers=b, json={}
    ).status_code == 404

    own_run = remote.get(f"/api/v1/workflow-runs/{run_id}", headers=a)
    assert own_run.status_code == 200 and own_run.json()["id"] == run_id
    assert [item["id"] for item in remote.get("/api/v1/workflow-runs", headers=a).json()] == [run_id]
    assert [
        item["id"]
        for item in remote.get(
            f"/api/v1/workflows/{workflow_id}/runs", headers=a
        ).json()
    ] == [run_id]
    assert {item["id"] for item in remote.get("/api/v1/workflows", headers=a).json()} == {
        workflow_id,
        unlinked.json()["id"],
    }
    assert {
        item["id"] for item in remote.get("/api/v1/workflows", headers=admin).json()
    } >= {workflow_id, unlinked.json()["id"]}
    assert remote.get(f"/api/v1/workflow-runs/{run_id}", headers=admin).status_code == 200


def test_approvals_and_proposals_are_owner_scoped(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, b, admin = world["a"], world["b"], world["admin"]
    alice, bob = world["alice"], world["bob"]

    project = _project(remote, a, "Approval Project")
    from app.proposals.service import create_proposal

    proposal = create_proposal(
        project["id"],
        "Alice proposal",
        [{"path": "new-file.txt", "content": "hello"}],
    )
    proposal_id = proposal["id"]

    workflow = remote.post(
        "/api/v1/workflows",
        headers=a,
        json={
            "name": "Alice approval workflow",
            "project_id": project["id"],
            "steps": [{"key": "gate", "type": "approval_gate"}],
        },
    )
    assert workflow.status_code == 201, workflow.text
    workflow_run_id = _seed_workflow_run(workflow.json()["id"], project["id"])
    seeded_run = _seed_orchestrator_records(project["id"])

    assert remote.get("/api/v1/proposals", headers=b).json() == []
    assert remote.get(
        "/api/v1/proposals", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/proposals/{proposal_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/proposals/{proposal_id}/preview", headers=b).status_code == 404
    assert remote.post(f"/api/v1/proposals/{proposal_id}/reject", headers=b).status_code == 404
    assert remote.post(
        f"/api/v1/proposals/{proposal_id}/apply", headers=b, json={"approval_id": "missing"}
    ).status_code == 404

    forbidden_cases = [
        ("proposal_apply", proposal_id),
        ("file_delete", project["id"]),
        ("workflow_gate", workflow_run_id),
        ("run_execute", seeded_run["run_id"]),
    ]
    for kind, subject_id in forbidden_cases:
        blocked = remote.post(
            "/api/v1/approvals",
            headers=b,
            json={"kind": kind, "subject_id": subject_id, "payload": {}},
        )
        assert blocked.status_code == 400, (kind, blocked.text)
        assert "not available" in blocked.json()["detail"].lower()

    created_ids: list[str] = []
    for kind, subject_id in forbidden_cases:
        response = remote.post(
            "/api/v1/approvals",
            headers=a,
            json={"kind": kind, "subject_id": subject_id, "payload": {}},
        )
        assert response.status_code == 201, (kind, response.text)
        assert response.json()["owner_id"] == alice["id"]
        created_ids.append(response.json()["id"])

    alice_approvals = {item["id"] for item in remote.get("/api/v1/approvals", headers=a).json()}
    assert set(created_ids) <= alice_approvals
    assert not (set(created_ids) & {item["id"] for item in remote.get("/api/v1/approvals", headers=b).json()})
    for approval_id in created_ids:
        assert remote.get(f"/api/v1/approvals/{approval_id}", headers=b).status_code == 404
        denied = remote.post(
            f"/api/v1/approvals/{approval_id}/decision",
            headers=b,
            json={"approved": True, "note": "stolen"},
        )
        assert denied.status_code == 409
        assert "not found" in denied.json()["detail"].lower()

    # Paid-usage approvals are owner-scoped by fallback when they have no linked record.
    alice_paid = remote.post(
        "/api/v1/approvals",
        headers=a,
        json={"kind": "paid_usage", "subject_id": "model-a", "payload": {"model": "model-a"}},
    )
    assert alice_paid.status_code == 201 and alice_paid.json()["owner_id"] == alice["id"]
    bob_paid = remote.post(
        "/api/v1/approvals",
        headers=b,
        json={"kind": "paid_usage", "subject_id": "model-b", "payload": {"model": "model-b"}},
    )
    assert bob_paid.status_code == 201 and bob_paid.json()["owner_id"] == bob["id"]
    bob_id = bob_paid.json()["id"]
    assert remote.get(f"/api/v1/approvals/{bob_id}", headers=a).status_code == 404
    assert bob_id not in alice_approvals
    assert remote.get(f"/api/v1/approvals/{bob_id}", headers=b).status_code == 200

    own_proposal = remote.get(f"/api/v1/proposals/{proposal_id}", headers=a)
    assert own_proposal.status_code == 200
    assert remote.get(f"/api/v1/proposals/{proposal_id}", headers=admin).status_code == 200
    assert proposal_id in {item["id"] for item in remote.get("/api/v1/proposals", headers=admin).json()}
    admin_approvals = {item["id"] for item in remote.get("/api/v1/approvals", headers=admin).json()}
    assert set(created_ids) <= admin_approvals
    assert remote.get(f"/api/v1/proposals/{proposal_id}", headers=a).json()["project_id"] == project["id"]


def test_secret_metadata_and_admin_only_surfaces(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, admin = world["a"], world["admin"]

    provider_update = remote.put(
        "/api/v1/providers/openai_compatible",
        headers=admin,
        json={
            "enabled": True,
            "base_url": "http://127.0.0.1:9999/v1",
            "default_model": "mock-model",
            "api_key": "sk-provider-secret-123",
        },
    )
    assert provider_update.status_code == 200, provider_update.text
    admin_provider = remote.get("/api/v1/providers/openai_compatible", headers=admin)
    assert admin_provider.status_code == 200
    assert admin_provider.json()["key_hint"]
    assert "sk-provider-secret-123" not in admin_provider.text

    a_provider = remote.get("/api/v1/providers/openai_compatible", headers=a)
    assert a_provider.status_code == 200
    assert a_provider.json()["key_hint"] == ""
    assert a_provider.json()["has_api_key"] is True
    a_providers = remote.get("/api/v1/providers", headers=a)
    assert a_providers.status_code == 200
    assert all(item["key_hint"] == "" for item in a_providers.json())
    assert remote.put(
        "/api/v1/providers/openai_compatible", headers=a, json={"enabled": False}
    ).status_code == 403

    from app.core.settings import set_setting
    from app.core.vault import store_credential

    github_secret = "ghp_secret_token_for_ownership_test"
    stored = store_credential("github", "integration", github_secret)
    assert stored["key_hint"] and github_secret not in stored["key_hint"]
    set_setting(
        "connections.github",
        {"last_test": {"ok": True, "login": "alicegh", "tested_at": "2026-01-01T00:00:00Z"}},
    )

    admin_overview = remote.get("/api/v1/connections", headers=admin)
    assert admin_overview.status_code == 200
    admin_github = admin_overview.json()["github"]
    assert admin_github["connected"] is True
    assert admin_github["key_hint"] == stored["key_hint"]
    assert admin_github["last_test"]["login"] == "alicegh"
    assert admin_github["write_actions"] == [
        "create_branch",
        "commit_file",
        "create_pull_request",
    ]
    assert admin_github["requirements"]["kind"] == "credential_delete"
    assert admin_github["managed_by_admin"] is False

    redacted = remote.get("/api/v1/connections", headers=a)
    assert redacted.status_code == 200
    redacted_github = redacted.json()["github"]
    assert redacted_github["connected"] is False
    assert redacted_github["key_hint"] == ""
    assert redacted_github["last_test"] is None
    assert redacted_github["write_actions"] == []
    assert redacted_github["requirements"] is None
    assert redacted_github["managed_by_admin"] is True
    assert all(
        item["connected"] is False
        for item in redacted.json()["connections"]
        if item["id"] == "github"
    )
    assert github_secret not in redacted.text
    assert "alicegh" not in redacted.text

    admin_only_gets = (
        "/api/v1/connections/github/requirements",
        "/api/v1/connections/github/repos",
        "/api/v1/mcp",
        "/api/v1/mcp/servers",
        "/api/v1/backups",
        "/api/v1/backups/status",
        "/api/v1/security/overview",
        "/api/v1/security/audit",
        "/api/v1/security/diagnostics",
    )
    for path in admin_only_gets:
        blocked = remote.get(path, headers=a)
        assert blocked.status_code == 403, (path, blocked.status_code, blocked.text)
        assert "admin role required" in blocked.json()["detail"].lower()
        assert remote.get(path, headers=admin).status_code != 403

    admin_only_writes = (
        ("post", "/api/v1/connections/github/connect", {"token": "x"}),
        ("post", "/api/v1/mcp/servers", {"name": "x", "transport": "stdio", "command": ["x"]}),
        ("post", "/api/v1/backups", {}),
        ("post", "/api/v1/security/stop-all", None),
    )
    for method, path, payload in admin_only_writes:
        response = getattr(remote, method)(path, headers=a, json=payload)
        assert response.status_code == 403, (path, response.status_code, response.text)


def test_terminal_and_orchestrator_records_are_owner_scoped(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, b, admin = world["a"], world["b"], world["admin"]

    project = _project(remote, a, "Execution Project")
    terminal_run_id = _seed_terminal_run(project["id"])
    seeded = _seed_orchestrator_records(project["id"])
    run_id = seeded["run_id"]
    task_id = seeded["task_id"]
    agent_run_id = seeded["agent_run_id"]

    assert remote.get("/api/v1/terminal/runs", headers=b).json() == []
    assert remote.get(
        "/api/v1/terminal/runs", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/terminal/runs/{terminal_run_id}", headers=b).status_code == 404
    assert remote.post(
        "/api/v1/terminal/execute",
        headers=b,
        json={"project_id": project["id"], "command": "echo hi"},
    ).status_code == 404
    assert remote.get(f"/api/v1/terminal/runs/{terminal_run_id}", headers=a).status_code == 200
    assert remote.get(
        "/api/v1/terminal/runs", headers=a, params={"project_id": project["id"]}
    ).json()[0]["id"] == terminal_run_id
    assert remote.get("/api/v1/terminal/runs", headers=admin).json()[0]["id"] == terminal_run_id

    assert remote.get("/api/v1/runs", headers=b).json() == []
    assert remote.get(
        "/api/v1/runs", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/runs/{run_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/runs/{run_id}/events", headers=b).status_code == 404
    assert remote.post(f"/api/v1/runs/{run_id}/cancel", headers=b).status_code == 404
    assert remote.delete(f"/api/v1/runs/{run_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/tasks/{task_id}", headers=b).status_code == 404
    assert remote.post(
        "/api/v1/runs",
        headers=b,
        json={"project_id": project["id"], "goal": "Take over Alice project"},
    ).status_code == 404

    assert remote.get(f"/api/v1/runs/{run_id}", headers=a).status_code == 200
    assert remote.get(f"/api/v1/tasks/{task_id}", headers=a).status_code == 200
    assert remote.get(
        "/api/v1/runs", headers=a, params={"project_id": project["id"]}
    ).json()[0]["id"] == run_id
    assert remote.get(f"/api/v1/runs/{run_id}", headers=admin).status_code == 200

    assert remote.get("/api/v1/agents/runs", headers=b).json() == []
    assert remote.get(
        "/api/v1/agents/runs", headers=b, params={"project_id": project["id"]}
    ).json() == []
    assert remote.get(f"/api/v1/agents/runs/{agent_run_id}", headers=b).status_code == 404
    assert remote.get(f"/api/v1/agents/runs/{agent_run_id}", headers=a).status_code == 200
    assert remote.get(
        "/api/v1/agents/runs", headers=a, params={"project_id": project["id"]}
    ).json()[0]["id"] == agent_run_id
    assert remote.get(
        "/api/v1/agents/runs", headers=admin, params={"project_id": project["id"]}
    ).json()[0]["id"] == agent_run_id


def test_ownership_migration_backfills_existing_linked_records(tmp_path: Path) -> None:
    migration = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "database"
        / "migrations"
        / "008_ownership.sql"
    )
    assert migration.is_file()
    with sqlite3.connect(tmp_path / "legacy.db") as connection:
        connection.executescript(
            """
            CREATE TABLE users (id TEXT PRIMARY KEY);
            CREATE TABLE projects (id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id));
            CREATE TABLE chats (id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id));
            CREATE TABLE workflows (id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id));
            CREATE TABLE workflow_runs (
                id TEXT PRIMARY KEY,
                workflow_id TEXT REFERENCES workflows(id),
                project_id TEXT REFERENCES projects(id)
            );
            CREATE TABLE proposals (id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id));
            CREATE TABLE task_runs (id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id));
            CREATE TABLE approvals (id TEXT PRIMARY KEY, kind TEXT, subject_id TEXT);

            INSERT INTO users (id) VALUES ('alice');
            INSERT INTO projects (id, owner_id) VALUES ('p1', 'alice'), ('p2', NULL);
            INSERT INTO chats (id, project_id) VALUES ('c1', 'p1'), ('c2', 'p2'), ('c3', NULL);
            INSERT INTO workflows (id, project_id) VALUES ('w1', 'p1'), ('w2', NULL);
            INSERT INTO workflow_runs (id, workflow_id, project_id) VALUES ('wr1', 'w1', 'p1');
            INSERT INTO proposals (id, project_id) VALUES ('prop1', 'p1');
            INSERT INTO task_runs (id, project_id) VALUES ('tr1', 'p1');
            INSERT INTO approvals (id, kind, subject_id) VALUES
                ('a1', 'file_delete', 'p1'),
                ('a2', 'terminal_command', 'p1'),
                ('a3', 'proposal_apply', 'prop1'),
                ('a4', 'workflow_gate', 'wr1'),
                ('a5', 'run_execute', 'tr1'),
                ('a6', 'paid_usage', 'p1'),
                ('a7', 'file_delete', 'missing');
            """
        )
        connection.executescript(migration.read_text(encoding="utf-8"))

        def owner(table: str, record_id: str) -> str | None:
            row = connection.execute(
                f"SELECT owner_id FROM {table} WHERE id = ?", (record_id,)
            ).fetchone()
            assert row is not None
            return row[0]

        assert owner("chats", "c1") == "alice"
        assert owner("chats", "c2") is None
        assert owner("chats", "c3") is None
        assert owner("workflows", "w1") == "alice"
        assert owner("workflows", "w2") is None
        for approval_id in ("a1", "a2", "a3", "a4", "a5"):
            assert owner("approvals", approval_id) == "alice"
        assert owner("approvals", "a6") is None
        assert owner("approvals", "a7") is None
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        assert {"idx_chats_owner", "idx_workflows_owner", "idx_approvals_owner"} <= indexes


def test_global_configuration_gates_and_usage_scoping(world: dict[str, Any]) -> None:
    remote = world["remote"]
    a, b, admin = world["a"], world["b"], world["admin"]
    a_project = _project(remote, a, "Alice Usage Project")
    b_project = _project(remote, b, "Bob Usage Project")
    seeded = _seed_orchestrator_records(a_project["id"])

    from app.usage.service import record_usage, set_budget

    record_usage(
        "openai_compatible",
        "mock-model",
        {"total_tokens": 10},
        project_id=a_project["id"],
    )
    record_usage(
        "openai_compatible",
        "mock-model",
        {"total_tokens": 77},
        project_id=b_project["id"],
    )
    set_budget("project", a_project["id"], 5.0, None)
    set_budget("project", b_project["id"], 6.0, None)

    a_usage = remote.get("/api/v1/usage", headers=a)
    assert a_usage.status_code == 200
    assert a_usage.json()["totals"]["total_tokens"] == 10
    assert {item["project_id"] for item in a_usage.json()["recent"]} == {a_project["id"]}
    b_usage = remote.get("/api/v1/usage", headers=b)
    assert b_usage.status_code == 200
    assert b_usage.json()["totals"]["total_tokens"] == 77
    assert {item["project_id"] for item in b_usage.json()["recent"]} == {b_project["id"]}
    admin_usage = remote.get("/api/v1/usage", headers=admin)
    assert admin_usage.status_code == 200
    assert admin_usage.json()["totals"]["total_tokens"] == 87

    assert remote.get(
        "/api/v1/usage", headers=b, params={"project_id": a_project["id"]}
    ).status_code == 404
    assert remote.get(
        "/api/v1/usage/check", headers=b, params={"project_id": a_project["id"]}
    ).status_code == 404
    assert remote.get(
        "/api/v1/usage/check", headers=b, params={"task_id": seeded["task_id"]}
    ).status_code == 404
    assert remote.get(
        "/api/v1/usage/check", headers=a, params={"project_id": a_project["id"]}
    ).status_code == 200
    assert remote.get(
        "/api/v1/usage/check", headers=a, params={"task_id": seeded["task_id"]}
    ).status_code == 200

    a_budgets = remote.get("/api/v1/usage/budgets", headers=a).json()["budgets"]
    b_budgets = remote.get("/api/v1/usage/budgets", headers=b).json()["budgets"]
    admin_budgets = remote.get("/api/v1/usage/budgets", headers=admin).json()["budgets"]
    assert a_project["id"] in {item["scope_id"] for item in a_budgets}
    assert b_project["id"] not in {item["scope_id"] for item in a_budgets}
    assert b_project["id"] in {item["scope_id"] for item in b_budgets}
    assert a_project["id"] not in {item["scope_id"] for item in b_budgets}
    assert {a_project["id"], b_project["id"]} <= {item["scope_id"] for item in admin_budgets}

    assert remote.put(
        "/api/v1/usage/budgets",
        headers=a,
        json={"scope": "project", "scope_id": a_project["id"], "limit_usd": 1},
    ).status_code == 403
    assert remote.delete(
        "/api/v1/usage/budgets", headers=a, params={"scope": "project", "scope_id": a_project["id"]}
    ).status_code == 403

    assert remote.get("/api/v1/router/settings", headers=b).status_code == 200
    assert remote.put(
        "/api/v1/router/settings", headers=b, json={"blocked_providers": ["openai_compatible"]}
    ).status_code == 403
    assert remote.post(
        "/api/v1/router/select",
        headers=b,
        json={"task_type": "coding", "project_id": a_project["id"]},
    ).status_code == 404
    own_select = remote.post(
        "/api/v1/router/select",
        headers=b,
        json={"task_type": "coding", "project_id": b_project["id"]},
    )
    assert own_select.status_code == 200

    assert remote.get("/api/v1/marketplace", headers=b).status_code == 200
    assert remote.post(
        "/api/v1/marketplace/plugins/hello-mcp/install",
        headers=b,
        json={"approval_id": "missing"},
    ).status_code == 403
    assert remote.delete("/api/v1/marketplace/plugins/hello-mcp", headers=b).status_code == 403
    assert remote.get("/api/v1/tools", headers=b).status_code == 200
    assert remote.post(
        "/api/v1/tools/permissions",
        headers=b,
        json={
            "subject_type": "project",
            "subject_id": a_project["id"],
            "tool_name": "workspace.read",
            "permission": "allow",
        },
    ).status_code == 403
    assert remote.delete("/api/v1/tools/permissions/missing", headers=b).status_code == 403
    assert remote.post(
        "/api/v1/tools/check",
        headers=b,
        json={
            "subject_type": "project",
            "subject_id": b_project["id"],
            "tool_name": "workspace.read",
            "permission": "allow",
        },
    ).status_code == 200


def test_interactive_terminal_sessions_are_owner_scoped(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from app.terminal import interactive
    from app.terminal.interactive import build_interactive_approval_payload

    class FakeShell:
        def __init__(self) -> None:
            self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
            self.queue.put_nowait(b"ready\r\n")
            self.closed = False
            self.pid = 4242

        def write(self, data: bytes) -> None:
            if self.closed:
                raise RuntimeError("closed")
            self.queue.put_nowait(data)

        async def close(self) -> None:
            if not self.closed:
                self.closed = True
                self.queue.put_nowait(None)

    async def spawn(_project_root: str) -> FakeShell:
        return FakeShell()

    monkeypatch.setattr(
        "app.terminal.service.detect_sandbox",
        lambda **_kwargs: {
            "tool": "bwrap",
            "available": True,
            "reason": "",
            "architecture": "test",
            "network": "denied",
            "filesystem": "project-scoped",
            "fallback_to_host": False,
        },
    )
    monkeypatch.setattr(interactive, "_spawn_shell", spawn)
    interactive._sessions.clear()

    remote = world["remote"]
    alice_headers, bob_headers, admin_headers = world["a"], world["b"], world["admin"]
    project = _project(remote, alice_headers, "Alice Interactive Terminal")
    payload = build_interactive_approval_payload(project["id"])
    requested = remote.post(
        "/api/v1/approvals",
        headers=alice_headers,
        json={
            "kind": "terminal_interactive",
            "subject_id": project["id"],
            "payload": payload,
            "reason": "owner isolation test",
        },
    )
    assert requested.status_code == 201, requested.text
    approval_id = requested.json()["id"]
    approved = remote.post(
        f"/api/v1/approvals/{approval_id}/decision",
        headers=alice_headers,
        json={"approved": True, "note": "test"},
    )
    assert approved.status_code == 200, approved.text

    opened = remote.post(
        "/api/v1/terminal/sessions",
        headers=alice_headers,
        json={"project_id": project["id"], "approval_id": approval_id},
    )
    assert opened.status_code == 200, opened.text
    session_id = opened.json()["id"]

    assert remote.get(
        f"/api/v1/terminal/sessions/{session_id}", headers=alice_headers
    ).status_code == 200
    assert remote.get(
        f"/api/v1/terminal/sessions/{session_id}", headers=admin_headers
    ).status_code == 200
    assert remote.get(
        f"/api/v1/terminal/sessions/{session_id}", headers=bob_headers
    ).status_code == 404
    assert remote.post(
        f"/api/v1/terminal/sessions/{session_id}/input",
        headers=bob_headers,
        json={"data": "unauthorized"},
    ).status_code == 404
    assert all(
        item["id"] != session_id
        for item in remote.get("/api/v1/terminal/sessions", headers=bob_headers).json()
    )

    assert world["local"].delete(
        f"/api/v1/terminal/sessions/{session_id}"
    ).status_code == 200
