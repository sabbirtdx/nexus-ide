"""Deterministic, policy-aware model router."""

from __future__ import annotations

import fnmatch
from typing import Any

from app.core.audit import record_audit
from app.core.utils import json_dumps, json_loads, utc_now
from app.database.connection import get_connection
from app.providers.models import verified_zero_pricing
from app.providers.service import list_providers
from app.usage.service import check_budget

SETTINGS_KEY = "router.settings"

DEFAULT_SETTINGS: dict[str, Any] = {
    "local_first": True,
    "preferred_providers": [],
    "allowed_providers": None,
    "blocked_providers": [],
    "allowed_models": None,
    "blocked_models": [],
    "require_tested_providers": False,
}

TASK_CAPABILITY_WEIGHTS: dict[str, dict[str, int]] = {
    "coding": {"coding": 25},
    "review": {"reasoning": 15, "coding": 15},
    "planning": {"reasoning": 25},
    "architecture": {"reasoning": 25, "coding": 8},
    "research": {"reasoning": 12, "tools": 10},
    "qa": {"reasoning": 12, "coding": 10},
    "security": {"reasoning": 18, "coding": 8},
    "chat": {"fast": 6},
    "general": {},
}

CLASSIFICATION_SCORES = {"local": 50, "free": 40, "free_tier": 20, "unknown": 0, "paid": -10}


class RouterError(Exception):
    """Raised when router configuration input is invalid."""


def get_settings() -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT value_json FROM app_settings WHERE key = ?", (SETTINGS_KEY,)
        ).fetchone()
    stored = json_loads(row["value_json"], {}) if row else {}
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(stored, dict):
        for key in DEFAULT_SETTINGS:
            if key in stored:
                merged[key] = stored[key]
    return merged


def _validate_string_list(value: Any, name: str, *, allow_none: bool) -> list[str] | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise RouterError(f"{name} must be a list of non-empty strings.")
    cleaned = [item.strip() for item in value]
    if len(cleaned) > 200:
        raise RouterError(f"{name} cannot contain more than 200 entries.")
    return cleaned


def update_settings(update: dict[str, Any]) -> dict[str, Any]:
    current = get_settings()
    for key in ("local_first", "require_tested_providers"):
        if key in update and update[key] is not None:
            if not isinstance(update[key], bool):
                raise RouterError(f"{key} must be true or false.")
            current[key] = update[key]
    for key, allow_none in (
        ("preferred_providers", False),
        ("blocked_providers", False),
        ("allowed_providers", True),
        ("allowed_models", True),
        ("blocked_models", False),
    ):
        if key in update:
            current[key] = _validate_string_list(update[key], key, allow_none=allow_none)
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (SETTINGS_KEY, json_dumps(current), utc_now()),
        )
        record_audit(connection, "router.configure", SETTINGS_KEY, "Router settings updated.")
    return current


def _matches_any(value: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(value, pattern) for pattern in patterns)


def _provider_allowed(provider: dict[str, Any], settings: dict[str, Any]) -> tuple[bool, str]:
    provider_id = provider["id"]
    allowed = settings.get("allowed_providers")
    if allowed is not None and provider_id not in allowed:
        return False, "Provider is not in the allowlist."
    if provider_id in settings.get("blocked_providers", []):
        return False, "Provider is blocked."
    return True, ""


def _has_verified_zero_cost_pricing(model: dict[str, Any]) -> bool:
    """Only trust explicit zero input and output prices with full zero-price proof."""
    return verified_zero_pricing(model.get("pricing"))


def _candidate_requires_paid_opt_in(
    provider: dict[str, Any], model: dict[str, Any]
) -> bool:
    """Free-tier gateways are free only when this exact model has verified $0 pricing."""
    if not provider.get("requires_paid_opt_in"):
        return False
    return not (
        provider.get("classification") == "free_tier"
        and _has_verified_zero_cost_pricing(model)
    )


