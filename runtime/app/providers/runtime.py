"""High-level routed model invocation shared by chat, agents, and workflows."""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

from app.core.settings import get_setting
from app.approvals.service import ApprovalError, consume_approval, create_approval
from app.providers.base import ChatMessage
from app.providers.errors import ProviderError
from app.providers.http import build_http_client
from app.providers.models import requires_paid_approval
from app.providers.service import build_adapter, mark_call_result
from app.router.service import select_model
from app.usage.service import check_budget, record_usage


def _authorize_paid_candidate(
    candidate: dict[str, Any],
    *,
    approval_id: str | None,
    subject_id: str | None,
    task_type: str,
) -> None:
    """Require a one-use approval bound to this exact provider/model and task."""
    pricing = candidate.get("pricing") if isinstance(candidate.get("pricing"), dict) else {}
    prompt_price = pricing.get("prompt_per_million_usd")
    completion_price = pricing.get("completion_per_million_usd")
    if not requires_paid_approval(candidate.get("classification"), candidate.get("pricing")):
        return
    if not subject_id:
        raise ProviderError("paid_approval_required", "Paid model use requires an approval subject.")
    payload = {
        "provider_id": candidate["provider_id"],
        "model": candidate["model"],
        "task_type": task_type,
        "pricing": {
            "prompt_per_million_usd": prompt_price,
            "completion_per_million_usd": completion_price,
        },
    }
    cost_note = (
        "pricing unknown"
        if not isinstance(prompt_price, (int, float))
        or not isinstance(completion_price, (int, float))
        or prompt_price < 0
        or completion_price < 0
        else f"${prompt_price}/M prompt, ${completion_price}/M completion"
    )
    if not approval_id:
        request = create_approval(
            "paid_usage",
            subject_id,
            payload=payload,
            reason=(
                f"Paid or unpriced hosted model requested: "
                f"{candidate.get('provider_name', candidate['provider_id'])} / {candidate['model']} ({cost_note})"
            ),
        )
        raise ProviderError(
            "paid_approval_required",
            f"Paid model use is paused. Review and approve request {request['id']} in Approvals, then retry this exact task.",
            approval_id=str(request["id"]),
        )
    try:
        consume_approval(approval_id, "paid_usage", subject_id, payload)
    except ApprovalError as exc:
        raise ProviderError("paid_approval_required", str(exc)) from exc


