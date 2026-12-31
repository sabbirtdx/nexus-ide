"""Native Google Gemini adapter."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator
from urllib.parse import quote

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
from app.providers.models import coerce_context_window, gemini_free_tier_pricing, model_record


class GeminiAdapter(BaseAdapter):
    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or "", "Accept": "application/json"}

    def _http_error(self, response: httpx.Response) -> ProviderError:
        if response.status_code == 403:
            try:
                payload = response.json()
                error = payload.get("error") if isinstance(payload, dict) else None
                detail = str(error.get("message") or "") if isinstance(error, dict) else ""
            except ValueError:
                detail = ""
            if "free tier is not available" in detail.casefold():
                return ProviderError(
                    "free_tier_unavailable",
                    "Google Gemini reports that this project is not eligible for Gemini API Free Tier. "
                    "Check the project's tier and model quota in Google AI Studio. NEXUS will not enable billing "
                    "or switch to a paid model automatically.",
                    status=403,
                )
        if response.status_code == 404:
            return ProviderError(
                "model_unavailable",
                "Google Gemini could not find this model. Refresh model discovery and select a currently available model.",
                status=404,
            )
        return super()._http_error(response)

    def _require_key(self) -> None:
        if not self.api_key:
            raise ProviderError(
                "missing_credential",
                "Google Gemini requires an API key. Add one in AI APIs & Models.",
            )

    async def list_models(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        self._require_key()
        response = await self.request(
            client,
            "GET",
            "/v1beta/models",
            params={"pageSize": "1000"},
            headers=self._headers(),
        )
        payload = self.parse_json(response)
        data = payload.get("models")
        if not isinstance(data, list):
            raise ProviderError("response", "Google Gemini returned an unexpected model list.")
        models = []
        for item in data:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str) or not raw_name:
                continue
            model_id = raw_name.removeprefix("models/")
            explicit = ["vision"]
            models.append(
                model_record(
                    model_id,
                    name=str(item.get("displayName") or model_id),
                    context_window=coerce_context_window(item.get("inputTokenLimit")),
                    capabilities=explicit,
                    pricing=gemini_free_tier_pricing(model_id),
                )
            )
        models.sort(key=lambda record: record["id"])
        return models

    def _convert_messages(self, messages: list[ChatMessage]) -> tuple[str | None, list[dict[str, Any]]]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content", "")
            if role == "system":
                system_parts.append(content)
                continue
            mapped_role = "model" if role == "assistant" else "user"
            if contents and contents[-1]["role"] == mapped_role:
                contents[-1]["parts"].append({"text": content})
            else:
                contents.append({"role": mapped_role, "parts": [{"text": content}]})
        if not contents or contents[0]["role"] != "user":
            contents.insert(0, {"role": "user", "parts": [{"text": "(continue)"}]})
        return ("\n\n".join(system_parts) if system_parts else None), contents

    def _body(self, messages: list[ChatMessage], max_tokens: int, temperature: float) -> dict[str, Any]:
        system, contents = self._convert_messages(messages)
        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    def _parse_candidate(self, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        feedback = payload.get("promptFeedback") if isinstance(payload.get("promptFeedback"), dict) else {}
        if feedback.get("blockReason"):
            raise ProviderError("blocked", f"Gemini blocked the prompt ({feedback['blockReason']}).")
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            raise ProviderError("response", "Gemini returned no candidates.")
        candidate = candidates[0]
        content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        text = "".join(
            str(part.get("text", "")) for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
        usage_raw = payload.get("usageMetadata") if isinstance(payload.get("usageMetadata"), dict) else {}
        return text, usage_raw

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
        model_id = model.removeprefix("models/")
        response = await self.request(
            client,
            "POST",
            f"/v1beta/models/{quote(model_id, safe='')}:generateContent",
            headers=self._headers(),
            json_body=self._body(messages, max_tokens, temperature),
        )
        payload = self.parse_json(response)
        text, usage_raw = self._parse_candidate(payload)
        usage = normalize_usage(
            usage_raw.get("promptTokenCount"),
            usage_raw.get("candidatesTokenCount"),
            text=text,
            messages=messages,
        )
        return ChatResult(text=text, model=model, provider_id=self.spec.id, usage=usage)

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
        model_id = model.removeprefix("models/")
        chunks: list[str] = []
        prompt_tokens: Any = None
        completion_tokens: Any = None
        async with build_default_client(self.read_timeout) as streaming_client:
            try:
                async with streaming_client.stream(
                    "POST",
                    self.url(f"/v1beta/models/{quote(model_id, safe='')}:streamGenerateContent"),
                    params={"alt": "sse"},
                    headers={**self._headers(), "Accept": "text/event-stream", "Content-Type": "application/json"},
                    json=self._body(messages, max_tokens, temperature),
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
                        text, usage_raw = self._parse_candidate(event)
                        if text:
                            chunks.append(text)
                            yield {"type": "delta", "text": text}
                        prompt_tokens = usage_raw.get("promptTokenCount", prompt_tokens)
                        completion_tokens = usage_raw.get("candidatesTokenCount", completion_tokens)
            except httpx.TimeoutException as exc:
                raise ProviderError("timeout", "Gemini stream timed out.") from exc
            except httpx.HTTPError as exc:
                raise ProviderError("network", f"Could not reach Google Gemini ({type(exc).__name__}).") from exc
        full_text = "".join(chunks)
        usage = normalize_usage(prompt_tokens, completion_tokens, text=full_text, messages=messages)
        yield {"type": "usage", "usage": usage}
        yield {"type": "done", "model": model, "provider_id": self.spec.id}
