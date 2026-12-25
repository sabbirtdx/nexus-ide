"""Local OpenAI-compatible provider endpoints."""

from fastapi import APIRouter, HTTPException

from app.providers import openai_compatible as provider
from app.providers.ollama import (
    ProviderConfigurationError,
    ProviderRequestError,
    ProviderUnavailableError,
)
from app.providers.schemas import OllamaChatRequest

router = APIRouter(
    prefix="/api/v1/providers/openai-compatible",
    tags=["AI providers"],
)


def _provider_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProviderConfigurationError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ProviderUnavailableError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/status")
async def provider_status() -> dict:
    try:
        return await provider.get_status()
    except ProviderConfigurationError as exc:
        raise _provider_error(exc) from exc


@router.get("/models")
async def provider_models() -> dict:
    try:
        return {
            "provider": "openai_compatible",
            "models": await provider.list_models(),
        }
    except (ProviderConfigurationError, ProviderUnavailableError, ProviderRequestError) as exc:
        raise _provider_error(exc) from exc


@router.post("/chat")
async def provider_chat(payload: OllamaChatRequest) -> dict:
    try:
        return await provider.generate(payload.model, payload.prompt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ProviderConfigurationError, ProviderUnavailableError, ProviderRequestError) as exc:
        raise _provider_error(exc) from exc
