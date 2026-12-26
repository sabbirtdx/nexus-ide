"""Native Anthropic Claude adapter."""

from __future__ import annotations

import json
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
from app.providers.models import model_record

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicAdapter(BaseAdapter):
    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "anthropic-version": ANTHROPIC_VERSION,
        }
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def _require_key(self) -> None:
        if not self.api_key:
            raise ProviderError(
                "missing_credential",
                "Anthropic requires an API key. Add one in AI APIs & Models.",
            )

    async def list_models(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        self._require_key()
        response = await self.request(
            client, "GET", "/v1/models", headers=self._headers(), params={"limit": "100"}
        )
        payload = self.parse_json(response)
        data = payload.get("data")
        if not isinstance(data, list):
            raise ProviderError("response", "Anthropic returned an unexpected model list.")
        models = []
        for item in data:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id")
            if not isinstance(model_id, str) or not model_id:
                continue
            models.append(
                model_record(
                    model_id,
                    name=str(item.get("display_name") or model_id),
                    capabilities=("tools", "vision"),
                )
            )
        models.sort(key=lambda record: record["id"])
        return models

    def _convert_messages(self, messages: list[ChatMessage]) -> tuple[str | None, list[dict[str, str]]]:
        system_parts: list[str] = []
        converted: list[dict[str, str]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content", "")
            if role == "system":
                system_parts.append(content)
                continue
            mapped = "assistant" if role == "assistant" else "user"
            if converted and converted[-1]["role"] == mapped:
                converted[-1]["content"] = f"{converted[-1]['content']}\n\n{content}"
            else:
                converted.append({"role": mapped, "content": content})
        if not converted or converted[0]["role"] != "user":
            converted.insert(0, {"role": "user", "content": "(continue)"})
        return ("\n\n".join(system_parts) if system_parts else None), converted

    def _body(self, model: str, messages: list[ChatMessage], max_tokens: int, temperature: float, stream: bool) -> dict[str, Any]:
        system, converted = self._convert_messages(messages)
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": converted,
            "stream": stream,
        }
        if system:
            body["system"] = system
        return body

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
        response = await self.request(
            client,
            "POST",
            "/v1/messages",
            headers=self._headers(),
            json_body=self._body(model, messages, max_tokens, temperature, False),
        )
        payload = self.parse_json(response)
        content = payload.get("content")
        text_parts: list[str] = []
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    text_parts.append(block["text"])
        text = "".join(text_parts)
        usage_raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        usage = normalize_usage(
            usage_raw.get("input_tokens"),
            usage_raw.get("output_tokens"),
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
        chunks: list[str] = []
        input_tokens: Any = None
        output_tokens: Any = None
        async with build_default_client(self.read_timeout) as streaming_client:
            try:
                async with streaming_client.stream(
                    "POST",
                    self.url("/v1/messages"),
                    headers=self._headers(),
                    json=self._body(model, messages, max_tokens, temperature, True),
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._http_error(response)
                    async for data in iter_sse_data(response.aiter_lines()):
                        try:
                            event = json.loads(data)
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        event_type = event.get("type")
                        if event_type == "error":
                            error = event.get("error") if isinstance(event.get("error"), dict) else {}
                            raise ProviderError("server", self.safe_message(str(error.get("message") or "Anthropic stream error.")))
                        if event_type == "message_start":
                            message = event.get("message") if isinstance(event.get("message"), dict) else {}
                            usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                            input_tokens = usage.get("input_tokens", input_tokens)
                        elif event_type == "content_block_delta":
                            delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
                            piece = delta.get("text")
                            if isinstance(piece, str) and piece:
                                chunks.append(piece)
                                yield {"type": "delta", "text": piece}
                        elif event_type == "message_delta":
                            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
                            output_tokens = usage.get("output_tokens", output_tokens)
            except httpx.TimeoutException as exc:
                raise ProviderError("timeout", "Anthropic stream timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError("network", f"Could not reach Anthropic ({type(exc).__name__}).") from exc
        full_text = "".join(chunks)
        usage = normalize_usage(input_tokens, output_tokens, text=full_text, messages=messages)
        yield {"type": "usage", "usage": usage}
        yield {"type": "done", "model": model, "provider_id": self.spec.id}
