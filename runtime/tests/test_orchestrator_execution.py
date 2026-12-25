from pathlib import Path
import threading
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

def sample_plan():
    return {
        "id": "plan-agent-test", "summary": "Build a safe feature.",
        "user_prompt": "Build a feature with tests.",
        "execution_policy": "read_only_plan", "requires_approval_before_execution": True,
        "execution_started": False, "topological_order": ["planner", "qa"],
        "nodes": [
            {"id": "planner", "role": "planner", "title": "Architecture plan",
             "description": "Outline the implementation.", "depends_on": [],
             "status": "planned", "execution_enabled": False},
            {"id": "qa", "role": "qa", "title": "QA review",
             "description": "Identify verification steps.", "depends_on": ["planner"],
             "status": "planned", "execution_enabled": False},
        ],
        "model": {"provider": "ollama", "name": "fake-local", "scope": "local_device"},
    }

def create_approved_plan(client, monkeypatch):
    from app.tasks import orchestrator_routes
    async def fake_plan(prompt, preferred_provider=None, model_name=None, project_id=None):
        return sample_plan()
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_plan)
    created = client.post("/api/v1/orchestrator/plan", json={"prompt": "Build it."})
    assert created.status_code == 200
    approved = client.post("/api/v1/orchestrator/plans/plan-agent-test/approve")
    assert approved.status_code == 200

def test_agents_cannot_execute_before_plan_approval(client, monkeypatch):
    from app.tasks import orchestrator_routes
    async def fake_plan(prompt, preferred_provider=None, model_name=None, project_id=None):
        return sample_plan()
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_plan)
    client.post("/api/v1/orchestrator/plan", json={"prompt": "Build it."})
    response = client.post("/api/v1/orchestrator/plans/plan-agent-test/execute")
    assert response.status_code == 409

def test_sequential_agents_execute_locally_and_receive_dependency_reports(client, monkeypatch):
    from app.tasks import orchestrator_routes, orchestrator_execution
    create_approved_plan(client, monkeypatch)
    async def local_route(*, task_type):
        assert task_type == "agent"
        return {"provider": "ollama", "model": "fake-local"}
    calls = []
    async def fake_generate(model, prompt):
        calls.append(prompt)
        if len(calls) == 1:
            assert "Architecture plan" in prompt
            return {"response": "Planner report: use bounded modules."}
        assert "Planner report: use bounded modules." in prompt
        assert "QA review" in prompt
        return {"response": "QA report: add unit and integration tests."}
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fake_generate)
    started = client.post("/api/v1/orchestrator/plans/plan-agent-test/execute")
    assert started.status_code == 202
    run_id = started.json()["id"]
    current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    for _ in range(100):
        if current["status"] != "queued" and current["status"] != "running":
            break
        time.sleep(0.025)
        current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    assert current["status"] == "succeeded"
    assert [node["status"] for node in current["nodes"]] == ["succeeded", "succeeded"]
    assert current["nodes"][0]["result"] == "Planner report: use bounded modules."
    assert current["nodes"][1]["result"] == "QA report: add unit and integration tests."
    assert len(calls) == 2

