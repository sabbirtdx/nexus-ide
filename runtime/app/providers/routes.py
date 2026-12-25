"""Local Ollama provider endpoints."""

from fastapi import APIRouter, HTTPException

from app.providers import ollama
from app.providers.ollama import (
    ProviderConfigurationError,
    ProviderRequestError,
    ProviderUnavailableError,
)
from app.providers.schemas import OllamaChatRequest, OllamaChatResponse, OllamaModelsResponse

router = APIRouter(prefix="/api/v1/providers/ollama", tags=["AI providers"])


def _provider_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProviderConfigurationError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ProviderUnavailableError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


@router.get("/status")
async def ollama_status() -> dict:
    try:
        return await ollama.get_status()
    except ProviderConfigurationError as exc:
        raise _provider_error(exc) from exc


@router.get("/models", response_model=OllamaModelsResponse)
async def ollama_models() -> dict:
    try:
        return {"provider": "ollama", "models": await ollama.list_models()}
    except (ProviderConfigurationError, ProviderUnavailableError, ProviderRequestError) as exc:
        raise _provider_error(exc) from exc


@router.post("/chat", response_model=OllamaChatResponse)
async def ollama_chat(payload: OllamaChatRequest) -> dict:
    try:
        return await ollama.generate(payload.model, payload.prompt)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ProviderConfigurationError, ProviderUnavailableError, ProviderRequestError) as exc:
        raise _provider_error(exc) from exc
