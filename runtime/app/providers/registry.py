"""Unified discovery and deterministic local-first model routing."""

from __future__ import annotations

import asyncio
from typing import Any

from app.providers import ollama, openai_compatible
from app.providers.ollama import (
    ProviderConfigurationError,
    ProviderRequestError,
    ProviderUnavailableError,
)

PROVIDERS = {
    "ollama": {
        "label": "Ollama",
        "adapter": ollama,
        "priority": 0,
    },
    "openai_compatible": {
        "label": "LM Studio / llama.cpp",
        "adapter": openai_compatible,
        "priority": 1,
    },
}


async def _discover_provider(provider_id: str, config: dict[str, Any]) -> dict[str, Any]:
    adapter = config["adapter"]
    try:
        status = await adapter.get_status()
        if status["status"] != "connected":
            return {
                "id": provider_id,
                "label": config["label"],
                "status": "offline",
                "endpoint": status["endpoint"],
                "model_count": 0,
                "models": [],
            }
        models = await adapter.list_models()
        return {
            "id": provider_id,
            "label": config["label"],
            "status": "connected",
            "endpoint": status["endpoint"],
            "model_count": len(models),
            "models": [
                {
                    "id": f"{provider_id}:{model['name']}",
                    "provider": provider_id,
                    "name": model["name"],
                    "size": model.get("size"),
                }
                for model in models
            ],
        }
    except ProviderConfigurationError:
        return {
            "id": provider_id,
            "label": config["label"],
            "status": "misconfigured",
            "endpoint": None,
            "model_count": 0,
            "models": [],
        }
    except ProviderUnavailableError:
        return {
            "id": provider_id,
            "label": config["label"],
            "status": "offline",
            "endpoint": None,
            "model_count": 0,
            "models": [],
        }
    except ProviderRequestError:
        return {
            "id": provider_id,
            "label": config["label"],
            "status": "error",
            "endpoint": None,
            "model_count": 0,
            "models": [],
        }


async def discover_local_catalog() -> dict[str, Any]:
    """Discover installed models without contacting any hosted provider."""
    results = await asyncio.gather(
        *(
            _discover_provider(provider_id, config)
            for provider_id, config in PROVIDERS.items()
        )
    )
    providers = results
    models = [model for provider in providers for model in provider["models"]]
    return {
        "policy": "local_only",
        "providers": providers,
        "models": models,
        "model_count": len(models),
    }


async def route_local_model(
    *,
    task_type: str,
    preferred_provider: str | None = None,
    model_name: str | None = None,
) -> dict[str, Any]:
    """Select an installed local model; never falls back to hosted inference."""
    catalog = await discover_local_catalog()
    candidates = catalog["models"]

    if preferred_provider is not None:
        candidates = [
            model for model in candidates if model["provider"] == preferred_provider
        ]
        if not candidates:
            raise LookupError(
                f"No installed local models are available from '{preferred_provider}'."
            )

    if model_name is not None:
        candidates = [
            model for model in candidates if model["name"] == model_name
        ]
        if not candidates:
            raise LookupError(
                "The requested model is not installed on the selected local provider."
            )

    if not candidates:
        raise LookupError(
            "No local models are available. Start a supported local provider and install a model."
        )

    candidates.sort(
        key=lambda model: (
            PROVIDERS[model["provider"]]["priority"],
            model["name"].casefold(),
        )
    )
    selected = candidates[0]
    provider_record = next(
        provider for provider in catalog["providers"]
        if provider["id"] == selected["provider"]
    )
    return {
        "policy": "local_only",
        "task_type": task_type,
        "provider": selected["provider"],
        "provider_label": provider_record["label"],
        "model": selected["name"],
        "endpoint": provider_record["endpoint"],
        "execution_scope": "local_device",
        "reason": (
            "Selected from installed local models using deterministic provider priority. "
            "Task-specific capability scoring is not available yet."
        ),
        "hosted_fallback": False,
    }
