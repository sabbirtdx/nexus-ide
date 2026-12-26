from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.api.middleware import reset_rate_limit_state


def test_security_headers_present_on_api_responses(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    headers = response.headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cross-Origin-Opener-Policy"] == "same-origin"
    assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert "camera=()" in headers["Permissions-Policy"]
    csp = headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp

    docs_response = client.get("/openapi.json")
    assert docs_response.status_code == 200
    # The OpenAPI document is not an API data response; it gets the baseline
    # headers but not the strict API CSP (Swagger UI needs its own policy).
    assert docs_response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" not in docs_response.headers


def test_rate_limit_returns_429_with_retry_after(client: TestClient, monkeypatch) -> None:
    reset_rate_limit_state()
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "5")
    monkeypatch.setenv("NEXUS_RATE_LIMIT_WINDOW_SECONDS", "60")

    statuses = [client.get("/api/v1/capabilities").status_code for _ in range(5)]
    assert statuses == [200, 200, 200, 200, 200]

    limited = client.get("/api/v1/capabilities")
    assert limited.status_code == 429
    detail = limited.json()["detail"]
    assert "Rate limit exceeded" in detail
    assert limited.headers["Retry-After"]
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.headers["X-RateLimit-Limit"] == "5"
    assert limited.headers["X-RateLimit-Remaining"] == "0"

    # Remaining budget is reported on allowed responses too (fresh window).
    reset_rate_limit_state()
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "3")
    ok = client.get("/api/v1/capabilities")
    assert ok.status_code == 200
    assert ok.headers["X-RateLimit-Limit"] == "3"
    assert ok.headers["X-RateLimit-Remaining"] == "2"


def test_rate_limit_health_probes_are_exempt(client: TestClient, monkeypatch) -> None:
    reset_rate_limit_state()
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setenv("NEXUS_RATE_LIMIT_WINDOW_SECONDS", "60")

    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/health").status_code == 200
    # Non-exempt endpoints still trip after the single allowed request.
    assert client.get("/api/v1/capabilities").status_code == 200
    assert client.get("/api/v1/capabilities").status_code == 429


def test_rate_limit_window_resets(client: TestClient, monkeypatch) -> None:
    reset_rate_limit_state()
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("NEXUS_RATE_LIMIT_WINDOW_SECONDS", "1")

    assert client.get("/api/v1/capabilities").status_code == 200
    assert client.get("/api/v1/capabilities").status_code == 200
    assert client.get("/api/v1/capabilities").status_code == 429
    time.sleep(1.15)
    assert client.get("/api/v1/capabilities").status_code == 200


def test_rate_limit_can_be_disabled(client: TestClient, monkeypatch) -> None:
    reset_rate_limit_state()
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    statuses = [client.get("/api/v1/capabilities").status_code for _ in range(20)]
    assert statuses == [200] * 20
