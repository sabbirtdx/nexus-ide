"""Provider configuration, discovery, health checks, and adapter construction."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

from app.auth.principal import can_view_secret_metadata
from app.core.audit import record_audit
from app.core.netguard import UnsafeUrlError, host_is_local as _host_is_local, validate_http_url
from app.core.settings import get_setting
from app.core.utils import json_dumps, json_loads, redact_text, truncate, utc_now
from app.core.vault import (
    VaultError,
    delete_credential,
    get_credential,
    has_credential,
    store_credential,
)
from app.database.connection import get_connection
from app.providers.anthropic_adapter import AnthropicAdapter
from app.providers.base import BaseAdapter
from app.providers.errors import ProviderError
from app.providers.gemini_adapter import GeminiAdapter
from app.providers.http import build_http_client
from app.providers.models import (
    gemini_free_tier_pricing,
    model_record,
    refresh_model_pricing,
    requires_paid_approval,
)
from app.usage.service import record_usage
from app.providers.ollama import OllamaAdapter
from app.providers.openai_compatible import OpenAICompatibleAdapter
from app.providers.specs import (
    PAID_OPT_IN_CLASSIFICATIONS,
    PROVIDER_ORDER,
    PROVIDER_SPECS,
    ProviderSpec,
)

class ProviderConfigError(Exception):
    """Raised for invalid provider configuration input."""


def _empty_config(spec: ProviderSpec) -> dict[str, Any]:
    return {
        "provider_id": spec.id,
        "enabled": 0,
        "base_url": "",
        "default_model": "",
        "paid_opt_in": 0,
        "priority": 100,
        "models": [],
        "models_discovered_at": None,
        "last_test_status": "not_tested",
        "last_test_at": None,
        "last_latency_ms": None,
        "last_error": "",
        "extra": {},
        "updated_at": None,
    }


def _load_config(provider_id: str) -> dict[str, Any]:
    spec = PROVIDER_SPECS[provider_id]
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM provider_configs WHERE provider_id = ?", (provider_id,)
        ).fetchone()
    if row is None:
        return _empty_config(spec)
    stored_models = json_loads(row["models_json"], [])
    if not isinstance(stored_models, list):
        stored_models = []
    return {
        "provider_id": row["provider_id"],
        "enabled": int(row["enabled"]),
        "base_url": row["base_url"],
        "default_model": row["default_model"],
        "paid_opt_in": int(row["paid_opt_in"]),
        "priority": int(row["priority"]),
        "models": refresh_model_pricing(spec.id, stored_models),
        "models_discovered_at": row["models_discovered_at"],
        "last_test_status": row["last_test_status"],
        "last_test_at": row["last_test_at"],
        "last_latency_ms": row["last_latency_ms"],
        "last_error": row["last_error"],
        "extra": json_loads(row["extra_json"], {}),
        "updated_at": row["updated_at"],
    }


def validate_base_url(url: str) -> str:
    """Validate a configured provider endpoint against SSRF and transport rules."""
    try:
        return validate_http_url(url, purpose="Base URL")
    except UnsafeUrlError as exc:
        raise ProviderConfigError(str(exc)) from exc


def _effective_base_url(spec: ProviderSpec, config: dict[str, Any]) -> str:
    return (config["base_url"] or spec.default_base_url).rstrip("/")


def effective_classification(spec: ProviderSpec, config: dict[str, Any]) -> str:
    if spec.id == "openai_compatible":
        base = _effective_base_url(spec, config)
        host = (urlparse(base).hostname or "").casefold()
        if _host_is_local(host):
            return "local"
        return "unknown"
    return spec.classification


def requires_paid_opt_in(spec: ProviderSpec, config: dict[str, Any]) -> bool:
    classification = effective_classification(spec, config)
    if classification == "local":
        return False
    return classification in PAID_OPT_IN_CLASSIFICATIONS


def _public_provider(
    spec: ProviderSpec,
    config: dict[str, Any],
    credential_hint: str | None,
    *,
    expose_key_hint: bool = True,
) -> dict[str, Any]:
    classification = effective_classification(spec, config)
    base_url = _effective_base_url(spec, config)
    has_key = credential_hint is not None
    requires_key = spec.requires_api_key
    if spec.id == "openai_compatible":
        requires_key = not _host_is_local((urlparse(base_url).hostname or "").casefold())
    needs_opt_in = requires_paid_opt_in(spec, config)
    reasons: list[str] = []
    if not config["enabled"]:
        reasons.append("Provider is disabled.")
    if requires_key and not has_key:
        reasons.append("API key is not configured.")
    # Paid consent is evaluated per model by the router. A provider can be ready
    # while its paid/unknown models remain unavailable to automatic routing.
    if not config["models"] and not config["default_model"]:
        reasons.append("No model discovered or selected yet.")
    models = list(config["models"])
    if config["default_model"] and not any(m.get("id") == config["default_model"] for m in models):
        models.insert(0, model_record(config["default_model"]))
    models = refresh_model_pricing(spec.id, models)
    return {
        "id": spec.id,
        "name": spec.name,
        "description": spec.description,
        "docs_url": spec.docs_url,
        "adapter": spec.adapter,
        "classification": classification,
        "base_classification": spec.classification,
        "requires_api_key": requires_key,
        "requires_paid_opt_in": needs_opt_in,
        "has_api_key": has_key,
        "key_hint": (credential_hint or "") if expose_key_hint else "",
        "configured": not reasons,
        "reasons": reasons,
        "config": {
            "enabled": bool(config["enabled"]),
            "base_url": config["base_url"],
            "effective_base_url": base_url,
            "fixed_base_url": spec.fixed_base_url,
            "default_model": config["default_model"],
            "paid_opt_in": bool(config["paid_opt_in"]),
            "priority": config["priority"],
            "models": models,
            "models_discovered_at": config["models_discovered_at"],
            "last_test_status": config["last_test_status"],
            "last_test_at": config["last_test_at"],
            "last_latency_ms": config["last_latency_ms"],
            "last_error": config["last_error"],
            "last_generation": config["extra"].get("last_generation")
            if isinstance(config["extra"], dict)
            else None,
            "updated_at": config["updated_at"],
        },
    }


def list_providers() -> list[dict[str, Any]]:
    with get_connection() as connection:
        hints = {
            row["name"]: row["key_hint"]
            for row in connection.execute(
                "SELECT name, key_hint FROM credentials WHERE kind = 'provider'"
            ).fetchall()
        }
    expose_hints = can_view_secret_metadata()
    providers = []
    for provider_id in PROVIDER_ORDER:
        spec = PROVIDER_SPECS[provider_id]
        config = _load_config(provider_id)
        providers.append(
            _public_provider(spec, config, hints.get(provider_id), expose_key_hint=expose_hints)
        )
    return providers


def get_provider(provider_id: str) -> dict[str, Any]:
    if provider_id not in PROVIDER_SPECS:
        raise ProviderConfigError(f"Unknown provider: {provider_id}")
    spec = PROVIDER_SPECS[provider_id]
    config = _load_config(provider_id)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT key_hint FROM credentials WHERE kind = 'provider' AND name = ?",
            (provider_id,),
        ).fetchone()
    return _public_provider(
        spec,
        config,
        row["key_hint"] if row else None,
        expose_key_hint=can_view_secret_metadata(),
    )


def configure_provider(provider_id: str, update: dict[str, Any]) -> dict[str, Any]:
    if provider_id not in PROVIDER_SPECS:
        raise ProviderConfigError(f"Unknown provider: {provider_id}")
    spec = PROVIDER_SPECS[provider_id]
    config = _load_config(provider_id)
    reset_models = False

    if "base_url" in update and update["base_url"] is not None:
        raw_base = str(update["base_url"]).strip()
        if spec.fixed_base_url:
            if raw_base and raw_base.rstrip("/") != spec.default_base_url:
                raise ProviderConfigError(
                    f"{spec.name} uses a fixed endpoint. Use the custom OpenAI-compatible provider for other servers."
                )
            config["base_url"] = ""
        else:
            if raw_base and raw_base.rstrip("/") != _effective_base_url(spec, config):
                reset_models = True
            config["base_url"] = validate_base_url(raw_base) if raw_base else ""

    if "default_model" in update and update["default_model"] is not None:
        model = str(update["default_model"]).strip()
        if len(model) > 200:
            raise ProviderConfigError("Model name must be at most 200 characters.")
        config["default_model"] = model

    if "priority" in update and update["priority"] is not None:
        try:
            priority = int(update["priority"])
        except (TypeError, ValueError) as exc:
            raise ProviderConfigError("Priority must be an integer.") from exc
        if not 1 <= priority <= 1000:
            raise ProviderConfigError("Priority must be between 1 and 1000.")
        config["priority"] = priority

    if "paid_opt_in" in update and update["paid_opt_in"] is not None:
        config["paid_opt_in"] = 1 if update["paid_opt_in"] else 0

    if "enabled" in update and update["enabled"] is not None:
        config["enabled"] = 1 if update["enabled"] else 0

    base = _effective_base_url(spec, config)
    host = (urlparse(base).hostname or "").casefold()
    needs_key = spec.requires_api_key or (
        spec.id == "openai_compatible" and not _host_is_local(host)
    )
    clear_api_key = bool(update.get("clear_api_key"))
    has_key_after_update = (
        False
        if clear_api_key
        else bool(update.get("api_key")) or has_credential(provider_id, "provider")
    )
    if config["enabled"] and needs_key and not has_key_after_update:
        raise ProviderConfigError(
            f"{spec.name} needs an API key before it can be enabled. Save the key with this request."
        )

    # Apply credential changes only after all configuration validation succeeds.
    api_key_touched = False
    if clear_api_key:
        delete_credential(provider_id, "provider")
        api_key_touched = True
    elif update.get("api_key"):
        raw_key = str(update["api_key"]).strip()
        if len(raw_key) > 1000:
            raise ProviderConfigError("API key is too long.")
        try:
            store_credential(provider_id, "provider", raw_key)
        except VaultError as exc:
            raise ProviderConfigError(str(exc)) from exc
        api_key_touched = True

    if reset_models:
        config["models"] = []
        config["models_discovered_at"] = None
        config["last_test_status"] = "not_tested"
        config["last_test_at"] = None
        config["last_latency_ms"] = None
        config["last_error"] = ""

    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO provider_configs (
                provider_id, enabled, base_url, default_model, paid_opt_in, priority,
                models_json, models_discovered_at, last_test_status, last_test_at,
                last_latency_ms, last_error, extra_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider_id) DO UPDATE SET
                enabled = excluded.enabled,
                base_url = excluded.base_url,
                default_model = excluded.default_model,
                paid_opt_in = excluded.paid_opt_in,
                priority = excluded.priority,
                models_json = excluded.models_json,
                models_discovered_at = excluded.models_discovered_at,
                last_test_status = excluded.last_test_status,
                last_test_at = excluded.last_test_at,
                last_latency_ms = excluded.last_latency_ms,
                last_error = excluded.last_error,
                extra_json = excluded.extra_json,
                updated_at = excluded.updated_at
            """,
            (
                provider_id,
                config["enabled"],
                config["base_url"],
                config["default_model"],
                config["paid_opt_in"],
                config["priority"],
                json_dumps(config["models"]),
                config["models_discovered_at"],
                config["last_test_status"],
                config["last_test_at"],
                config["last_latency_ms"],
                config["last_error"],
                json_dumps(config["extra"]),
                now,
            ),
        )
        record_audit(
            connection,
            "provider.configure",
            provider_id,
            (
                f"enabled={bool(config['enabled'])} paid_opt_in={bool(config['paid_opt_in'])} "
                f"api_key_changed={api_key_touched} base_url={_effective_base_url(spec, config)}"
            ),
        )
    return get_provider(provider_id)


