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
    automatic_after_opt_in = client.post("/api/v1/router/select", json={"task_type": "general"})
    assert automatic_after_opt_in.json()["selected"] is None
    assert any(
        "explicit manual provider/model selection" in item["reason"].lower()
        for item in automatic_after_opt_in.json()["rejected"]
    )

    manual_allowed = client.post(
        "/api/v1/router/select",
        json={"manual_provider": "openai_compatible", "manual_model": "remote-model"},
    )
    selected = manual_allowed.json()["selected"]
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


def test_provider_generation_test_runs_minimal_chat_and_records_result(client: TestClient) -> None:
    configure_mock_provider(client)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, json=openai_chat_response("OK"))

    set_transport_override(httpx.MockTransport(handler))
    tested = client.post("/api/v1/providers/openai_compatible/test-generation", json={})
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["ok"] is True
    assert body["status"] == "connected"
    assert body["model"] == "mock-model"
    assert body["reply"] == "OK"

    listed = client.get("/api/v1/providers/openai_compatible").json()
    generation = listed["config"]["last_generation"]
    assert generation["status"] == "connected"
    assert generation["model"] == "mock-model"
    assert listed["config"]["last_test_status"] == "connected"


def test_provider_generation_test_reports_sanitized_failure(client: TestClient) -> None:
    configure_mock_provider(client)

    async def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid test key sk-secret-should-not-leak"}})

    set_transport_override(httpx.MockTransport(failing))
    tested = client.post("/api/v1/providers/openai_compatible/test-generation", json={})
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["ok"] is False
    assert body["status"] == "error"
    assert "sk-secret-should-not-leak" not in body["error"]
    listed = client.get("/api/v1/providers/openai_compatible").json()
    assert listed["config"]["last_generation"]["status"] == "error"
    assert "sk-secret-should-not-leak" not in listed["config"]["last_generation"]["error"]


def test_provider_generation_test_requires_paid_approval_for_hosted_model(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/openai",
        json={
            "enabled": True,
            "default_model": "gpt-test",
            "api_key": "sk-test-paid-provider",
            "paid_opt_in": True,
        },
    )
    assert configured.status_code == 200, configured.text

    called = []

    async def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200, json=openai_chat_response("OK", model="gpt-test"))

    set_transport_override(httpx.MockTransport(handler))
    blocked = client.post("/api/v1/providers/openai/test-generation", json={})
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["ok"] is False
    assert body["status"] == "approval_required"
    assert body["code"] == "paid_approval_required"
    assert called == []
    approval_id = body["approval_id"]
    pending = client.get(f"/api/v1/approvals/{approval_id}")
    assert pending.status_code == 200, pending.text
    assert pending.json()["kind"] == "paid_usage"
    assert pending.json()["subject_id"] == "provider-test:openai:gpt-test"
    assert pending.json()["status"] == "pending"
    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"approved": True, "note": "approved provider generation test"},
    )
    assert decided.status_code == 200, decided.text
    approved = client.post(
        "/api/v1/providers/openai/test-generation",
        json={"approval_id": approval_id},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["ok"] is True
    assert len(called) == 1


def test_provider_generation_test_requires_paid_opt_in_before_approval(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/openai",
        json={
            "enabled": True,
            "default_model": "gpt-test",
            "api_key": "sk-test-paid-provider",
        },
    )
    assert configured.status_code == 200, configured.text
    called = []

    async def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200, json=openai_chat_response("OK", model="gpt-test"))

    set_transport_override(httpx.MockTransport(handler))
    blocked = client.post("/api/v1/providers/openai/test-generation", json={})
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["ok"] is False
    assert body["status"] == "error"
    assert body["code"] == "paid_opt_in_required"
    assert called == []


def test_provider_generation_test_rejects_unknown_model(client: TestClient) -> None:
    configure_mock_provider(client)
    rejected = client.post(
        "/api/v1/providers/openai_compatible/test-generation",
        json={"model": "not-discovered"},
    )
    assert rejected.status_code == 400
    assert "Select a discovered model" in rejected.json()["detail"]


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
            "all_listed_prices_zero": True,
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
            "all_listed_prices_zero": True,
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


