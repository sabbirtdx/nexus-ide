"""Model metadata helpers."""

from __future__ import annotations

import math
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


# Explicit Gemini Developer API models whose standard text input/output are listed
# as free of charge on Google's Free Tier pricing table, verified 2026-12-30 from
# https://ai.google.dev/gemini-api/docs/pricing. Deprecated, preview-only beyond
# the listed IDs, image, audio, live, and newly added models stay unclassified
# until their current pricing row is verified. Free-tier usage remains subject
# to Google's quotas, account/region eligibility, and data-use terms.
GEMINI_FREE_TIER_MODEL_IDS = frozenset({
    "gemini-helium",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-2.5-flash-lite",
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
})


def gemini_free_tier_pricing(model_id: str) -> dict[str, float | bool] | None:
    """Return zero pricing only for explicitly verified Gemini free-tier models."""
    normalized = model_id.removeprefix("models/").casefold()
    if normalized not in GEMINI_FREE_TIER_MODEL_IDS:
        return None
    return {
        "prompt_per_million_usd": 0.0,
        "completion_per_million_usd": 0.0,
        "all_listed_prices_zero": True,
    }


def refresh_model_pricing(provider_id: str, models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply current verified pricing metadata to previously stored models."""
    if provider_id != "gemini":
        return models
    refreshed: list[dict[str, Any]] = []
    for record in models:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            continue
        updated = dict(record)
        updated["pricing"] = gemini_free_tier_pricing(updated["id"])
        refreshed.append(updated)
    return refreshed


def verified_zero_pricing(pricing: Any) -> bool:
    """True only when both token prices are zero and every listed price is proven zero."""
    if not isinstance(pricing, dict):
        return False
    for key in ("prompt_per_million_usd", "completion_per_million_usd"):
        value = pricing.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if not math.isfinite(value) or value != 0:
            return False
    return pricing.get("all_listed_prices_zero") is True


def requires_paid_approval(classification: Any, pricing: Any) -> bool:
    """Fail closed: only local models or verified-zero hosted models are free."""
    if classification == "local":
        return False
    if classification in {"free", "free_tier"}:
        return not verified_zero_pricing(pricing)
    return True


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