def test_agent_run_can_be_cancelled_during_local_inference(client, monkeypatch):
    import asyncio
    from app.tasks import orchestrator_routes, orchestrator_execution
    create_approved_plan(client, monkeypatch)
    started_event = threading.Event()
    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "slow-local"}
    async def slow_generate(model, prompt):
        started_event.set()
        await asyncio.sleep(30)
        return {"response": "Should not persist."}
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", slow_generate)
    started = client.post("/api/v1/orchestrator/plans/plan-agent-test/execute")
    assert started.status_code == 202
    run_id = started.json()["id"]
    assert started_event.wait(timeout=3)
    cancelled = client.post(f"/api/v1/orchestrator/runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    time.sleep(0.05)
    current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    assert current["status"] == "cancelled"
    assert all(node["status"] == "cancelled" for node in current["nodes"])

def test_plan_cannot_be_executed_twice(client, monkeypatch):
    from app.tasks import orchestrator_routes
    from app.tasks.orchestrator_run_store import create_run, RunStateConflictError
    create_approved_plan(client, monkeypatch)
    create_run("plan-agent-test", "ollama", "fake-local")
    with pytest.raises(RunStateConflictError):
        create_run("plan-agent-test", "ollama", "fake-local")


def test_agent_failure_blocks_dependent_nodes(client, monkeypatch):
    from app.tasks import orchestrator_routes, orchestrator_execution
    create_approved_plan(client, monkeypatch)
    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "failing-local"}
    async def fail_generate(model, prompt):
        raise RuntimeError("Local model request failed.")
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fail_generate)
    started = client.post("/api/v1/orchestrator/plans/plan-agent-test/execute")
    run_id = started.json()["id"]
    current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    for _ in range(100):
        if current["status"] not in {"queued", "running"}:
            break
        time.sleep(0.025)
        current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    assert current["status"] == "failed"
    assert current["nodes"][0]["status"] == "failed"
    assert current["nodes"][1]["status"] == "blocked"

def test_startup_recovery_marks_running_agent_as_failed(client, monkeypatch):
    from app.tasks import orchestrator_routes
    from app.tasks.orchestrator_run_store import create_run, start_run, start_node, recover_interrupted_runs
    create_approved_plan(client, monkeypatch)
    run = create_run("plan-agent-test", "ollama", "local-test")
    start_run(run["id"])
    start_node(run["id"], "planner")
    assert recover_interrupted_runs() == 1
    current = client.get(f"/api/v1/orchestrator/runs/{run['id']}").json()
    assert current["status"] == "failed"
    assert current["nodes"][0]["status"] == "failed"
    assert current["nodes"][1]["status"] == "blocked"


def test_agent_payload_remains_valid_json_under_size_limit():
    import json
    from app.tasks.orchestrator_execution import _bounded_payload_json
    payload = {
        "original_goal_untrusted": "goal" * 4000,
        "project_reference_untrusted": "project" * 4000,
        "completed_dependency_reports_untrusted": [
            {"node_id": "dep", "result": "report" * 4000}
        ],
    }
    encoded = _bounded_payload_json(payload, limit=3000)
    assert len(encoded) <= 3000
    parsed = json.loads(encoded)
    assert "original_goal_untrusted" in parsed


def _parallel_plan():
    plan = sample_plan()
    plan["id"] = "parallel-agent-plan"
    plan["summary"] = "Run independent specialists concurrently."
    plan["topological_order"] = ["architect", "backend", "qa"]
    plan["nodes"] = [
        {"id": "architect", "role": "architect", "title": "Independent architecture review",
         "description": "Review architecture independently.", "depends_on": [],
         "status": "planned", "execution_enabled": False},
        {"id": "backend", "role": "backend", "title": "Independent backend review",
         "description": "Review backend independently.", "depends_on": [],
         "status": "planned", "execution_enabled": False},
        {"id": "qa", "role": "qa", "title": "Integrated QA review",
         "description": "Review both specialist reports.", "depends_on": ["architect", "backend"],
         "status": "planned", "execution_enabled": False},
    ]
    return plan

def _create_parallel_approved_plan(client, monkeypatch, plan=None):
    from app.tasks import orchestrator_routes
    selected = plan or _parallel_plan()
    async def fake_plan(prompt, preferred_provider=None, model_name=None, project_id=None):
        return selected
    monkeypatch.setattr(orchestrator_routes, "create_local_plan", fake_plan)
    created = client.post("/api/v1/orchestrator/plan", json={"prompt": "Review this project."})
    assert created.status_code == 200
    approved = client.post(f"/api/v1/orchestrator/plans/{selected['id']}/approve")
    assert approved.status_code == 200