def test_openrouter_pricing_parser_rejects_missing_negative_and_nonzero_extra_fees() -> None:
    from app.providers.openai_compatible import _parse_model_pricing

    assert _parse_model_pricing({"prompt": "0", "completion": "0"}) == {
        "prompt_per_million_usd": 0.0,
        "completion_per_million_usd": 0.0,
        "all_listed_prices_zero": True,
    }
    assert _parse_model_pricing({"prompt": "0.000001", "completion": "0.000002"}) == {
        "prompt_per_million_usd": 1.0,
        "completion_per_million_usd": 2.0,
        "all_listed_prices_zero": False,
    }
    assert _parse_model_pricing({"prompt": "-1", "completion": "-1"}) is None
    assert _parse_model_pricing({"prompt": "0"}) is None
    assert _parse_model_pricing({"prompt": "0", "completion": "0", "request": "0.01"}) is None
    assert _parse_model_pricing({"prompt": "0", "completion": "0", "unknown_fee": "free"}) is None
    assert _parse_model_pricing({"prompt": "0", "completion": "0", "discount": "0"}) == {
        "prompt_per_million_usd": 0.0,
        "completion_per_million_usd": 0.0,
        "all_listed_prices_zero": True,
    }
    tiny = _parse_model_pricing({"prompt": "0.00000000000000000001", "completion": "0"})
    assert tiny is not None
    assert tiny["prompt_per_million_usd"] > 0
    assert tiny["all_listed_prices_zero"] is False
    underflow = _parse_model_pricing({"prompt": "1e-400", "completion": "0"})
    assert underflow is None


def test_gemini_model_discovery_marks_only_verified_free_tier_models() -> None:
    from app.providers.models import gemini_free_tier_pricing

    free_ids = (
        "gemini-helium",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemma-4-26b-a4b-it",
        "gemma-4-31b-it",
    )
    for model_id in free_ids:
        assert gemini_free_tier_pricing(model_id) == {
            "prompt_per_million_usd": 0.0,
            "completion_per_million_usd": 0.0,
            "all_listed_prices_zero": True,
        }

    for model_id in (
        "gemini-2.5-flash",
        "gemini-2.5-flash-preview-09-2025",
        "gemini-3.5-flash",
        "gemini-4-helium",
        "gemini-3.1-pro-preview",
        "gemini-4-argon",
        "gemini-3-pro-image",
        "gemini-omni-1.1-flash",
        "unknown-new-gemini-model",
    ):
        assert gemini_free_tier_pricing(model_id) is None

    from app.providers.models import refresh_model_pricing

    refreshed = refresh_model_pricing(
        "gemini",
        [
            {"id": "gemini-3.8-flash", "pricing": None},
            {"id": "gemini-2.5-flash", "pricing": {"prompt_per_million_usd": 0, "completion_per_million_usd": 0}},
        ],
    )
    assert refreshed[0]["pricing"] == {
        "prompt_per_million_usd": 0.0,
        "completion_per_million_usd": 0.0,
        "all_listed_prices_zero": True,
    }
    assert refreshed[1]["pricing"] is None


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


def test_unverified_and_negative_hosted_pricing_requires_paid_approval(monkeypatch) -> None:
    created = []

    def fake_create(kind, subject_id, *, payload, reason):
        created.append((kind, subject_id, payload, reason))
        return {"id": "approval-unpriced"}

    monkeypatch.setattr(provider_runtime, "create_approval", fake_create)
    for pricing in (
        None,
        {"prompt_per_million_usd": -1, "completion_per_million_usd": 0},
        {"prompt_per_million_usd": 0},
    ):
        with pytest.raises(ProviderError) as required:
            provider_runtime._authorize_paid_candidate(
                {
                    "provider_id": "openrouter",
                    "provider_name": "OpenRouter",
                    "model": "unpriced-model",
                    "classification": "free_tier",
                    "pricing": pricing,
                },
                approval_id=None,
                subject_id="chat-123",
                task_type="chat",
            )
        assert required.value.code == "paid_approval_required"
    assert len(created) == 3
    assert "unpriced" in created[0][3].lower() or "unknown" in created[0][3].lower()