def evaluate_candidate(
    provider: dict[str, Any],
    model: dict[str, Any],
    requirement: dict[str, Any],
    settings: dict[str, Any],
    mode: str = "pro",
) -> tuple[dict[str, Any] | None, str]:
    """Return (scored candidate, rejection reason)."""
    provider_id = provider["id"]
    model_id = model["id"]
    config = provider["config"]

    if not config["enabled"]:
        return None, "Provider is disabled."
    if provider["reasons"] and any("API key" in reason for reason in provider["reasons"]):
        return None, "Provider credentials are missing."

    classification = provider["classification"]
    needs_paid_opt_in = _candidate_requires_paid_opt_in(provider, model)
    if mode == "free":
        if classification == "local":
            pass
        elif classification in {"free", "free_tier"}:
            if not _has_verified_zero_cost_pricing(model):
                return None, "Free mode requires verified zero-cost pricing for this model."
        else:
            return None, "Free mode only allows verified local or free models."
    else:
        if needs_paid_opt_in and not config["paid_opt_in"]:
            return None, "This model has paid or unverified pricing; provider paid usage opt-in is required."
        if needs_paid_opt_in and not requirement.get("manual_selection"):
            return None, "Paid or unverified models require explicit manual provider/model selection; automatic routing stays free-first."
    if settings.get("require_tested_providers") and config["last_test_status"] != "connected":
        return None, "Provider has not passed a connection test."
    allowed_models = settings.get("allowed_models")
    if allowed_models is not None and not _matches_any(model_id, allowed_models):
        return None, "Model is not in the allowlist."
    if _matches_any(model_id, settings.get("blocked_models", [])):
        return None, "Model is blocked."

    task_type = str(requirement.get("task_type") or "general").casefold()
    if task_type not in TASK_CAPABILITY_WEIGHTS:
        task_type = "general"
    required_context = int(requirement.get("required_context") or 0)
    requires_tools = bool(requirement.get("requires_tools"))
    capabilities = set(model.get("capabilities") or [])
    context_window = model.get("context_window")

    if requires_tools and "tools" not in capabilities:
        return None, "Model lacks tool-calling capability."
    if required_context > 0 and isinstance(context_window, int) and context_window < required_context:
        return None, f"Context window {context_window} is smaller than required {required_context}."

    if classification == "free_tier" and _has_verified_zero_cost_pricing(model):
        classification = "free"
    reasons: list[str] = []
    score = float(CLASSIFICATION_SCORES.get(classification, 0))
    reasons.append(f"classification {classification} ({score:+.0f})")

    if not settings.get("local_first", True) and classification == "local":
        score -= 25
        reasons.append("local-first disabled (-25)")

    priority = int(config.get("priority") or 100)
    if priority <= 20:
        bonus = 20 - priority
        score += bonus
        reasons.append(f"provider priority {priority} ({bonus:+.0f})")

    preferred = settings.get("preferred_providers") or []
    if provider_id in preferred:
        bonus = max(0, 30 - preferred.index(provider_id) * 5)
        score += bonus
        reasons.append(f"preferred provider position {preferred.index(provider_id) + 1} ({bonus:+.0f})")

    for capability, weight in TASK_CAPABILITY_WEIGHTS.get(task_type, {}).items():
        if capability in capabilities:
            score += weight
            reasons.append(f"{capability} capability for {task_type} ({weight:+d})")

    if required_context > 0:
        if isinstance(context_window, int):
            if context_window >= required_context * 2:
                score += 15
                reasons.append(f"context {context_window} comfortably covers {required_context} (+15)")
            elif context_window >= required_context:
                score += 10
                reasons.append(f"context {context_window} covers {required_context} (+10)")
        else:
            score -= 5
            reasons.append("context window unknown (-5)")

    last_status = config.get("last_test_status")
    if last_status == "connected":
        score += 8
        reasons.append("provider verified connected (+8)")
    elif last_status == "error":
        score -= 15
        reasons.append("provider last test failed (-15)")

    latency = config.get("last_latency_ms")
    if isinstance(latency, int):
        if latency <= 1500:
            score += 6
            reasons.append(f"latency {latency}ms (+6)")
        elif latency <= 5000:
            score += 3
            reasons.append(f"latency {latency}ms (+3)")
        elif latency > 10000:
            score -= 3
            reasons.append(f"latency {latency}ms (-3)")

    if config.get("default_model") and model_id == config["default_model"]:
        score += 2
        reasons.append("provider default model (+2)")

    return (
        {
            "provider_id": provider_id,
            "provider_name": provider["name"],
            "model": model_id,
            "model_name": model.get("name") or model_id,
            "classification": classification,
            "score": round(score, 2),
            "reasons": reasons,
            "capabilities": sorted(capabilities),
            "context_window": context_window,
            "pricing": model.get("pricing"),
            "requires_paid_opt_in": needs_paid_opt_in,
        },
        "",
    )