def build_adapter(provider_id: str) -> BaseAdapter:
    if provider_id not in PROVIDER_SPECS:
        raise ProviderError("config", f"Unknown provider: {provider_id}")
    spec = PROVIDER_SPECS[provider_id]
    config = _load_config(provider_id)
    try:
        api_key = get_credential(provider_id, "provider")
    except VaultError as exc:
        raise ProviderError("config", "The stored provider key could not be decrypted.") from exc
    base_url = _effective_base_url(spec, config)
    adapter_class: type[BaseAdapter]
    if spec.adapter == "ollama":
        adapter_class = OllamaAdapter
    elif spec.adapter == "anthropic":
        adapter_class = AnthropicAdapter
    elif spec.adapter == "gemini":
        adapter_class = GeminiAdapter
    else:
        adapter_class = OpenAICompatibleAdapter
    return adapter_class(spec, base_url=base_url, api_key=api_key)


def _record_test_result(
    provider_id: str,
    *,
    status: str,
    latency_ms: int | None,
    error: str = "",
    models: list[dict[str, Any]] | None = None,
) -> None:
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO provider_configs (provider_id, updated_at) VALUES (?, ?)",
            (provider_id, now),
        )
        if models is not None:
            connection.execute(
                """
                UPDATE provider_configs
                SET last_test_status = ?, last_test_at = ?, last_latency_ms = ?, last_error = ?,
                    models_json = ?, models_discovered_at = ?, updated_at = ?
                WHERE provider_id = ?
                """,
                (status, now, latency_ms, error, json_dumps(models), now, now, provider_id),
            )
        else:
            connection.execute(
                """
                UPDATE provider_configs
                SET last_test_status = ?, last_test_at = ?, last_latency_ms = ?, last_error = ?, updated_at = ?
                WHERE provider_id = ?
                """,
                (status, now, latency_ms, error, now, provider_id),
            )


