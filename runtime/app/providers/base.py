"""Base HTTP adapter utilities shared by provider implementations."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from app.core.utils import redact_text
from app.providers.errors import ProviderError
from app.providers.http import build_http_client
from app.providers.specs import ProviderSpec

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}

ModelRecord = dict[str, Any]
ChatMessage = dict[str, str]


@dataclass
class ChatResult:
    text: str
    model: str
    provider_id: str
    usage: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "model": self.model,
            "provider_id": self.provider_id,
            "usage": self.usage,
        }


def normalize_usage(
    prompt_tokens: Any,
    completion_tokens: Any,
    *,
    text: str = "",
    messages: list[ChatMessage] | None = None,
) -> dict[str, Any]:
    """Normalize provider usage, estimating only when the provider omits it."""
    from app.core.utils import estimate_tokens

    prompt = int(prompt_tokens) if isinstance(prompt_tokens, (int, float)) else None
    completion = int(completion_tokens) if isinstance(completion_tokens, (int, float)) else None
    estimated = False
    if prompt is None:
        prompt = sum(estimate_tokens(message.get("content", "")) for message in (messages or []))
        estimated = True
    if completion is None:
        completion = estimate_tokens(text)
        estimated = True
    return {
        "prompt_tokens": max(0, prompt),
        "completion_tokens": max(0, completion),
        "total_tokens": max(0, prompt) + max(0, completion),
        "estimated": estimated,
    }


class BaseAdapter:
    spec: ProviderSpec

    def __init__(
        self,
        spec: ProviderSpec,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        max_retries: int = 2,
        read_timeout: float = 90.0,
    ) -> None:
        self.spec = spec
        self.base_url = (base_url or spec.default_base_url).rstrip("/")
        self.api_key = api_key or None
        self.max_retries = max(0, max_retries)
        self.read_timeout = read_timeout

    def url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def safe_message(self, text: str) -> str:
        secrets = [self.api_key] if self.api_key else []
        return redact_text(text[:400], secrets)

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        header = response.headers.get("retry-after")
        if header:
            try:
                return max(0.0, min(float(header), 2.0))
            except ValueError:
                pass
        return min(0.25 * (2**attempt), 2.0)

    def _http_error(self, response: httpx.Response) -> ProviderError:
        status = response.status_code
        detail = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                error = body.get("error")
                if isinstance(error, dict):
                    detail = str(error.get("message") or "")
                elif isinstance(error, str):
                    detail = error
                if not detail:
                    detail = str(body.get("detail") or body.get("message") or "")
            elif isinstance(body, list) and body:
                first = body[0]
                if isinstance(first, dict):
                    error = first.get("error")
                    if isinstance(error, dict):
                        detail = str(error.get("message") or "")
                    else:
                        detail = str(first.get("detail") or first.get("message") or "")
        except ValueError:
            try:
                detail = response.text[:200]
            except Exception:
                detail = ""
        detail = self.safe_message(detail) if detail else response.reason_phrase
        if status in (401, 403):
            return ProviderError("auth", f"{self.spec.name} rejected the credentials (HTTP {status}). {detail}".strip(), status=status)
        if status == 404:
            return ProviderError("not_found", f"{self.spec.name} returned not found (HTTP 404). {detail}".strip(), status=status)
        if status == 429:
            return ProviderError("rate_limit", f"{self.spec.name} rate limit reached (HTTP 429). {detail}".strip(), status=status, retryable=True)
        if status >= 500:
            return ProviderError("server", f"{self.spec.name} server error (HTTP {status}). {detail}".strip(), status=status, retryable=True)
        return ProviderError("request", f"{self.spec.name} rejected the request (HTTP {status}). {detail}".strip(), status=status)

    async def request(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        url = self.url(path)
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                response = await client.request(
                    method, url, headers=headers, params=params, json=json_body
                )
            except httpx.TimeoutException as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                    continue
                raise ProviderError("timeout", f"{self.spec.name} did not respond before the timeout.", retryable=True) from exc
            except httpx.HTTPError as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
                    continue
                raise ProviderError("network", f"Could not reach {self.spec.name} ({type(exc).__name__}).", retryable=True) from exc
            if response.status_code in RETRYABLE_STATUS and attempt + 1 < attempts:
                await asyncio.sleep(self._retry_delay(response, attempt))
                continue
            if response.status_code >= 400:
                raise self._http_error(response)
            return response
        raise ProviderError("network", f"Could not reach {self.spec.name}.")

    def parse_json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("response", f"{self.spec.name} returned a non-JSON response.") from exc
        if not isinstance(payload, dict):
            raise ProviderError("response", f"{self.spec.name} returned an unexpected response shape.")
        return payload

    async def list_models(self, client: httpx.AsyncClient) -> list[ModelRecord]:
        raise NotImplementedError

    async def chat(
        self,
        client: httpx.AsyncClient,
        model: str,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ChatResult:
        raise NotImplementedError

    async def stream_chat(
        self,
        client: httpx.AsyncClient,
        model: str,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> AsyncIterator[dict[str, Any]]:
        result = await self.chat(
            client, model, messages, max_tokens=max_tokens, temperature=temperature
        )
        text = result.text
        step = max(1, len(text) // 8)
        for index in range(0, len(text), step):
            yield {"type": "delta", "text": text[index : index + step]}
        yield {"type": "usage", "usage": result.usage}
        yield {"type": "done", "model": result.model, "provider_id": result.provider_id}
        return
        yield {}  # pragma: no cover


async def iter_sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield joined ``data:`` payloads from a server-sent-events line stream."""
    buffer: list[str] = []
    async for line in lines:
        stripped = line.rstrip("\r\n")
        if not stripped:
            if buffer:
                yield "\n".join(buffer)
                buffer.clear()
            continue
        if stripped.startswith(":"):
            continue
        if stripped.startswith("data:"):
            buffer.append(stripped[5:].lstrip())
    if buffer:
        yield "\n".join(buffer)


def build_default_client(read_seconds: float = 90.0) -> httpx.AsyncClient:
    return build_http_client(read_seconds)


def parse_json_lines_stream(lines: AsyncIterator[str]) -> AsyncIterator[dict[str, Any]]:
    """Yield parsed JSON objects from NDJSON lines, skipping malformed lines."""
    import json as _json

    async def _iterator() -> AsyncIterator[dict[str, Any]]:
        async for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = _json.loads(stripped)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                yield parsed

    return _iterator()


def json_dumps_for_log(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
