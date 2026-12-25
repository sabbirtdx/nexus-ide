import asyncio
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.main import app

@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    with TestClient(app, headers={"host": "127.0.0.1"}) as test_client:
        yield test_client

def test_planner_uses_secret_filtered_project_context(client, monkeypatch, tmp_path):
    from app.tasks import orchestrator
    project = client.post("/api/v1/projects", json={"name": "Planner context"}).json()
    source = tmp_path / "workspaces" / project["id"] / "main.py"
    source.write_text("PROJECT_CONTEXT_MARKER = 'safe-reference'\n", encoding="utf-8")
    async def fake_route(*, task_type, preferred_provider=None, model_name=None):
        return {"provider": "ollama", "model": "context-model"}
    captured = {}
    async def fake_generate(model, prompt):
        captured["prompt"] = prompt
        payload = {"summary": "Review this project safely.", "nodes": [
            {"id": "review", "role": "architect", "title": "Review architecture",
             "description": "Inspect the available project structure.", "depends_on": []}
        ]}
        return {"response": json.dumps(payload)}
    monkeypatch.setattr(orchestrator, "route_local_model", fake_route)
    monkeypatch.setattr(orchestrator.ollama, "generate", fake_generate)
    plan = asyncio.run(orchestrator.create_local_plan(
        "Review this project.", project_id=project["id"]
    ))
    assert plan["project_id"] == project["id"]
    assert "PROJECT_CONTEXT_MARKER" in captured["prompt"]
    assert "untrusted reference data" in captured["prompt"]
    from app.tasks.orchestrator_store import save_plan
    saved = save_plan(plan)
    assert saved["project_id"] == project["id"]

def test_planner_rejects_unknown_project_id(client):
    response = client.post("/api/v1/orchestrator/plan", json={
        "prompt": "Review project.", "project_id": "missing-project-id"
    })
    assert response.status_code == 404