def test_verified_free_hosted_model_does_not_require_paid_approval(monkeypatch) -> None:
    def unexpected(*args, **kwargs):
        raise AssertionError("Verified zero-cost model must not request paid approval.")

    monkeypatch.setattr(provider_runtime, "create_approval", unexpected)
    monkeypatch.setattr(provider_runtime, "consume_approval", unexpected)
    provider_runtime._authorize_paid_candidate(
        {
            "provider_id": "openrouter",
            "provider_name": "OpenRouter",
            "model": "free-model",
            "classification": "free_tier",
            "pricing": {
                "prompt_per_million_usd": 0,
                "completion_per_million_usd": 0,
                "all_listed_prices_zero": True,
            },
        },
        approval_id=None,
        subject_id="chat-123",
        task_type="chat",
    )


def test_free_tier_provider_routes_only_verified_zero_price_models_automatically(
    client: TestClient,
) -> None:
    configured = client.put(
        "/api/v1/providers/openrouter",
        json={
            "enabled": True,
            "default_model": "vendor/free-model:free",
            "api_key": "sk-openrouter-test-secret",
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/models")
        assert request.headers.get("authorization") == "Bearer sk-openrouter-test-secret"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "vendor/free-model:free",
                        "name": "Verified free model",
                        "context_length": 8192,
                        "pricing": {"prompt": "0", "completion": "0"},
                    },
                    {
                        "id": "vendor/paid-model",
                        "name": "Paid model",
                        "context_length": 8192,
                        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
                    },
                    {
                        "id": "openrouter/auto",
                        "name": "Dynamic router",
                        "context_length": 8192,
                        "pricing": {"prompt": "-1", "completion": "-1"},
                    },
                    {
                        "id": "vendor/missing-price",
                        "name": "Incomplete pricing",
                        "context_length": 8192,
                        "pricing": {"completion": "0"},
                    },
                    {
                        "id": "vendor/request-fee",
                        "name": "Request fee model",
                        "context_length": 8192,
                        "pricing": {"prompt": "0", "completion": "0", "request": "0.01"},
                    },
                    {
                        "id": "vendor/tiny-paid",
                        "name": "Tiny positive token price",
                        "context_length": 8192,
                        "pricing": {"prompt": "0.00000000000000000001", "completion": "0"},
                    },
                ]
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/openrouter/discover")
    assert discovered.status_code == 200, discovered.text
    assert discovered.json()["count"] == 6

    selection = client.post("/api/v1/router/select", json={"task_type": "chat"})
    assert selection.status_code == 200, selection.text
    selected = selection.json()["selected"]
    assert selected["provider_id"] == "openrouter"
    assert selected["model"] == "vendor/free-model:free"
    assert selected["classification"] == "free"
    assert selected["requires_paid_opt_in"] is False
    rejected = {(item["model"], item["reason"]) for item in selection.json()["rejected"]}
    assert any(model == "vendor/paid-model" and "paid usage opt-in" in reason for model, reason in rejected)
    assert any(model == "openrouter/auto" and "paid usage opt-in" in reason for model, reason in rejected)
    assert any(model == "vendor/missing-price" and "paid usage opt-in" in reason for model, reason in rejected)
    assert any(model == "vendor/request-fee" and "paid usage opt-in" in reason for model, reason in rejected)
    assert any(model == "vendor/tiny-paid" and "paid usage opt-in" in reason for model, reason in rejected)

    manual_paid = client.post(
        "/api/v1/router/select",
        json={"manual_provider": "openrouter", "manual_model": "vendor/paid-model"},
    )
    assert manual_paid.json()["selected"] is None

    opted_in = client.put("/api/v1/providers/openrouter", json={"paid_opt_in": True})
    assert opted_in.status_code == 200, opted_in.text
    automatic_after_opt_in = client.post("/api/v1/router/select", json={"task_type": "chat"})
    assert automatic_after_opt_in.json()["selected"]["model"] == "vendor/free-model:free"

    manual_paid_after_opt_in = client.post(
        "/api/v1/router/select",
        json={"manual_provider": "openrouter", "manual_model": "vendor/paid-model"},
    )
    assert manual_paid_after_opt_in.json()["selected"]["model"] == "vendor/paid-model"
    assert manual_paid_after_opt_in.json()["selected"]["requires_paid_opt_in"] is True


