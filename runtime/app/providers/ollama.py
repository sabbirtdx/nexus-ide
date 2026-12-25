"""Ollama adapter restricted to a loopback HTTP endpoint."""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

import httpx


class ProviderConfigurationError(Exception):
    """Raised when a provider endpoint violates local-only policy."""


class ProviderUnavailableError(Exception):
    """Raised when the local provider cannot be reached."""


class ProviderRequestError(Exception):
    """Raised when the provider rejects or cannot process a request."""


def _base_url() -> str:
    raw = os.getenv("NEXUS_OLLAMA_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname
        port = parsed.port
        if parsed.scheme != "http" or not host or parsed.username or parsed.password:
            raise ValueError
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError
        if host == "localhost":
            pass
        else:
            address = ipaddress.ip_address(host)
            if not address.is_loopback:
                raise ValueError
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
    except ValueError as exc:
        raise ProviderConfigurationError(
            "Ollama endpoint must be an HTTP loopback URL such as http://127.0.0.1:11434."
        ) from exc
    return raw


async def _request(path: str, payload: dict | None = None) -> dict:
    url = f"{_base_url()}{path}"
    timeout = httpx.Timeout(connect=2.0, read=120.0, write=10.0, pool=2.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            if payload is None:
                response = await client.get(url)
            else:
                response = await client.post(url, json=payload)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise ProviderRequestError("Ollama returned an invalid response.")
            return body
    except ProviderConfigurationError:
        raise
    except ProviderRequestError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderUnavailableError("Ollama request timed out.") from exc
    except httpx.ConnectError as exc:
        raise ProviderUnavailableError(
            "Cannot connect to Ollama. Confirm that Ollama is installed and running locally."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise ProviderRequestError(
            f"Ollama returned HTTP {exc.response.status_code}."
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderRequestError("Ollama returned an invalid response.") from exc


async def get_status() -> dict:
    try:
        body = await _request("/api/tags")
        models = body.get("models", [])
        return {
            "provider": "ollama",
            "status": "connected",
            "model_count": len(models) if isinstance(models, list) else 0,
            "endpoint": _base_url(),
        }
    except ProviderUnavailableError:
        return {
            "provider": "ollama",
            "status": "offline",
            "model_count": 0,
            "endpoint": _base_url(),
        }


async def list_models() -> list[dict]:
    body = await _request("/api/tags")
    models = body.get("models", [])
    if not isinstance(models, list):
        raise ProviderRequestError("Ollama model list is invalid.")
    result = []
    for model in models[:200]:
        if isinstance(model, dict) and isinstance(model.get("name"), str):
            result.append({
                "name": model["name"][:200],
                "size": model.get("size") if isinstance(model.get("size"), int) else None,
                "modified_at": model.get("modified_at") if isinstance(model.get("modified_at"), str) else None,
            })
    return result


async def generate(model: str, prompt: str) -> dict:
    model_name = model.strip()
    normalized_prompt = prompt.strip()
    if not model_name or len(model_name) > 200:
        raise ValueError("A valid model name is required.")
    if not normalized_prompt or len(normalized_prompt) > 20_000:
        raise ValueError("Prompt must contain 1 to 20,000 characters.")
    body = await _request(
        "/api/chat",
        {
            "model": model_name,
            "messages": [{"role": "user", "content": normalized_prompt}],
            "stream": False,
            "options": {"num_predict": 4096},
        },
    )
    message = body.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ProviderRequestError("Ollama did not return a valid assistant message.")
    return {
        "provider": "ollama",
        "model": model_name,
        "response": message["content"][:100_000],
        "done": body.get("done") is True,
        "total_duration": body.get("total_duration") if isinstance(body.get("total_duration"), int) else None,
    }
