"""AI provider configuration, discovery, and health API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.providers.errors import ProviderError
from app.providers.schemas import ProviderChatTest, ProviderGenerationTest, ProviderUpdate
from app.providers.runtime import complete_with_router
from app.providers.service import (
    ProviderConfigError,
    configure_provider,
    discover_models,
    get_provider,
    list_providers,
    test_generation,
    test_provider,
)

router = APIRouter(prefix="/api/v1/providers", tags=["providers"])


@router.get("")
async def list_provider_configs() -> list[dict[str, Any]]:
    return list_providers()


@router.get("/{provider_id}")
async def get_provider_config(provider_id: str) -> dict[str, Any]:
    try:
        return get_provider(provider_id)
    except ProviderConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{provider_id}")
async def update_provider_config(provider_id: str, payload: ProviderUpdate) -> dict[str, Any]:
    try:
        return configure_provider(provider_id, payload.model_dump(exclude_unset=True))
    except ProviderConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{provider_id}/test")
async def test_provider_connection(provider_id: str) -> dict[str, Any]:
    try:
        return await test_provider(provider_id)
    except ProviderConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc


@router.post("/{provider_id}/test-chat")
async def test_provider_chat(provider_id: str, payload: ProviderChatTest) -> dict[str, Any]:
    try:
        provider = get_provider(provider_id)
        known_models = {item.get("id") for item in provider["config"]["models"] if isinstance(item, dict)}
        if payload.model not in known_models and payload.model != provider["config"]["default_model"]:
            raise HTTPException(status_code=400, detail="Select a discovered model or save it as the provider default first.")
        result = await complete_with_router(
            [{"role": "user", "content": payload.message}],
            task_type="chat",
            manual_provider=provider_id,
            manual_model=payload.model,
            kind="provider_test",
            reference_id=provider_id,
            enforce_paid_approval=False,
        )
        return {
            "ok": True,
            "provider_id": result["provider_id"],
            "model": result["model"],
            "text": result["text"],
            "latency_ms": result["latency_ms"],
            "usage": result["usage"],
        }
    except ProviderConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc


@router.post("/{provider_id}/test-generation")
async def test_provider_generation(
    provider_id: str, payload: ProviderGenerationTest | None = None
) -> dict[str, Any]:
    try:
        return await test_generation(
            provider_id,
            model=payload.model if payload else None,
            approval_id=payload.approval_id if payload else None,
        )
    except ProviderConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc


@router.post("/{provider_id}/discover")
async def discover_provider_models(provider_id: str) -> dict[str, Any]:
    try:
        models = await discover_models(provider_id)
        return {"provider_id": provider_id, "models": models, "count": len(models)}
    except ProviderConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
