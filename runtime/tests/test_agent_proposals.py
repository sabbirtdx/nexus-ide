from pathlib import Path
import asyncio
import json
import time
import pytest
from fastapi.testclient import TestClient
from app.main import app

@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client

def create_project_run(client, monkeypatch, tmp_path):
    from app.tasks import orchestrator_routes, orchestrator_execution
    project = client.post("/api/v1/projects", json={"name": "Agent proposal project"}).json()
    source = tmp_path / "workspaces" / project["id"] / "main.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    plan = {
        "id": "agent-proposal-plan", "summary": "Update the local project safely.",
        "user_prompt": "Change VALUE to 2.",
        "project_id": project["id"],
        "execution_policy": "read_only_plan", "requires_approval_before_execution": True,
        "execution_started": False, "topological_order": ["backend"],
        "nodes": [{"id": "backend", "role": "backend", "title": "Implement the change",
                   "description": "Inspect the project and report a safe implementation.",
                   "depends_on": [], "status": "planned", "execution_enabled": False}],
        "model": {"provider": "ollama", "name": "agent-test", "scope": "local_device"},
    }
    async def fake_plan(prompt, preferred_provider=None, model_name=None, project_id=None):
        return plan
    async def fake_route(*, task_type, preferred_provider=None, model_name=None):
        return {"provider": "ollama", "model": "agent-test"}
    async def fake_agent_generate(model, prompt):
        return {"response": "Backend agent reviewed main.py and recommends changing VALUE."}
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_plan)
    monkeypatch.setattr(orchestrator_routes, "route_local_model", fake_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fake_agent_generate)
    created = client.post("/api/v1/orchestrator/plan", json={"prompt": plan["user_prompt"], "project_id": project["id"]})
    assert created.status_code == 200
    approved = client.post("/api/v1/orchestrator/plans/agent-proposal-plan/approve")
    assert approved.status_code == 200
    started = client.post("/api/v1/orchestrator/plans/agent-proposal-plan/execute")
    assert started.status_code == 202
    run_id = started.json()["id"]
    current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    for _ in range(100):
        if current["status"] not in {"queued", "running"}:
            break
        time.sleep(0.025)
        current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    assert current["status"] == "succeeded"
    return project, source, run_id

def test_agent_run_generates_pending_proposal_and_applies_only_after_approval(client, monkeypatch, tmp_path):
    from app.tasks import proposal_routes
    project, source, run_id = create_project_run(client, monkeypatch, tmp_path)
    async def fake_proposal_generate(model, prompt):
        assert "Backend agent reviewed main.py" in prompt
        return {"response": json.dumps({"changes": [
            {"path": "main.py", "content": "VALUE = 2\n"}
        ]})}
    monkeypatch.setattr(proposal_routes.ollama, "generate", fake_proposal_generate)
    generated = client.post(f"/api/v1/orchestrator/runs/{run_id}/proposals/generate")
    assert generated.status_code == 201
    proposal = generated.json()[0]
    assert proposal["task_id"] is None
    assert proposal["run_id"] == run_id
    assert proposal["status"] == "pending"
    assert source.read_text(encoding="utf-8") == "VALUE = 1\n"
    approved = client.post(f"/api/v1/proposals/{proposal['id']}/approve")
    assert approved.status_code == 200
    assert source.read_text(encoding="utf-8") == "VALUE = 1\n"
    applied = client.post(f"/api/v1/proposals/{proposal['id']}/apply")
    assert applied.status_code == 200
    assert applied.json()["status"] == "applied"
    assert source.read_text(encoding="utf-8") == "VALUE = 2\n"
    listed = client.get(f"/api/v1/orchestrator/runs/{run_id}/proposals")
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == proposal["id"]

def test_agent_run_proposal_apply_detects_external_file_change(client, monkeypatch, tmp_path):
    from app.tasks import proposal_routes
    project, source, run_id = create_project_run(client, monkeypatch, tmp_path)
    async def fake_proposal_generate(model, prompt):
        return {"response": json.dumps({"changes": [
            {"path": "main.py", "content": "VALUE = 2\n"}
        ]})}
    monkeypatch.setattr(proposal_routes.ollama, "generate", fake_proposal_generate)
    proposal = client.post(f"/api/v1/orchestrator/runs/{run_id}/proposals/generate").json()[0]
    assert client.post(f"/api/v1/proposals/{proposal['id']}/approve").status_code == 200
    source.write_text("VALUE = 99\n", encoding="utf-8")
    conflict = client.post(f"/api/v1/proposals/{proposal['id']}/apply")
    assert conflict.status_code == 409
    assert conflict.json()["detail"]
    assert source.read_text(encoding="utf-8") == "VALUE = 99\n"
    refreshed = client.get(f"/api/v1/orchestrator/runs/{run_id}/proposals").json()[0]
    assert refreshed["status"] == "conflict"
