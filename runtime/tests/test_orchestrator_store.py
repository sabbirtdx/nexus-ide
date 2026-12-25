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

def sample_plan():
    return {
        "id": "plan-123",
        "summary": "A safe implementation plan.",
        "user_prompt": "Build a feature.",
        "execution_policy": "read_only_plan",
        "requires_approval_before_execution": True,
        "execution_started": False,
        "topological_order": ["plan", "qa"],
        "nodes": [
            {"id": "plan", "role": "planner", "title": "Plan work",
             "description": "Split the requested work.", "depends_on": [],
             "status": "planned", "execution_enabled": False},
            {"id": "qa", "role": "qa", "title": "Validate work",
             "description": "Define validation evidence.", "depends_on": ["plan"],
             "status": "planned", "execution_enabled": False},
        ],
        "model": {"provider": "ollama", "name": "local-test", "scope": "local_device"},
    }

def test_plan_generation_persists_plan_and_nodes(client, monkeypatch):
    from app.tasks import orchestrator_routes
    async def fake_create(prompt, preferred_provider=None, model_name=None, project_id=None):
        assert prompt == "Build a feature."
        return sample_plan()
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_create)
    response = client.post("/api/v1/orchestrator/plan", json={"prompt": "Build a feature."})
    assert response.status_code == 200
    plan = response.json()
    assert plan["status"] == "awaiting_approval"
    assert plan["execution_started"] is False
    assert all(node["execution_enabled"] is False for node in plan["nodes"])
    detail = client.get("/api/v1/orchestrator/plans/plan-123")
    assert detail.status_code == 200
    assert len(detail.json()["nodes"]) == 2
    assert detail.json()["events"][0]["event_type"] == "created"
    listing = client.get("/api/v1/orchestrator/plans")
    assert listing.status_code == 200
    assert listing.json()[0]["id"] == "plan-123"

def test_plan_approval_is_audited_but_does_not_start_execution(client, monkeypatch):
    from app.tasks import orchestrator_routes
    async def fake_create(prompt, preferred_provider=None, model_name=None, project_id=None):
        return sample_plan()
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_create)
    created = client.post("/api/v1/orchestrator/plan", json={"prompt": "Build it."})
    assert created.status_code == 200
    approved = client.post("/api/v1/orchestrator/plans/plan-123/approve")
    assert approved.status_code == 200
    plan = approved.json()
    assert plan["status"] == "approved"
    assert plan["execution_started"] is False
    assert all(node["execution_enabled"] is False for node in plan["nodes"])
    assert plan["events"][-1]["event_type"] == "approved"

def test_plan_cancel_and_invalid_state_transition(client, monkeypatch):
    from app.tasks import orchestrator_routes
    async def fake_create(prompt, preferred_provider=None, model_name=None, project_id=None):
        return sample_plan()
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_create)
    client.post("/api/v1/orchestrator/plan", json={"prompt": "Build it."})
    cancelled = client.post("/api/v1/orchestrator/plans/plan-123/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    conflict = client.post("/api/v1/orchestrator/plans/plan-123/approve")
    assert conflict.status_code == 409

def test_unknown_plan_returns_404(client):
    response = client.get("/api/v1/orchestrator/plans/not-a-plan")
    assert response.status_code == 404

def test_plan_list_limit_is_bounded(client):
    response = client.get("/api/v1/orchestrator/plans", params={"limit": 101})
    assert response.status_code == 422
