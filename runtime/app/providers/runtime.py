"""High-level routed model invocation shared by chat, agents, and workflows."""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

from app.core.settings import get_setting
from app.providers.base import ChatMessage
from app.providers.errors import ProviderError
from app.providers.http import build_http_client
from app.providers.service import build_adapter, mark_call_result
from app.router.service import select_model
from app.usage.service import record_usage


async def complete_with_router(
    messages: list[ChatMessage],
    *,
    task_type: str = "chat",
    project_id: str | None = None,
    task_id: str | None = None,
    required_context: int = 0,
    requires_tools: bool = False,
    manual_provider: str | None = None,
    manual_model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.2,
    kind: str = "chat",
    reference_id: str | None = None,
) -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise ProviderError(
            "global_stop",
            "Global emergency stop is active. Resume execution in Security Center before making model calls.",
        )
    decision = select_model(
        task_type=task_type,
        project_id=project_id,
        task_id=task_id,
        required_context=required_context,
        requires_tools=requires_tools,
        manual_provider=manual_provider,
        manual_model=manual_model,
    )
    selected = decision.get("selected")
    if selected is None:
        raise ProviderError("policy", decision.get("error") or "No eligible AI model is available.")
    adapter = build_adapter(selected["provider_id"])
    started = time.monotonic()
    try:
        async with build_http_client(adapter.read_timeout) as client:
            result = await adapter.chat(
                client,
                selected["model"],
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
    except ProviderError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        mark_call_result(selected["provider_id"], False, latency_ms, exc.message)
        raise
    latency_ms = int((time.monotonic() - started) * 1000)
    mark_call_result(selected["provider_id"], True, latency_ms)
    usage_event = record_usage(
        selected["provider_id"],
        selected["model"],
        result.usage,
        project_id=project_id,
        kind=kind,
        reference_id=reference_id or task_id,
    )
    return {
        "text": result.text,
        "model": result.model,
        "provider_id": result.provider_id,
        "usage": result.usage,
        "usage_event": usage_event,
        "decision": decision,
        "latency_ms": latency_ms,
    }


async def stream_with_router(
    messages: list[ChatMessage],
    *,
    task_type: str = "chat",
    project_id: str | None = None,
    manual_provider: str | None = None,
    manual_model: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.2,
    kind: str = "chat",
    reference_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    if get_setting("system.global_stop", False):
        yield {
            "type": "error",
            "code": "global_stop",
            "message": "Global emergency stop is active. Resume execution in Security Center before making model calls.",
        }
        return
    decision = select_model(
        task_type=task_type,
        project_id=project_id,
        manual_provider=manual_provider,
        manual_model=manual_model,
    )
    selected = decision.get("selected")
    if selected is None:
        yield {
            "type": "error",
            "code": "policy",
            "message": decision.get("error") or "No eligible AI model is available.",
        }
        return
    adapter = build_adapter(selected["provider_id"])
    yield {
        "type": "meta",
        "provider_id": selected["provider_id"],
        "provider_name": selected["provider_name"],
        "model": selected["model"],
        "classification": selected["classification"],
    }
    started = time.monotonic()
    recorded = False
    try:
        async with build_http_client(adapter.read_timeout) as client:
            async for event in adapter.stream_chat(
                client,
                selected["model"],
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
            ):
                if event.get("type") == "usage":
                    usage = event.get("usage") or {}
                    usage_event = record_usage(
                        selected["provider_id"],
                        selected["model"],
                        usage,
                        project_id=project_id,
                        kind=kind,
                        reference_id=reference_id,
                    )
                    recorded = True
                    mark_call_result(selected["provider_id"], True, int((time.monotonic() - started) * 1000))
                    yield {"type": "usage", "usage": usage, "usage_event": usage_event}
                elif event.get("type") == "done":
                    yield {
                        "type": "done",
                        "provider_id": selected["provider_id"],
                        "model": event.get("model") or selected["model"],
                    }
                else:
                    yield event
    except ProviderError as exc:
        mark_call_result(selected["provider_id"], False, int((time.monotonic() - started) * 1000), exc.message)
        yield {"type": "error", "code": exc.code, "message": exc.message}
        return
    except Exception as exc:  # pragma: no cover - defensive; never leak raw error details
        mark_call_result(selected["provider_id"], False, int((time.monotonic() - started) * 1000), type(exc).__name__)
        yield {"type": "error", "code": "internal", "message": "The model stream failed unexpectedly."}
        return
    if not recorded:
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "estimated": True}
        yield {"type": "usage", "usage": usage}