def test_gemini_api_key_uses_header_and_chat_generation_is_verified_separately(
    client: TestClient,
) -> None:
    api_key = "AIzaSyGeminiHeaderTestSecret"
    configured = client.put(
        "/api/v1/providers/gemini",
        json={
            "enabled": True,
            "default_model": "gemini-3.8-flash",
            "api_key": api_key,
            "paid_opt_in": True,
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("key") is None
        assert request.headers.get("x-goog-api-key") == api_key
        if request.method == "GET":
            assert request.url.path.endswith("/v1beta/models")
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-3.8-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "inputTokenLimit": 1000000,
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ]
                },
            )
        assert request.method == "POST"
        if request.url.path.endswith(":streamGenerateContent"):
            return httpx.Response(
                200,
                content=(
                    b'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"Gemini stream verified."}]}}],'
                    b'"usageMetadata":{"promptTokenCount":4,"candidatesTokenCount":3}}\n\n'
                ),
                headers={"content-type": "text/event-stream"},
            )
        assert request.url.path.endswith(":generateContent")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "Gemini response verified."}]}}
                ],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 3},
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    tested = client.post("/api/v1/providers/gemini/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert tested.json()["model_count"] == 1

    chat_probe = client.post(
        "/api/v1/providers/gemini/test-chat",
        json={"model": "gemini-3.8-flash", "message": "Reply with a short confirmation."},
    )
    assert chat_probe.status_code == 200, chat_probe.text
    assert chat_probe.json()["ok"] is True
    assert chat_probe.json()["text"] == "Gemini response verified."

    chat = client.post("/api/v1/chats", json={"title": "Gemini header test"})
    assert chat.status_code == 201, chat.text
    sent = client.post(
        f"/api/v1/chats/{chat.json()['id']}/messages",
        json={
            "content": "Reply with a short confirmation.",
            "provider_id": "gemini",
            "model": "gemini-3.8-flash",
        },
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["assistant_message"]["content"] == "Gemini response verified."

    stream_chat = client.post("/api/v1/chats", json={"title": "Gemini streaming test"})
    assert stream_chat.status_code == 201, stream_chat.text
    streamed = client.post(
        f"/api/v1/chats/{stream_chat.json()['id']}/messages/stream",
        json={
            "content": "Stream a short confirmation.",
            "provider_id": "gemini",
            "model": "gemini-3.8-flash",
        },
    )
    assert streamed.status_code == 200, streamed.text
    assert "Gemini stream verified." in streamed.text


def test_gemini_free_tier_denial_is_clear_and_never_falls_back_to_paid(
    client: TestClient,
) -> None:
    configured = client.put(
        "/api/v1/providers/gemini",
        json={
            "enabled": True,
            "default_model": "gemini-3.8-flash",
            "api_key": "AIzaSyGeminiFreeTierDenied",
            "paid_opt_in": True,
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "AIzaSyGeminiFreeTierDenied"
        assert request.url.params.get("key") is None
        return httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": "The Gemini API free tier is not available for this project. Set up billing.",
                    "status": "PERMISSION_DENIED",
                }
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    probe = client.post(
        "/api/v1/providers/gemini/test-chat",
        json={"model": "gemini-3.8-flash", "message": "Test the generation endpoint."},
    )
    assert probe.status_code == 502
    assert "not eligible for Gemini API Free Tier" in probe.json()["detail"]
    assert "will not enable billing" in probe.json()["detail"]

    chat = client.post("/api/v1/chats", json={"title": "Gemini free-tier denial"})
    sent = client.post(
        f"/api/v1/chats/{chat.json()['id']}/messages",
        json={
            "content": "Test free-tier eligibility.",
            "provider_id": "gemini",
            "model": "gemini-3.8-flash",
        },
    )
    assert sent.status_code == 502
    assert "not eligible for Gemini API Free Tier" in sent.json()["detail"]
    assert "will not enable billing" in sent.json()["detail"]
    assert "AIzaSyGeminiFreeTierDenied" not in sent.text


def test_anthropic_provider_discovery_and_generation(client: TestClient) -> None:
    api_key = "sk-ant-provider-test-secret"
    configured = client.put(
        "/api/v1/providers/anthropic",
        json={
            "enabled": True,
            "default_model": "claude-test-model",
            "api_key": api_key,
            "paid_opt_in": True,
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-api-key") == api_key
        assert request.headers.get("anthropic-version") == "2023-06-01"
        if request.method == "GET":
            assert request.url.path.endswith("/v1/models")
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-test-model", "display_name": "Claude Test"}]},
            )
        assert request.method == "POST"
        assert request.url.path.endswith("/v1/messages")
        body = __import__("json").loads(request.content.decode("utf-8"))
        assert body["model"] == "claude-test-model"
        return httpx.Response(
            200,
            json={
                "model": "claude-test-model",
                "content": [{"type": "text", "text": "Anthropic connection verified."}],
                "usage": {"input_tokens": 5, "output_tokens": 4},
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/anthropic/discover")
    assert discovered.status_code == 200, discovered.text
    assert discovered.json()["models"][0]["id"] == "claude-test-model"

    probe = client.post(
        "/api/v1/providers/anthropic/test-chat",
        json={"model": "claude-test-model"},
    )
    assert probe.status_code == 200, probe.text
    assert probe.json()["text"] == "Anthropic connection verified."


def test_ollama_provider_discovery_and_generation(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/ollama",
        json={
            "enabled": True,
            "base_url": "http://127.0.0.1:11435",
            "default_model": "llama-test:latest",
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path.endswith("/api/tags")
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "llama-test:latest",
                            "details": {"family": "llama", "parameter_size": "3B"},
                        }
                    ]
                },
            )
        assert request.method == "POST"
        assert request.url.path.endswith("/api/chat")
        body = __import__("json").loads(request.content.decode("utf-8"))
        assert body["model"] == "llama-test:latest"
        return httpx.Response(
            200,
            json={
                "model": "llama-test:latest",
                "message": {"role": "assistant", "content": "Ollama connection verified."},
                "prompt_eval_count": 6,
                "eval_count": 4,
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/ollama/discover")
    assert discovered.status_code == 200, discovered.text
    assert discovered.json()["models"][0]["id"] == "llama-test:latest"

    probe = client.post(
        "/api/v1/providers/ollama/test-chat",
        json={"model": "llama-test:latest"},
    )
    assert probe.status_code == 200, probe.text
    assert probe.json()["text"] == "Ollama connection verified."


def test_openai_deepseek_and_groq_provider_adapters(client: TestClient) -> None:
    provider_keys = {
        "openai": "sk-openai-provider-test",
        "deepseek": "sk-deepseek-provider-test",
        "groq": "gsk-groq-provider-test",
    }
    for provider_id, api_key in provider_keys.items():
        configured = client.put(
            f"/api/v1/providers/{provider_id}",
            json={
                "enabled": True,
                "default_model": "provider-test-model",
                "api_key": api_key,
                "paid_opt_in": True,
            },
        )
        assert configured.status_code == 200, configured.text

        async def handler(request: httpx.Request, expected_key: str = api_key) -> httpx.Response:
            assert request.headers.get("authorization") == f"Bearer {expected_key}"
            if request.method == "GET":
                assert request.url.path.endswith("/models")
                return httpx.Response(200, json=openai_models_response("provider-test-model"))
            assert request.url.path.endswith("/chat/completions")
            return httpx.Response(
                200,
                json=openai_chat_response("Hosted provider connection verified.", model="provider-test-model"),
            )

        set_transport_override(httpx.MockTransport(handler))
        discovered = client.post(f"/api/v1/providers/{provider_id}/discover")
        assert discovered.status_code == 200, f"{provider_id}: {discovered.text}"
        assert discovered.json()["models"][0]["id"] == "provider-test-model"

        probe = client.post(
            f"/api/v1/providers/{provider_id}/test-chat",
            json={"model": "provider-test-model"},
        )
        assert probe.status_code == 200, f"{provider_id}: {probe.text}"
        assert probe.json()["text"] == "Hosted provider connection verified."


def test_lm_studio_local_provider_adapter(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/lm_studio",
        json={
            "enabled": True,
            "base_url": "http://127.0.0.1:1234/v1",
            "default_model": "lm-studio-test-model",
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") is None
        if request.method == "GET":
            assert request.url.path.endswith("/v1/models")
            return httpx.Response(200, json=openai_models_response("lm-studio-test-model"))
        assert request.url.path.endswith("/v1/chat/completions")
        return httpx.Response(
            200,
            json=openai_chat_response("LM Studio connection verified.", model="lm-studio-test-model"),
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/lm_studio/discover")
    assert discovered.status_code == 200, discovered.text
    probe = client.post(
        "/api/v1/providers/lm_studio/test-chat",
        json={"model": "lm-studio-test-model"},
    )
    assert probe.status_code == 200, probe.text
    assert probe.json()["text"] == "LM Studio connection verified."


def test_openrouter_provider_chat_generation(client: TestClient) -> None:
    api_key = "sk-or-provider-test-secret"
    configured = client.put(
        "/api/v1/providers/openrouter",
        json={
            "enabled": True,
            "default_model": "vendor/free-chat-model",
            "api_key": api_key,
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == f"Bearer {api_key}"
        assert request.headers.get("http-referer") == "http://127.0.0.1:5173"
        assert request.headers.get("x-title") == "NEXUS IDE"
        if request.method == "GET":
            assert request.url.path.endswith("/models")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "vendor/free-chat-model",
                            "name": "Free chat model",
                            "pricing": {"prompt": "0", "completion": "0"},
                        }
                    ]
                },
            )
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(
            200,
            json=openai_chat_response("OpenRouter chat connection verified.", model="vendor/free-chat-model"),
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/openrouter/discover")
    assert discovered.status_code == 200, discovered.text
    probe = client.post(
        "/api/v1/providers/openrouter/test-chat",
        json={"model": "vendor/free-chat-model"},
    )
    assert probe.status_code == 200, probe.text
    assert probe.json()["text"] == "OpenRouter chat connection verified."


def test_router_error_explains_gemini_free_tier_pricing_gate(client: TestClient) -> None:
    configured = client.put(
        "/api/v1/providers/gemini",
        json={
            "enabled": True,
            "default_model": "gemini-2.5-flash",
            "api_key": "AIzaSyGeminiRouterDiagnostic",
        },
    )
    assert configured.status_code == 200, configured.text

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-2.5-flash",
                        "displayName": "Gemini 2.5 Flash",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            },
        )

    set_transport_override(httpx.MockTransport(handler))
    discovered = client.post("/api/v1/providers/gemini/discover")
    assert discovered.status_code == 200, discovered.text

    selection = client.post("/api/v1/router/select", json={"task_type": "chat"})
    assert selection.status_code == 200, selection.text
    body = selection.json()
    assert body["selected"] is None
    assert "Google Gemini" in body["error"]
    assert "unverified pricing" in body["error"]
    assert "paid usage opt-in" in body["error"]