def select_model(
    *,
    task_type: str = "general",
    project_id: str | None = None,
    task_id: str | None = None,
    required_context: int = 0,
    requires_tools: bool = False,
    manual_provider: str | None = None,
    manual_model: str | None = None,
    mode: str = "pro",
) -> dict[str, Any]:
    if mode not in {"free", "pro"}:
        raise RouterError("mode must be free or pro.")
    settings = get_settings()
    requirement = {
        "task_type": task_type,
        "project_id": project_id,
        "required_context": required_context,
        "requires_tools": requires_tools,
        "manual_selection": bool(manual_provider and manual_model),
        "mode": mode,
    }
    budget = check_budget(project_id, task_id)
    if not budget["allowed"]:
        return {
            "selected": None,
            "candidates": [],
            "rejected": [{"provider_id": "", "model": "", "reason": budget["reason"]}],
            "budget": budget,
            "manual": bool(manual_provider or manual_model),
            "error": budget["reason"],
            "requirement": requirement,
        }

    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    providers = list_providers()

    for provider in providers:
        provider_ok, provider_reason = _provider_allowed(provider, settings)
        if not provider_ok:
            if manual_provider == provider["id"]:
                rejected.append({"provider_id": provider["id"], "model": manual_model or "", "reason": provider_reason})
            continue
        models = list(provider["config"]["models"])
        if manual_provider == provider["id"] and manual_model:
            if not any(item.get("id") == manual_model for item in models):
                models.insert(0, {"id": manual_model, "name": manual_model, "capabilities": [], "context_window": None})
        for model in models:
            if not isinstance(model, dict) or not isinstance(model.get("id"), str):
                continue
            candidate, reason = evaluate_candidate(provider, model, requirement, settings, mode=mode)
            if candidate is None:
                rejected.append({"provider_id": provider["id"], "model": model["id"], "reason": reason})
            else:
                candidates.append(candidate)

    candidates.sort(key=lambda item: (-item["score"], item["provider_id"], item["model"]))

    if manual_provider or manual_model:
        if not manual_provider or not manual_model:
            return {
                "selected": None,
                "candidates": candidates,
                "rejected": rejected,
                "budget": budget,
                "manual": True,
                "error": "Manual selection requires both provider_id and model.",
                "requirement": requirement,
            }
        match = next(
            (item for item in candidates if item["provider_id"] == manual_provider and item["model"] == manual_model),
            None,
        )
        if match is None:
            reason = next(
                (
                    item["reason"]
                    for item in rejected
                    if item["provider_id"] == manual_provider
                ),
                "Selected provider or model is not configured, allowed, or eligible.",
            )
            return {
                "selected": None,
                "candidates": candidates,
                "rejected": rejected,
                "budget": budget,
                "manual": True,
                "error": reason,
                "requirement": requirement,
            }
        return {
            "selected": match,
            "candidates": candidates,
            "rejected": rejected,
            "budget": budget,
            "manual": True,
            "error": "",
            "requirement": requirement,
        }

    selected = candidates[0] if candidates else None
    error = ""
    if selected is None:
        enabled = [provider for provider in providers if provider["config"]["enabled"]]
        if not enabled:
            error = "No provider is enabled. Configure a local model (Ollama / LM Studio) or an approved hosted provider first."
        else:
            details: list[str] = []
            for provider in enabled:
                provider_id = provider["id"]
                provider_name = provider["name"]
                provider_models = provider["config"].get("models") or []
                provider_rejections = [
                    item["reason"]
                    for item in rejected
                    if item["provider_id"] == provider_id and item.get("reason")
                ]
                if not provider_models:
                    if provider["config"].get("default_model"):
                        details.append(f"{provider_name}: the default model has not been discovered; refresh model discovery.")
                    else:
                        details.append(f"{provider_name}: no models discovered; connect the provider and discover models.")
                elif provider_rejections:
                    counts: dict[str, int] = {}
                    for reason in provider_rejections:
                        counts[reason] = counts.get(reason, 0) + 1
                    reason = max(counts, key=counts.get)
                    details.append(f"{provider_name}: {reason}")
            error = "No eligible model matched the routing policy or capability requirements."
            if details:
                error += " " + " ".join(details[:4])
    return {
        "selected": selected,
        "candidates": candidates[:12],
        "rejected": rejected[:25],
        "budget": budget,
        "manual": False,
        "error": error,
        "requirement": requirement,
    }