async def test_provider(provider_id: str) -> dict[str, Any]:
    adapter = build_adapter(provider_id)
    started = time.monotonic()
    try:
        async with build_http_client(adapter.read_timeout) as client:
            models = await adapter.list_models(client)
    except ProviderError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        error = redact_text(exc.message)
        _record_test_result(provider_id, status="error", latency_ms=latency_ms, error=error)
        return {
            "ok": False,
            "status": "error",
            "code": exc.code,
            "error": error,
            "latency_ms": latency_ms,
            "model_count": 0,
            "models": [],
        }
    latency_ms = int((time.monotonic() - started) * 1000)
    _record_test_result(provider_id, status="connected", latency_ms=latency_ms, models=models)
    with get_connection() as connection:
        record_audit(connection, "provider.test", provider_id, f"connected · {len(models)} models")
    return {
        "ok": True,
        "status": "connected",
        "error": "",
        "latency_ms": latency_ms,
        "model_count": len(models),
        "models": models,
    }


def _record_generation_result(
    provider_id: str,
    *,
    ok: bool,
    latency_ms: int,
    model: str,
    error: str = "",
    source: str = "provider_test",
) -> None:
    now = utc_now()
    status = "connected" if ok else "error"
    clean_error = redact_text(error) if error else ""
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO provider_configs (provider_id, updated_at) VALUES (?, ?)",
            (provider_id, now),
        )
        row = connection.execute(
            "SELECT extra_json FROM provider_configs WHERE provider_id = ?", (provider_id,)
        ).fetchone()
        extra = json_loads(row["extra_json"], {}) if row is not None else {}
        if not isinstance(extra, dict):
            extra = {}
        extra["last_generation"] = {
            "status": status,
            "model": model,
            "latency_ms": latency_ms,
            "error": clean_error,
            "source": source,
            "tested_at": now,
        }
        connection.execute(
            """
            UPDATE provider_configs
            SET last_test_status = ?, last_test_at = ?, last_latency_ms = ?, last_error = ?,
                extra_json = ?, updated_at = ?
            WHERE provider_id = ?
            """,
            (status, now, latency_ms, clean_error, json_dumps(extra), now, provider_id),
        )


