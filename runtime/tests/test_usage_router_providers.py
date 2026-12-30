from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.providers.http import set_transport_override
from app.providers.errors import ProviderError
from app.providers import runtime as provider_runtime
from app.router.service import evaluate_candidate

from .conftest import (
    configure_mock_provider,
    create_project,
    openai_chat_response,
    openai_models_response,
)


def test_router_defaults_are_local_first_and_policy_driven(client: TestClient) -> None:
    response = client.get("/api/v1/router/settings")
    assert response.status_code == 200
    body = response.json()
    assert body["local_first"] is True
    assert body["preferred_providers"] == []
    assert body["allowed_providers"] is None
    assert body["blocked_providers"] == []
    assert body["allowed_models"] is None
    assert body["blocked_models"] == []
    assert body["require_tested_providers"] is False

    updated = client.put(
        "/api/v1/router/settings",
        json={
            "local_first": False,
            "preferred_providers": ["openai_compatible"],
            "blocked_models": ["gpt-4"],
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["local_first"] is False
    assert updated.json()["preferred_providers"] == ["openai_compatible"]
    assert updated.json()["blocked_models"] == ["gpt-4"]

    invalid = client.put("/api/v1/router/settings", json={"blocked_providers": "openai"})
    assert invalid.status_code == 422

    invalid_bool = client.put("/api/v1/router/settings", json={"local_first": "maybe"})
    assert invalid_bool.status_code == 422


def test_router_blocks_models_and_requires_eligible_candidates(
    client: TestClient,
) -> None:
    configure_mock_provider(client)
    client.put("/api/v1/router/settings", json={"blocked_models": ["mock-model"]})

    selection = client.post("/api/v1/router/select", json={"task_type": "coding"})
    assert selection.status_code == 200
    body = selection.json()
    assert body["selected"] is None
    assert any(item["reason"] == "Model is blocked." for item in body["rejected"])
    assert body["error"]

    client.put("/api/v1/router/settings", json={"blocked_models": []})
    allowed = client.post("/api/v1/router/select", json={"task_type": "coding"})
    assert allowed.status_code == 200
    selected = allowed.json()["selected"]
    assert selected["provider_id"] == "openai_compatible"
    assert selected["model"] == "mock-model"
    assert selected["classification"] == "local"
    assert selected["score"] > 0

    manual = client.post(
        "/api/v1/router/select",
        json={"manual_provider": "openai_compatible", "manual_model": "mock-model"},
    )
    assert manual.json()["manual"] is True
    assert manual.json()["selected"]["model"] == "mock-model"

    incomplete_manual = client.post(
        "/api/v1/router/select", json={"manual_provider": "openai_compatible"}
    )
    assert incomplete_manual.json()["selected"] is None
    assert incomplete_manual.json()["manual"] is True


def test_provider_configuration_enforces_key_and_ssrf_rules(
    client: TestClient,
) -> None:
    needs_key = client.put("/api/v1/providers/openai", json={"enabled": True})
    assert needs_key.status_code == 400
    assert "api key" in needs_key.json()["detail"].lower()

    metadata = client.put(
        "/api/v1/providers/openai_compatible",
        json={"base_url": "http://169.254.169.254/v1"},
    )
    assert metadata.status_code == 400

    plain_http = client.put(
        "/api/v1/providers/openai_compatible",
        json={"base_url": "http://example.com/v1"},
    )
    assert plain_http.status_code == 400
    assert "https" in plain_http.json()["detail"].lower()

    credentials = client.put(
        "/api/v1/providers/openai_compatible",
        json={
            "enabled": True,
            "base_url": "https://8.8.8.8/v1",
            "default_model": "remote-model",
            "api_key": "sk-remote1234567890abcdef",
        },
    )
    assert credentials.status_code == 200, credentials.text
    provider = credentials.json()
    assert provider["requires_paid_opt_in"] is True
    assert provider["config"]["enabled"] is True

    gated = client.post("/api/v1/router/select", json={"task_type": "general"})
    assert gated.json()["selected"] is None
    assert any(
        "paid usage opt-in" in item["reason"].lower() for item in gated.json()["rejected"]
    )

    opted_in = client.put(
        "/api/v1/providers/openai_compatible", json={"paid_opt_in": True}
    )
    assert opted_in.status_code == 200
    allowed = client.post("/api/v1/router/select", json={"task_type": "general"})
    selected = allowed.json()["selected"]
    assert selected is not None
    assert selected["provider_id"] == "openai_compatible"
    assert selected["model"] == "remote-model"
    assert selected["classification"] == "unknown"


def test_provider_test_and_discovery_use_mocked_transport(client: TestClient) -> None:
    configure_mock_provider(client)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        return httpx.Response(200, json=openai_models_response())

    set_transport_override(httpx.MockTransport(handler))

    tested = client.post("/api/v1/providers/openai_compatible/test")
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["ok"] is True
    assert body["status"] == "connected"
    assert body["model_count"] == 1
    assert body["models"][0]["id"] == "mock-model"
    assert "tools" in body["models"][0]["capabilities"]

    discovered = client.post("/api/v1/providers/openai_compatible/discover")
    assert discovered.status_code == 200
    assert discovered.json()["count"] == 1

    listed = client.get("/api/v1/providers")
    assert listed.status_code == 200
    by_id = {item["id"]: item for item in listed.json()}
    assert by_id["openai_compatible"]["config"]["last_test_status"] == "connected"
    assert by_id["openai_compatible"]["classification"] == "local"
    assert by_id["openai_compatible"]["configured"] is True

    unknown = client.get("/api/v1/providers/not-a-provider")
    assert unknown.status_code == 404

    async def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    set_transport_override(httpx.MockTransport(failing))
    failed = client.post("/api/v1/providers/openai_compatible/test")
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert failed.json()["status"] == "error"


def test_usage_summary_and_budget_gate_model_calls(client: TestClient) -> None:
    project = create_project(client, "Budget Project")
    configure_mock_provider(client)

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=openai_chat_response("budgeted reply"))

    set_transport_override(httpx.MockTransport(handler))

    chat = client.post("/api/v1/chats", json={"project_id": project["id"]})
    chat_id = chat.json()["id"]
    sent = client.post(f"/api/v1/chats/{chat_id}/messages", json={"content": "hello"})
    assert sent.status_code == 200, sent.text

    usage = client.get("/api/v1/usage", params={"project_id": project["id"]})
    assert usage.status_code == 200
    totals = usage.json()["totals"]
    assert totals["calls"] == 1
    assert totals["prompt_tokens"] == 10
    assert totals["completion_tokens"] == 5
    assert totals["total_tokens"] == 15
    assert totals["estimated_token_calls"] == 0
    assert usage.json()["by_provider_model"][0]["provider_id"] == "openai_compatible"

    set_budget = client.put(
        "/api/v1/usage/budgets",
        json={"scope": "project", "scope_id": project["id"], "limit_usd": 0.0},
    )
    assert set_budget.status_code == 200, set_budget.text

    check = client.get("/api/v1/usage/check", params={"project_id": project["id"]})
    assert check.status_code == 200
    check_body = check.json()
    assert check_body["allowed"] is False
    assert "exhausted" in check_body["reason"]
    assert check_body["remaining_usd"] is not None

    blocked_select = client.post(
        "/api/v1/router/select",
        json={"task_type": "chat", "project_id": project["id"]},
    )
    assert blocked_select.json()["selected"] is None

    blocked_message = client.post(
        f"/api/v1/chats/{chat_id}/messages", json={"content": "should be blocked"}
    )
    assert blocked_message.status_code == 503
    assert "exhausted" in blocked_message.json()["detail"].lower()

    removed = client.delete(
        "/api/v1/usage/budgets",
        params={"scope": "project", "scope_id": project["id"]},
    )
    assert removed.status_code == 200
    assert removed.json()["deleted"] is True

    after = client.get("/api/v1/usage/check", params={"project_id": project["id"]})
    assert after.json()["allowed"] is True

    invalid_scope = client.put(
        "/api/v1/usage/budgets", json={"scope": "team", "scope_id": "x"}
    )
    assert invalid_scope.status_code == 422

    budgets = client.get("/api/v1/usage/budgets")
    assert budgets.status_code == 200
    assert all(item["scope"] != "project" for item in budgets.json()["budgets"])

def test_clearing_enabled_provider_key_preserves_credential_on_rejection(
    client: TestClient,
) -> None:
    configured = client.put(
        "/api/v1/providers/openai",
        json={
            "enabled": True,
            "default_model": "gpt-test-model",
            "api_key": "sk-provider-test-secret",
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["has_api_key"] is True

    rejected = client.put(
        "/api/v1/providers/openai",
        json={"clear_api_key": True},
    )
    assert rejected.status_code == 400, rejected.text
    assert "needs an api key" in rejected.json()["detail"].lower()

    preserved = client.get("/api/v1/providers/openai")
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["has_api_key"] is True
    assert preserved.json()["config"]["enabled"] is True

    cleared = client.put(
        "/api/v1/providers/openai",
        json={"enabled": False, "clear_api_key": True},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["has_api_key"] is False
    assert cleared.json()["config"]["enabled"] is False


def test_free_mode_rejects_unknown_or_paid_provider_even_after_opt_in(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/openai_compatible",
        json={
            "enabled": True,
            "base_url": "https://8.8.8.8/v1",
            "default_model": "remote-model",
            "api_key": "sk-free-mode-policy-test",
            "paid_opt_in": True,
        },
    )
    assert configured.status_code == 200, configured.text

    free_selection = client.post("/api/v1/router/select", json={"task_type": "coding", "mode": "free"})
    assert free_selection.status_code == 200
    body = free_selection.json()
    assert body["selected"] is None
    assert body["rejected"]

    manual_free_selection = client.post(
        "/api/v1/router/select",
        json={
            "task_type": "coding",
            "mode": "free",
            "manual_provider": "openai_compatible",
            "manual_model": "remote-model",
        },
    )
    assert manual_free_selection.status_code == 200
    assert manual_free_selection.json()["selected"] is None


def test_free_mode_rejects_invalid_mode_value(client: TestClient) -> None:
    response = client.post("/api/v1/router/select", json={"mode": "unlimited"})
    assert response.status_code == 422


def test_free_mode_allows_only_verified_zero_cost_models_from_free_tier_providers() -> None:
    provider = {
        "id": "openrouter",
        "name": "OpenRouter",
        "classification": "free_tier",
        "requires_paid_opt_in": True,
        "reasons": [],
        "config": {
            "enabled": True,
            "paid_opt_in": False,
            "last_test_status": "connected",
            "last_latency_ms": 100,
            "priority": 100,
            "default_model": "",
        },
    }
    requirement = {"task_type": "coding", "required_context": 0, "requires_tools": False}
    settings = {
        "allowed_models": None,
        "blocked_models": [],
        "local_first": True,
        "preferred_providers": [],
        "require_tested_providers": False,
    }

    free_model = {
        "id": "example/free-model",
        "name": "Free model",
        "capabilities": ["coding"],
        "context_window": 8192,
        "pricing": {
            "prompt_per_million_usd": 0,
            "completion_per_million_usd": 0,
        },
    }
    selected, reason = evaluate_candidate(provider, free_model, requirement, settings, mode="free")
    assert selected is not None, reason
    assert selected["model"] == "example/free-model"

    paid_model = {
        **free_model,
        "id": "example/paid-model",
        "pricing": {
            "prompt_per_million_usd": 0.15,
            "completion_per_million_usd": 0.60,
        },
    }
    selected, reason = evaluate_candidate(provider, paid_model, requirement, settings, mode="free")
    assert selected is None
    assert "zero-cost" in reason

    unknown_price_model = {**free_model, "pricing": None}
    selected, reason = evaluate_candidate(
        provider, unknown_price_model, requirement, settings, mode="free"
    )
    assert selected is None
    assert "verified zero-cost pricing" in reason


def test_free_mode_does_not_require_paid_opt_in_for_verified_free_tier_model() -> None:
    provider = {
        "id": "groq",
        "name": "Groq",
        "classification": "free_tier",
        "requires_paid_opt_in": True,
        "reasons": [],
        "config": {
            "enabled": True,
            "paid_opt_in": False,
            "last_test_status": "connected",
            "last_latency_ms": 100,
            "priority": 100,
            "default_model": "",
        },
    }
    model = {
        "id": "example/free-model",
        "name": "Free model",
        "capabilities": ["chat"],
        "context_window": 8192,
        "pricing": {
            "prompt_per_million_usd": 0,
            "completion_per_million_usd": 0,
        },
    }
    settings = {
        "allowed_models": None,
        "blocked_models": [],
        "local_first": True,
        "preferred_providers": [],
        "require_tested_providers": False,
    }
    selected, reason = evaluate_candidate(
        provider,
        model,
        {"task_type": "general", "required_context": 0, "requires_tools": False},
        settings,
        mode="free",
    )
    assert selected is not None, reason



def test_paid_model_requires_one_use_approval_bound_to_model_and_pricing(monkeypatch) -> None:
    created = []
    consumed = []
    candidate = {
        "provider_id": "openai",
        "provider_name": "OpenAI",
        "model": "gpt-test-paid",
        "classification": "paid",
        "pricing": {
            "prompt_per_million_usd": 1.25,
            "completion_per_million_usd": 5.0,
        },
    }

    def fake_create(kind, subject_id, *, payload, reason):
        created.append((kind, subject_id, payload, reason))
        return {"id": "approval-paid-1"}

    monkeypatch.setattr(provider_runtime, "create_approval", fake_create)
    monkeypatch.setattr(
        provider_runtime,
        "consume_approval",
        lambda approval_id, kind, subject_id, payload: consumed.append(
            (approval_id, kind, subject_id, payload)
        ),
    )

    with pytest.raises(ProviderError) as required:
        provider_runtime._authorize_paid_candidate(
            candidate,
            approval_id=None,
            subject_id="chat-123",
            task_type="chat",
        )
    assert required.value.code == "paid_approval_required"
    assert len(created) == 1
    assert created[0][0:2] == ("paid_usage", "chat-123")
    assert created[0][2]["provider_id"] == "openai"
    assert created[0][2]["model"] == "gpt-test-paid"
    assert created[0][2]["task_type"] == "chat"
    assert created[0][2]["pricing"] == candidate["pricing"]
    assert consumed == []

    provider_runtime._authorize_paid_candidate(
        candidate,
        approval_id="approval-paid-1",
        subject_id="chat-123",
        task_type="chat",
    )
    assert consumed == [
        (
            "approval-paid-1",
            "paid_usage",
            "chat-123",
            {
                "provider_id": "openai",
                "model": "gpt-test-paid",
                "task_type": "chat",
                "pricing": candidate["pricing"],
            },
        )
    ]


def test_non_paid_zero_cost_candidate_does_not_require_paid_approval(monkeypatch) -> None:
    def unexpected(*args, **kwargs):
        raise AssertionError("Free/local model must not create or consume paid approval.")

    monkeypatch.setattr(provider_runtime, "create_approval", unexpected)
    monkeypatch.setattr(provider_runtime, "consume_approval", unexpected)
    provider_runtime._authorize_paid_candidate(
        {
            "provider_id": "ollama",
            "provider_name": "Ollama",
            "model": "local-model",
            "classification": "local",
            "pricing": {"prompt_per_million_usd": 0, "completion_per_million_usd": 0},
        },
        approval_id=None,
        subject_id="chat-123",
        task_type="chat",
    )


def test_positive_pricing_requires_approval_even_if_classification_is_not_paid(monkeypatch) -> None:
    monkeypatch.setattr(
        provider_runtime,
        "create_approval",
        lambda *args, **kwargs: {"id": "approval-priced"},
    )
    with pytest.raises(ProviderError) as required:
        provider_runtime._authorize_paid_candidate(
            {
                "provider_id": "openrouter",
                "provider_name": "OpenRouter",
                "model": "priced-model",
                "classification": "free_tier",
                "pricing": {"prompt_per_million_usd": 0, "completion_per_million_usd": 0.2},
            },
            approval_id=None,
            subject_id="chat-123",
            task_type="chat",
        )
    assert required.value.code == "paid_approval_required"


def test_gemini_model_discovery_marks_only_verified_free_tier_models() -> None:
    from app.providers.models import gemini_free_tier_pricing

    free_ids = (
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash-lite",
        "gemma-4-31b-it",
        "gemma-4-26b-a4b-it",
    )
    for model_id in free_ids:
        assert gemini_free_tier_pricing(model_id) == {
            "prompt_per_million_usd": 0.0,
            "completion_per_million_usd": 0.0,
        }

    for model_id in (
        "gemini-3.1-pro-preview",
        "gemini-4-argon",
        "gemini-3-pro-image",
        "gemini-omni-1.1-flash",
        "unknown-new-gemini-model",
    ):
        assert gemini_free_tier_pricing(model_id) is None


def test_gemini_free_tier_model_is_eligible_without_paid_opt_in() -> None:
    from app.providers.models import model_record, gemini_free_tier_pricing

    provider = {
        "id": "gemini",
        "name": "Google Gemini",
        "classification": "free_tier",
        "requires_paid_opt_in": True,
        "reasons": [],
        "config": {
            "enabled": True,
            "paid_opt_in": False,
            "last_test_status": "connected",
            "last_latency_ms": 703,
            "priority": 100,
            "default_model": "gemini-3.8-flash",
        },
    }
    model = model_record(
        "gemini-3.8-flash",
        capabilities=["coding"],
        pricing=gemini_free_tier_pricing("gemini-3.8-flash"),
    )
    selected, reason = evaluate_candidate(
        provider,
        model,
        {"task_type": "coding", "required_context": 0, "requires_tools": False},
        {
            "allowed_models": None,
            "blocked_models": [],
            "local_first": True,
            "preferred_providers": [],
            "require_tested_providers": False,
        },
        mode="free",
    )
    assert selected is not None, reason
    assert selected["provider_id"] == "gemini"
    assert selected["model"] == "gemini-3.8-flash"
