"""Model metadata helpers."""

from __future__ import annotations

from typing import Any, Iterable

CODING_HINTS = (
    "coder",
    "codex",
    "code",
    "devstral",
    "codestral",
    "deepseek-v3",
    "deepseek-chat",
    "qwen3",
    "claude",
    "gpt-4.1",
    "gpt-5",
    "sonnet",
    "opus",
)
REASONING_HINTS = (
    "reason",
    "thinking",
    "deepseek-r1",
    "deepseek-reasoner",
    "qwq",
    "o1",
    "o3",
    "o4",
    "r1",
    "magistral",
    "gpt-5",
)
VISION_HINTS = ("vision", "-vl", "llava", "pixtral", "gpt-4o", "gemini", "claude", "qwen2.5-vl")
FAST_HINTS = ("mini", "flash", "haiku", "turbo", "instant", "fast", "small", "tiny", "1b", "3b", "7b", "8b")


def infer_capabilities(model_id: str, explicit: Iterable[str] = ()) -> list[str]:
    lowered = model_id.casefold()
    capabilities = {"chat"}
    for capability in explicit:
        if isinstance(capability, str) and capability.strip():
            capabilities.add(capability.strip().casefold())
    if any(hint in lowered for hint in CODING_HINTS):
        capabilities.add("coding")
    if any(hint in lowered for hint in REASONING_HINTS):
        capabilities.add("reasoning")
    if any(hint in lowered for hint in VISION_HINTS):
        capabilities.add("vision")
    if any(hint in lowered for hint in FAST_HINTS):
        capabilities.add("fast")
    return sorted(capabilities)


def model_record(
    model_id: str,
    *,
    name: str | None = None,
    context_window: int | None = None,
    capabilities: Iterable[str] = (),
    pricing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": model_id,
        "name": name or model_id,
        "context_window": context_window,
        "capabilities": infer_capabilities(model_id, capabilities),
        "pricing": pricing,
    }
    return record


def coerce_context_window(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None