async def test_generation(
    provider_id: str,
    *,
    model: str | None = None,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """Run a minimal chat completion through the configured provider adapter."""
    if provider_id not in PROVIDER_SPECS:
        raise ProviderConfigError(f"Unknown provider: {provider_id}")
    if get_setting("system.global_stop", False):
        return {
            "ok": False,
            "status": "blocked",
            "code": "global_stop",
            "error": "Global emergency stop is active. Resume execution in Security Center before testing generation.",
            "latency_ms": 0,
            "model": "",
            "reply": "",
        }
    config = _load_config(provider_id)
    public = get_provider(provider_id)
    chosen = (model if model is not None else config["default_model"] or "").strip()
    if not chosen:
        raise ProviderConfigError("Set a default model or specify a model for the generation test.")
    if len(chosen) > 200:
        raise ProviderConfigError("Model name must be at most 200 characters.")

    models = public["config"]["models"]
    known_models = {
        item.get("id") for item in models if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if chosen not in known_models and chosen != config["default_model"]:
        raise ProviderConfigError(
            "Select a discovered model or save it as the provider default first."
        )
    record = next(
        (item for item in models if isinstance(item, dict) and item.get("id") == chosen),
        None,
    )
    pricing = record.get("pricing") if record is not None else None
    if provider_id == "gemini" and pricing is None:
        pricing = gemini_free_tier_pricing(chosen)
    candidate = {
        "provider_id": provider_id,
        "provider_name": public["name"],
        "model": chosen,
        "classification": public["classification"],
        "pricing": pricing,
    }
    if requires_paid_approval(public["classification"], pricing) and not public["config"]["paid_opt_in"]:
        return {
            "ok": False,
            "status": "error",
            "code": "paid_opt_in_required",
            "error": "Paid usage opt-in is required for this provider before running a paid generation test.",
            "latency_ms": 0,
            "model": chosen,
            "reply": "",
        }
    if requires_paid_approval(public["classification"], pricing):
        from app.providers.runtime import _authorize_paid_candidate

        try:
            _authorize_paid_candidate(
                candidate,
                approval_id=approval_id,
                subject_id=f"provider-test:{provider_id}:{chosen}",
                task_type="provider_test",
            )
        except ProviderError as exc:
            result: dict[str, Any] = {
                "ok": False,
                "status": "approval_required"
                if exc.code == "paid_approval_required"
                else "error",
                "code": exc.code,
                "error": redact_text(exc.message),
                "latency_ms": 0,
                "model": chosen,
                "reply": "",
            }
            if exc.approval_id:
                result["approval_id"] = exc.approval_id
            return result

    started = time.monotonic()
    try:
        adapter = build_adapter(provider_id)
        async with build_http_client(adapter.read_timeout) as client:
            result = await adapter.chat(
                client,
                chosen,
                [{"role": "user", "content": "Reply with exactly OK."}],
                max_tokens=8,
                temperature=0.0,
            )
    except ProviderError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        error = redact_text(exc.message)
        _record_generation_result(
            provider_id, ok=False, latency_ms=latency_ms, model=chosen, error=error
        )
        return {
            "ok": False,
            "status": "error",
            "code": exc.code,
            "error": error,
            "latency_ms": latency_ms,
            "model": chosen,
            "reply": "",
        }

    latency_ms = int((time.monotonic() - started) * 1000)
    _record_generation_result(
        provider_id, ok=True, latency_ms=latency_ms, model=chosen
    )
    usage_event = record_usage(
        provider_id,
        chosen,
        result.usage,
        kind="provider_test",
        reference_id=f"provider-test:{provider_id}:{chosen}",
    )
    with get_connection() as connection:
        record_audit(
            connection,
            "provider.generation_test",
            provider_id,
            f"connected · {chosen} · {latency_ms} ms",
        )
    return {
        "ok": True,
        "status": "connected",
        "error": "",
        "latency_ms": latency_ms,
        "model": chosen,
        "reply": truncate(redact_text(result.text), 500),
        "usage": result.usage,
        "usage_event": usage_event,
    }


async def discover_models(provider_id: str) -> list[dict[str, Any]]:
    adapter = build_adapter(provider_id)
    started = time.monotonic()
    try:
        async with build_http_client(adapter.read_timeout) as client:
            models = await adapter.list_models(client)
    except ProviderError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        error = redact_text(exc.message)
        _record_test_result(provider_id, status="error", latency_ms=latency_ms, error=error)
        raise
    latency_ms = int((time.monotonic() - started) * 1000)
    _record_test_result(provider_id, status="connected", latency_ms=latency_ms, models=models)
    return models


def mark_call_result(
    provider_id: str,
    ok: bool,
    latency_ms: int | None = None,
    error: str = "",
    *,
    model: str = "",
) -> None:
    try:
        if model:
            _record_generation_result(
                provider_id,
                ok=ok,
                latency_ms=latency_ms or 0,
                model=model,
                error=error,
                source="chat",
            )
            return
        _record_test_result(
            provider_id,
            status="connected" if ok else "error",
            latency_ms=latency_ms,
            error=redact_text(error) if error else "",
        )
    except Exception:
        pass
