"""OpenAI-compatible adapter (OpenAI, OpenRouter, DeepSeek, Groq, LM Studio, custom)."""

from __future__ import annotations

import json
import math
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator

import httpx

from app.providers.base import (
    BaseAdapter,
    ChatMessage,
    ChatResult,
    build_default_client,
    iter_sse_data,
    normalize_usage,
)
from app.providers.errors import ProviderError
from app.providers.models import coerce_context_window, infer_capabilities, model_record

STREAM_USAGE_PROVIDERS = {"openai", "openrouter", "groq", "deepseek"}


def _exact_price(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not parsed.is_finite() or parsed < 0:
        return None
    return parsed


def _parse_model_pricing(raw_pricing: Any) -> dict[str, float | bool] | None:
    """Parse per-token pricing without treating missing/negative/tiny values as free."""
    if not isinstance(raw_pricing, dict):
        return None
    exact = {key: _exact_price(value) for key, value in raw_pricing.items()}
    if any(value is None for value in exact.values()):
        return None
    prompt_price = exact.get("prompt")
    completion_price = exact.get("completion")
    if prompt_price is None or completion_price is None:
        return None
    all_listed_prices_zero = all(value == 0 for value in exact.values())
    if prompt_price == 0 and completion_price == 0 and not all_listed_prices_zero:
        return None
    per_million_prompt = prompt_price * Decimal(1_000_000)
    per_million_completion = completion_price * Decimal(1_000_000)
    prompt_per_million = float(per_million_prompt)
    completion_per_million = float(per_million_completion)
    if not math.isfinite(prompt_per_million) or not math.isfinite(completion_per_million):
        return None
    if (per_million_prompt > 0 and prompt_per_million == 0) or (
        per_million_completion > 0 and completion_per_million == 0
    ):
        return None
    return {
        "prompt_per_million_usd": prompt_per_million,
        "completion_per_million_usd": completion_per_million,
        "all_listed_prices_zero": all_listed_prices_zero,
    }


class OpenAICompatibleAdapter(BaseAdapter):
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.spec.id == "openrouter":
            headers["HTTP-Referer"] = "http://127.0.0.1:5173"
            headers["X-Title"] = "NEXUS IDE"
        return headers

    def _require_key(self) -> None:
        if self.spec.requires_api_key and not self.api_key:
            raise ProviderError(
                "missing_credential",
                f"{self.spec.name} requires an API key. Add one in AI APIs & Models.",
            )

    async def list_models(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        self._require_key()
        response = await self.request(client, "GET", "/models", headers=self._headers())
        payload = self.parse_json(response)
        data = payload.get("data")
        if not isinstance(data, list):
            raise ProviderError("response", f"{self.spec.name} returned an unexpected model list.")
        models: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id") or item.get("name")
            if not isinstance(model_id, str) or not model_id.strip():
                continue
            explicit: list[str] = []
            supported = item.get("supported_parameters")
            if isinstance(supported, list):
                if "tools" in supported:
                    explicit.append("tools")
                if "reasoning" in supported or "include_reasoning" in supported:
                    explicit.append("reasoning")
            architecture = item.get("architecture")
            if isinstance(architecture, dict):
                modalities = architecture.get("input_modalities")
                if isinstance(modalities, list) and "image" in modalities:
                    explicit.append("vision")
            pricing = _parse_model_pricing(item.get("pricing"))
            if pricing is None:
                if isinstance(item.get("pricing"), dict):
                    explicit.append("unknown-pricing")
            elif pricing["prompt_per_million_usd"] > 0 or pricing["completion_per_million_usd"] > 0:
                explicit.append("paid")
            models.append(
                model_record(
                    model_id,
                    name=str(item.get("name") or model_id),
                    context_window=coerce_context_window(
                        item.get("context_length") or item.get("context_window")
                    ),
                    capabilities=explicit,
                    pricing=pricing,
                )
            )
        models.sort(key=lambda record: record["id"])
        return models

    def _message_payload(self, messages: list[ChatMessage], max_tokens: int, temperature: float) -> dict[str, Any]:
        return {
            "model": "",
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

    async def chat(
        self,
        client: httpx.AsyncClient,
        model: str,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ChatResult:
        self._require_key()
        body = self._message_payload(messages, max_tokens, temperature)
        body["model"] = model
        response = await self.request(
            client, "POST", "/chat/completions", headers=self._headers(), json_body=body
        )
        payload = self.parse_json(response)
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderError("response", f"{self.spec.name} returned no completion choices.")
        message = choices[0].get("message") or {}
        content = message.get("content") if isinstance(message, dict) else ""
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        text = content if isinstance(content, str) else ("" if content is None else str(content))
        raw_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        usage = normalize_usage(
            raw_usage.get("prompt_tokens"),
            raw_usage.get("completion_tokens"),
            text=text,
            messages=messages,
        )
        return ChatResult(text=text, model=str(payload.get("model") or model), provider_id=self.spec.id, usage=usage)

    async def stream_chat(
        self,
        client: httpx.AsyncClient,
        model: str,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> AsyncIterator[dict[str, Any]]:
        self._require_key()
        body = self._message_payload(messages, max_tokens, temperature)
        body["model"] = model
        body["stream"] = True
        if self.spec.id in STREAM_USAGE_PROVIDERS:
            body["stream_options"] = {"include_usage": True}

        usage_raw: dict[str, Any] = {}
        chunks: list[str] = []
        async with build_default_client(self.read_timeout) as streaming_client:
            try:
                async with streaming_client.stream(
                    "POST", self.url("/chat/completions"), headers=self._headers(), json=body
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._http_error(response)
                    async for data in iter_sse_data(response.aiter_lines()):
                        if data.strip() == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        if not isinstance(chunk, dict):
                            continue
                        if isinstance(chunk.get("error"), (dict, str)):
                            error = chunk["error"]
                            message = error.get("message") if isinstance(error, dict) else str(error)
                            raise ProviderError("server", self.safe_message(str(message or "Provider stream error.")))
                        if isinstance(chunk.get("usage"), dict):
                            usage_raw = chunk["usage"]
                        choices = chunk.get("choices")
                        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                            delta = choices[0].get("delta") or {}
                            piece = delta.get("content") if isinstance(delta, dict) else None
                            if isinstance(piece, list):
                                piece = "".join(
                                    str(part.get("text", "")) for part in piece if isinstance(part, dict)
                                )
                            if isinstance(piece, str) and piece:
                                chunks.append(piece)
                                yield {"type": "delta", "text": piece}
            except httpx.TimeoutException as exc:
                raise ProviderError("timeout", f"{self.spec.name} stream timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError("network", f"Could not reach {self.spec.name} ({type(exc).__name__}).") from exc

        full_text = "".join(chunks)
        usage = normalize_usage(
            usage_raw.get("prompt_tokens"),
            usage_raw.get("completion_tokens"),
            text=full_text,
            messages=messages,
        )
        yield {"type": "usage", "usage": usage}
        yield {"type": "done", "model": model, "provider_id": self.spec.id}
