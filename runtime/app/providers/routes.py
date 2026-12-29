"""AI provider configuration, discovery, and health API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.providers.errors import ProviderError
from app.providers.schemas import ProviderUpdate
from app.providers.service import (
    ProviderConfigError,
    configure_provider,
    discover_models,
    get_provider,
    list_providers,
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


@router.post("/{provider_id}/discover")
async def discover_provider_models(provider_id: str) -> dict[str, Any]:
    try:
        models = await discover_models(provider_id)
        return {"provider_id": provider_id, "models": models, "count": len(models)}
    except ProviderConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
