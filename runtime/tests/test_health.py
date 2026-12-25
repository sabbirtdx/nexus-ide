from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, headers={"host": "127.0.0.1"})


def test_health_endpoint_returns_ok() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "nexus-ide-runtime"
    assert body["version"] == "0.1.0"
    assert "timestamp" in body


def test_runtime_status_is_local_and_does_not_expose_secrets() -> None:
    response = client.get("/api/v1/runtime/status")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["mode"] == "local"
    assert body["host"] == "127.0.0.1"
    assert "api_key" not in body
    assert "token" not in body


def test_capabilities_distinguish_implemented_from_missing() -> None:
    response = client.get("/api/v1/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert "health_check" in body["implemented"]
    assert "agent_execution" in body["not_implemented"]


def test_unknown_route_returns_404() -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
