"""Native Ollama adapter (local model runtime)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from app.providers.base import (
    BaseAdapter,
    ChatMessage,
    ChatResult,
    build_default_client,
    normalize_usage,
    parse_json_lines_stream,
)
from app.providers.errors import ProviderError
from app.providers.models import coerce_context_window, model_record


class OllamaAdapter(BaseAdapter):
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def list_models(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        response = await self.request(client, "GET", "/api/tags", headers=self._headers())
        payload = self.parse_json(response)
        data = payload.get("models")
        if not isinstance(data, list):
            raise ProviderError("response", "Ollama returned an unexpected model list.")
        models: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if not isinstance(name, str) or not name.strip():
                continue
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            capabilities = item.get("capabilities") if isinstance(item.get("capabilities"), list) else []
            explicit = [str(cap) for cap in capabilities if isinstance(cap, str)]
            models.append(
                model_record(
                    name,
                    name=name,
                    context_window=coerce_context_window(
                        details.get("context_length") or item.get("context_length")
                    ),
                    capabilities=explicit,
                )
            )
        models.sort(key=lambda record: record["id"])
        return models

    def _body(self, model: str, messages: list[ChatMessage], max_tokens: int, temperature: float, stream: bool) -> dict[str, Any]:
        return {
            "model": model,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "stream": stream,
            "options": {"num_predict": max_tokens, "temperature": temperature},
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
        response = await self.request(
            client,
            "POST",
            "/api/chat",
            headers=self._headers(),
            json_body=self._body(model, messages, max_tokens, temperature, False),
        )
        payload = self.parse_json(response)
        if payload.get("error"):
            raise ProviderError("request", self.safe_message(str(payload["error"])))
        message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        text = message.get("content") if isinstance(message.get("content"), str) else ""
        usage = normalize_usage(
            payload.get("prompt_eval_count"),
            payload.get("eval_count"),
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
        chunks: list[str] = []
        prompt_tokens: Any = None
        completion_tokens: Any = None
        async with build_default_client(self.read_timeout) as streaming_client:
            try:
                async with streaming_client.stream(
                    "POST",
                    self.url("/api/chat"),
                    headers=self._headers(),
                    json=self._body(model, messages, max_tokens, temperature, True),
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._http_error(response)
                    async for chunk in parse_json_lines_stream(response.aiter_lines()):
                        if chunk.get("error"):
                            raise ProviderError("request", self.safe_message(str(chunk["error"])))
                        message = chunk.get("message") if isinstance(chunk.get("message"), dict) else {}
                        piece = message.get("content")
                        if isinstance(piece, str) and piece:
                            chunks.append(piece)
                            yield {"type": "delta", "text": piece}
                        if chunk.get("done"):
                            prompt_tokens = chunk.get("prompt_eval_count")
                            completion_tokens = chunk.get("eval_count")
                            if chunk.get("error"):
                                raise ProviderError("request", self.safe_message(str(chunk["error"])))
            except httpx.TimeoutException as exc:
                raise ProviderError("timeout", "Ollama stream timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError("network", f"Could not reach Ollama ({type(exc).__name__}).") from exc
        full_text = "".join(chunks)
        usage = normalize_usage(prompt_tokens, completion_tokens, text=full_text, messages=messages)
        yield {"type": "usage", "usage": usage}
        yield {"type": "done", "model": model, "provider_id": self.spec.id}