def _ordered_candidates(
    decision: dict[str, Any],
    selected: dict[str, Any],
    *,
    manual: bool,
) -> list[dict[str, Any]]:
    """Selected candidate first, then the remaining eligible ranked candidates.

    Manual selection means the operator chose this exact provider/model, so no
    automatic fallback is performed. Fallback candidates already passed the
    router policy (allow/deny, paid opt-in, capability checks).
    """
    if manual:
        return [selected]
    ordered = [selected]
    seen = {(selected.get("provider_id"), selected.get("model"))}
    for item in decision.get("candidates") or []:
        key = (item.get("provider_id"), item.get("model"))
        if not item.get("provider_id") or not item.get("model") or key in seen:
            continue
        seen.add(key)
        ordered.append(item)
    return ordered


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
    mode: str = "pro",
    approval_id: str | None = None,
    enforce_paid_approval: bool = True,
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
        mode=mode,
    )
    selected = decision.get("selected")
    if selected is None:
        raise ProviderError("policy", decision.get("error") or "No eligible AI model is available.")
    manual = bool(manual_provider or manual_model)
    candidates = _ordered_candidates(decision, selected, manual=manual)

    prior_attempts: list[dict[str, str]] = []
    result = None
    chosen = selected
    latency_ms = 0
    for index, candidate in enumerate(candidates):
        if index > 0:
            if get_setting("system.global_stop", False):
                raise ProviderError(
                    "global_stop",
                    "Global emergency stop is active. Resume execution in Security Center before making model calls.",
                )
            budget = check_budget(project_id, task_id)
            if not budget["allowed"]:
                raise ProviderError("budget", budget["reason"])
        if enforce_paid_approval:
            _authorize_paid_candidate(candidate, approval_id=approval_id, subject_id=reference_id or task_id or project_id, task_type=task_type)
        adapter = build_adapter(candidate["provider_id"])
        started = time.monotonic()
        try:
            async with build_http_client(adapter.read_timeout) as client:
                result = await adapter.chat(
                    client,
                    candidate["model"],
                    messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
        except ProviderError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            mark_call_result(
                candidate["provider_id"],
                False,
                latency_ms,
                exc.message,
                model=candidate["model"],
            )
            prior_attempts.append(
                {"provider_id": candidate["provider_id"], "model": candidate["model"], "error": exc.message}
            )
            has_more = index < len(candidates) - 1
            if exc.retryable and has_more:
                continue
            raise
        latency_ms = int((time.monotonic() - started) * 1000)
        chosen = candidate
        mark_call_result(candidate["provider_id"], True, latency_ms, model=candidate["model"])
        break
    if result is None:  # pragma: no cover - loop always returns or raises
        raise ProviderError("policy", "No eligible AI model is available.")
    usage_event = record_usage(
        chosen["provider_id"],
        chosen["model"],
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
        "fallback": {"used": bool(prior_attempts), "prior_attempts": prior_attempts},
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
    mode: str = "pro",
    approval_id: str | None = None,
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
        mode=mode,
    )
    selected = decision.get("selected")
    if selected is None:
        yield {
            "type": "error",
            "code": "policy",
            "message": decision.get("error") or "No eligible AI model is available.",
        }
        return
    manual = bool(manual_provider or manual_model)
    candidates = _ordered_candidates(decision, selected, manual=manual)
    prior_attempts: list[dict[str, str]] = []

    for index, candidate in enumerate(candidates):
        if index > 0:
            if get_setting("system.global_stop", False):
                yield {
                    "type": "error",
                    "code": "global_stop",
                    "message": "Global emergency stop is active. Resume execution in Security Center before making model calls.",
                }
                return
            budget = check_budget(project_id, None)
            if not budget["allowed"]:
                yield {
                    "type": "error",
                    "code": "budget",
                    "message": budget["reason"],
                }
                return
            yield {
                "type": "fallback",
                "prior": prior_attempts[-1],
                "provider_id": candidate["provider_id"],
                "provider_name": candidate.get("provider_name", candidate["provider_id"]),
                "model": candidate["model"],
            }
        try:
            _authorize_paid_candidate(candidate, approval_id=approval_id, subject_id=reference_id or project_id, task_type=task_type)
        except ProviderError as exc:
            yield {"type": "error", "code": exc.code, "message": exc.message}
            return
        adapter = build_adapter(candidate["provider_id"])
        yield {
            "type": "meta",
            "provider_id": candidate["provider_id"],
            "provider_name": candidate.get("provider_name", candidate["provider_id"]),
            "model": candidate["model"],
            "classification": candidate.get("classification", ""),
        }
        started = time.monotonic()
        recorded = False
        content_started = False
        try:
            async with build_http_client(adapter.read_timeout) as client:
                async for event in adapter.stream_chat(
                    client,
                    candidate["model"],
                    messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                ):
                    if event.get("type") == "delta":
                        content_started = True
                    if event.get("type") == "usage":
                        usage = event.get("usage") or {}
                        usage_event = record_usage(
                            candidate["provider_id"],
                            candidate["model"],
                            usage,
                            project_id=project_id,
                            kind=kind,
                            reference_id=reference_id,
                        )
                        recorded = True
                        mark_call_result(
                            candidate["provider_id"],
                            True,
                            int((time.monotonic() - started) * 1000),
                            model=candidate["model"],
                        )
                        yield {"type": "usage", "usage": usage, "usage_event": usage_event}
                    elif event.get("type") == "done":
                        yield {
                            "type": "done",
                            "provider_id": candidate["provider_id"],
                            "model": event.get("model") or candidate["model"],
                        }
                    else:
                        yield event
        except ProviderError as exc:
            mark_call_result(
                candidate["provider_id"],
                False,
                int((time.monotonic() - started) * 1000),
                exc.message,
                model=candidate["model"],
            )
            prior_attempts.append(
                {"provider_id": candidate["provider_id"], "model": candidate["model"], "error": exc.message}
            )
            has_more = index < len(candidates) - 1
            if exc.retryable and has_more and not content_started:
                continue
            yield {"type": "error", "code": exc.code, "message": exc.message}
            return
        except Exception as exc:  # pragma: no cover - defensive; never leak raw error details
            mark_call_result(
                candidate["provider_id"],
                False,
                int((time.monotonic() - started) * 1000),
                type(exc).__name__,
                model=candidate["model"],
            )
            yield {"type": "error", "code": "internal", "message": "The model stream failed unexpectedly."}
            return
        if not recorded:
            usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "estimated": True}
            yield {"type": "usage", "usage": usage}
        return