def _wait_for_run(client, run_id):
    current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    for _ in range(160):
        if current["status"] not in {"queued", "running"}:
            break
        time.sleep(0.025)
        current = client.get(f"/api/v1/orchestrator/runs/{run_id}").json()
    return current

def test_independent_specialists_run_in_parallel_and_dependencies_wait(client, monkeypatch):
    import asyncio
    from app.tasks import orchestrator_routes, orchestrator_execution
    _create_parallel_approved_plan(client, monkeypatch)
    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "parallel-local"}
    active = 0
    maximum_active = 0
    async def fake_generate(model, prompt):
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        try:
            if "Integrated QA review" in prompt:
                assert "Architecture report" in prompt
                assert "Backend report" in prompt
            await asyncio.sleep(0.08)
            if "Independent architecture review" in prompt:
                return {"response": "Architecture report"}
            if "Independent backend review" in prompt:
                return {"response": "Backend report"}
            return {"response": "Integrated QA passed"}
        finally:
            active -= 1
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fake_generate)
    started = client.post("/api/v1/orchestrator/plans/parallel-agent-plan/execute")
    assert started.status_code == 202
    current = _wait_for_run(client, started.json()["id"])
    assert current["status"] == "succeeded"
    assert maximum_active == 2
    assert [node["status"] for node in current["nodes"]] == ["succeeded"] * 3
    assert current["nodes"][2]["result"] == "Integrated QA passed"

def test_parallel_agent_failure_cancels_siblings_and_blocks_dependents(client, monkeypatch):
    import asyncio
    from app.tasks import orchestrator_routes, orchestrator_execution
    _create_parallel_approved_plan(client, monkeypatch)
    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "parallel-failing"}
    both_started = asyncio.Event()
    active = 0
    async def fake_generate(model, prompt):
        nonlocal active
        active += 1
        if active == 2:
            both_started.set()
        try:
            if "Independent architecture review" in prompt:
                await asyncio.wait_for(both_started.wait(), timeout=2)
                raise RuntimeError("Architecture specialist failed.")
            if "Independent backend review" in prompt:
                await asyncio.wait_for(both_started.wait(), timeout=2)
                await asyncio.sleep(10)
                return {"response": "Must be cancelled"}
            raise AssertionError("Dependent QA must not start after failure.")
        finally:
            active -= 1
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fake_generate)
    started = client.post("/api/v1/orchestrator/plans/parallel-agent-plan/execute")
    current = _wait_for_run(client, started.json()["id"])
    assert current["status"] == "failed"
    states = {node["node_id"]: node["status"] for node in current["nodes"]}
    assert states["architect"] == "failed"
    assert states["backend"] == "cancelled"
    assert states["qa"] == "blocked"

def test_failed_agent_run_can_retry_only_unsuccessful_nodes(client, monkeypatch):
    from app.tasks import orchestrator_routes, orchestrator_execution
    create_approved_plan(client, monkeypatch)
    async def local_route(*, task_type):
        return {"provider": "ollama", "model": "retry-local"}
    calls = 0
    async def fake_generate(model, prompt):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("Temporary local model failure.")
        if "Architecture plan" in prompt:
            return {"response": "Architecture report retained after retry."}
        assert "Architecture report retained after retry." in prompt
        return {"response": "QA report after retry."}
    monkeypatch.setattr(orchestrator_routes, "route_local_model", local_route)
    monkeypatch.setattr(orchestrator_execution.ollama, "generate", fake_generate)
    started = client.post("/api/v1/orchestrator/plans/plan-agent-test/execute")
    failed = _wait_for_run(client, started.json()["id"])
    assert failed["status"] == "failed"
    assert failed["attempt"] == 1
    retried = client.post(f"/api/v1/orchestrator/runs/{failed['id']}/retry")
    assert retried.status_code == 202
    completed = _wait_for_run(client, failed["id"])
    assert completed["status"] == "succeeded"
    assert completed["attempt"] == 2
    assert all(node["status"] == "succeeded" for node in completed["nodes"])
