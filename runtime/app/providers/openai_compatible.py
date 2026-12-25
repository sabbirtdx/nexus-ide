"""Loopback-only adapter for LM Studio and llama.cpp OpenAI-compatible APIs."""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

import httpx

from app.providers.ollama import (
    ProviderConfigurationError,
    ProviderRequestError,
    ProviderUnavailableError,
)


def _base_url() -> str:
    raw = os.getenv(
        "NEXUS_OPENAI_COMPAT_URL",
        "http://127.0.0.1:1234/v1",
    ).strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname
        port = parsed.port
        if parsed.scheme != "http" or not host or parsed.username or parsed.password:
            raise ValueError
        if parsed.path.rstrip("/") != "/v1" or parsed.query or parsed.fragment:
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
            "Local OpenAI-compatible endpoint must use HTTP loopback and end in /v1."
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
                raise ProviderRequestError("Local model server returned an invalid response.")
            return body
    except ProviderConfigurationError:
        raise
    except ProviderRequestError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderUnavailableError("Local model server request timed out.") from exc
    except httpx.ConnectError as exc:
        raise ProviderUnavailableError(
            "Cannot connect to the local OpenAI-compatible model server."
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise ProviderRequestError(
            f"Local model server returned HTTP {exc.response.status_code}."
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderRequestError("Local model server returned an invalid response.") from exc


async def get_status() -> dict:
    try:
        body = await _request("/models")
        data = body.get("data", [])
        return {
            "provider": "openai_compatible",
            "status": "connected",
            "model_count": len(data) if isinstance(data, list) else 0,
            "endpoint": _base_url(),
        }
    except ProviderUnavailableError:
        return {
            "provider": "openai_compatible",
            "status": "offline",
            "model_count": 0,
            "endpoint": _base_url(),
        }


async def list_models() -> list[dict]:
    body = await _request("/models")
    data = body.get("data", [])
    if not isinstance(data, list):
        raise ProviderRequestError("Local model server model list is invalid.")
    models = []
    for item in data[:200]:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            models.append({"name": item["id"][:200]})
    return models


async def generate(model: str, prompt: str) -> dict:
    model_name = model.strip()
    normalized_prompt = prompt.strip()
    if not model_name or len(model_name) > 200:
        raise ValueError("A valid model name is required.")
    if not normalized_prompt or len(normalized_prompt) > 20_000:
        raise ValueError("Prompt must contain 1 to 20,000 characters.")
    body = await _request(
        "/chat/completions",
        {
            "model": model_name,
            "messages": [{"role": "user", "content": normalized_prompt}],
            "stream": False,
            "max_tokens": 4096,
        },
    )
    choices = body.get("choices")
    message = choices[0].get("message") if isinstance(choices, list) and choices else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ProviderRequestError("Local model server did not return a valid assistant message.")
    usage = body.get("usage")
    duration = usage.get("total_tokens") if isinstance(usage, dict) else None
    return {
        "provider": "openai_compatible",
        "model": model_name,
        "response": content[:100_000],
        "done": True,
        "total_duration": None,
        "total_tokens": duration if isinstance(duration, int) else None,
    }
