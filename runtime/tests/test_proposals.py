import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.tasks.service import approve_task, create_task, finish_task, start_task


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client


def create_completed_project_task(client: TestClient) -> tuple[dict, dict, Path]:
    project_response = client.post("/api/v1/projects", json={"name": "Proposal Test"})
    assert project_response.status_code == 201
    project = project_response.json()
    import os
    root = Path(os.environ["NEXUS_WORKSPACE_ROOT"]) / project["id"]
    (root / "src").mkdir()
    target = root / "src" / "app.py"
    target.write_text("print('before')\\n", encoding="utf-8")

    task = create_task("Update app", "Change the app greeting.", project["id"])
    approve_task(task["id"])
    start_task(task["id"], "ollama", "test-model")
    completed = finish_task(
        task["id"],
        "The task is ready for a code proposal.",
        provider="ollama",
        model="test-model",
    )
    assert completed["status"] == "succeeded"
    return project, completed, target


def test_generated_code_proposal_requires_approval_before_apply(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, task, target = create_completed_project_task(client)

    async def fake_generate(model: str, prompt: str) -> dict:
        assert model == "test-model"
        assert "SAFE CODE CHANGE PROPOSAL" in prompt
        return {
            "response": json.dumps({
                "changes": [{
                    "path": "src/app.py",
                    "content": "print('after')\\n",
                }]
            })
        }

    monkeypatch.setattr("app.tasks.proposal_routes.ollama.generate", fake_generate)
    generated = client.post(f"/api/v1/tasks/{task['id']}/proposals/generate")

    assert generated.status_code == 201
    proposals = generated.json()
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal["status"] == "pending"
    assert proposal["original_sha256"] == hashlib.sha256(
        b"print('before')\\n"
    ).hexdigest()
    assert target.read_text(encoding="utf-8") == "print('before')\\n"

    blocked = client.post(f"/api/v1/proposals/{proposal['id']}/apply")
    assert blocked.status_code == 409
    assert target.read_text(encoding="utf-8") == "print('before')\\n"

    approved = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    applied = client.post(f"/api/v1/proposals/{proposal['id']}/apply")
    assert applied.status_code == 200
    assert applied.json()["status"] == "applied"
    assert target.read_text(encoding="utf-8") == "print('after')\\n"


def test_proposal_apply_rejects_external_file_change(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, task, target = create_completed_project_task(client)

    async def fake_generate(model: str, prompt: str) -> dict:
        return {
            "response": json.dumps({
                "changes": [{"path": "src/app.py", "content": "print('proposal')\\n"}]
            })
        }

    monkeypatch.setattr("app.tasks.proposal_routes.ollama.generate", fake_generate)
    generated = client.post(f"/api/v1/tasks/{task['id']}/proposals/generate")
    proposal = generated.json()[0]
    approved = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert approved.status_code == 200

    target.write_text("external edit\\n", encoding="utf-8")
    applied = client.post(f"/api/v1/proposals/{proposal['id']}/apply")

    assert applied.status_code == 409
    assert target.read_text(encoding="utf-8") == "external edit\\n"
    refreshed = client.get(f"/api/v1/tasks/{task['id']}/proposals")
    assert refreshed.json()[0]["status"] == "conflict"


def test_proposal_generation_rejects_task_without_project(client: TestClient) -> None:
    task = create_task("No project", "Answer only.")
    approve_task(task["id"])
    start_task(task["id"], "ollama", "test-model")
    finish_task(task["id"], "done", provider="ollama", model="test-model")

    response = client.post(f"/api/v1/tasks/{task['id']}/proposals/generate")

    assert response.status_code == 409


def test_proposal_parser_rejects_traversal_and_secret_material() -> None:
    from app.tasks.proposal_routes import _parse_changes
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        _parse_changes(json.dumps({
            "changes": [{"path": "../outside.py", "content": "print('x')"}]
        }))

    with pytest.raises(HTTPException):
        _parse_changes(json.dumps({
            "changes": [{
                "path": "src/settings.py",
                "content": "api_key = 'this-is-a-long-secret-value'",
            }]
        }))



def test_proposal_does_not_store_existing_file_with_credential_material(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, task, target = create_completed_project_task(client)
    target.write_text("api_key = 'this-is-a-long-secret-value'\\n", encoding="utf-8")

    async def fake_generate(model: str, prompt: str) -> dict:
        return {
            "response": json.dumps({
                "changes": [{"path": "src/app.py", "content": "print('safe')\\n"}]
            })
        }

    monkeypatch.setattr("app.tasks.proposal_routes.ollama.generate", fake_generate)
    response = client.post(f"/api/v1/tasks/{task['id']}/proposals/generate")

    assert response.status_code == 400
    assert "credential" in response.json()["detail"].lower()
    assert target.read_text(encoding="utf-8") == "api_key = 'this-is-a-long-secret-value'\\n"
    assert client.get(f"/api/v1/tasks/{task['id']}/proposals").json() == []
