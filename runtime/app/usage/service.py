"""Usage accounting, cost estimation, and budget enforcement."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.auth.principal import owner_scope_id
from app.core.utils import json_loads, utc_now
from app.database.connection import get_connection
from app.projects.service import get_project

BUDGET_SCOPES = {"global", "project", "task"}


def _model_pricing(provider_id: str, model: str) -> dict[str, float] | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT models_json FROM provider_configs WHERE provider_id = ?", (provider_id,)
        ).fetchone()
    if row is None:
        return None
    for item in json_loads(row["models_json"], []):
        if isinstance(item, dict) and item.get("id") == model:
            pricing = item.get("pricing")
            if isinstance(pricing, dict):
                try:
                    return {
                        "prompt_per_million_usd": float(pricing.get("prompt_per_million_usd", 0) or 0),
                        "completion_per_million_usd": float(pricing.get("completion_per_million_usd", 0) or 0),
                    }
                except (TypeError, ValueError):
                    return None
    return None


def estimate_cost_usd(provider_id: str, model: str, usage: dict[str, Any]) -> tuple[float, bool]:
    """Return (cost_usd, estimated). Provider-reported costs are not available, so this is an estimate."""
    pricing = _model_pricing(provider_id, model)
    if not pricing:
        return 0.0, True
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    cost = (
        prompt_tokens * pricing["prompt_per_million_usd"]
        + completion_tokens * pricing["completion_per_million_usd"]
    ) / 1_000_000
    return round(cost, 6), True


def record_usage(
    provider_id: str,
    model: str,
    usage: dict[str, Any],
    *,
    project_id: str | None = None,
    kind: str = "chat",
    reference_id: str | None = None,
) -> dict[str, Any]:
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    tokens_estimated = 1 if usage.get("estimated") else 0
    cost_usd, cost_estimated = estimate_cost_usd(provider_id, model, usage)
    created_at = utc_now()
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO usage_events (
                project_id, provider_id, model, kind, prompt_tokens, completion_tokens,
                total_tokens, tokens_estimated, cost_usd, cost_estimated, reference_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                provider_id,
                model,
                kind,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                tokens_estimated,
                cost_usd,
                1 if cost_estimated else 0,
                reference_id,
                created_at,
            ),
        )
        event_id = cursor.lastrowid
    return {
        "id": event_id,
        "provider_id": provider_id,
        "model": model,
        "project_id": project_id,
        "kind": kind,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "tokens_estimated": bool(tokens_estimated),
        "cost_usd": cost_usd,
        "cost_estimated": cost_estimated,
        "reference_id": reference_id,
        "created_at": created_at,
    }


def get_budget(scope: str, scope_id: str) -> dict[str, Any] | None:
    if scope not in BUDGET_SCOPES:
        return None
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM budgets WHERE scope = ? AND scope_id = ?", (scope, scope_id)
        ).fetchone()
    if row is None:
        return None
    return {
        "scope": row["scope"],
        "scope_id": row["scope_id"],
        "limit_usd": row["limit_usd"],
        "limit_tokens": row["limit_tokens"],
        "updated_at": row["updated_at"],
    }


def list_budgets() -> list[dict[str, Any]]:
    scope = owner_scope_id()
    with get_connection() as connection:
        if scope is None:
            rows = connection.execute(
                "SELECT * FROM budgets ORDER BY scope, scope_id"
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM budgets
                WHERE scope = 'global'
                   OR (scope = 'project' AND scope_id IN (
                       SELECT id FROM projects WHERE owner_id = ?
                   ))
                   OR (scope = 'task' AND scope_id IN (
                       SELECT task_runs.id FROM task_runs
                       JOIN projects ON projects.id = task_runs.project_id
                       WHERE projects.owner_id = ?
                   ))
                ORDER BY scope, scope_id
                """,
                (scope, scope),
            ).fetchall()
    budgets = [
        {
            "scope": row["scope"],
            "scope_id": row["scope_id"],
            "limit_usd": row["limit_usd"],
            "limit_tokens": row["limit_tokens"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]
    if not any(b["scope"] == "global" for b in budgets):
        budgets.insert(
            0,
            {"scope": "global", "scope_id": "global", "limit_usd": None, "limit_tokens": None, "updated_at": None},
        )
    return budgets


def set_budget(scope: str, scope_id: str, limit_usd: float | None, limit_tokens: int | None) -> dict[str, Any]:
    if scope not in BUDGET_SCOPES:
        raise ValueError("Budget scope must be global, project, or task.")
    if limit_usd is not None and (limit_usd < 0 or limit_usd > 1_000_000):
        raise ValueError("USD budget limit must be between 0 and 1,000,000.")
    if limit_tokens is not None and (limit_tokens < 0 or limit_tokens > 10_000_000_000):
        raise ValueError("Token budget limit must be non-negative.")
    if limit_usd is None and limit_tokens is None:
        raise ValueError("Provide a USD limit, a token limit, or both.")
    if scope == "global":
        scope_id = "global"
    elif not scope_id.strip():
        raise ValueError("A scope identifier is required.")
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO budgets (scope, scope_id, limit_usd, limit_tokens, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(scope, scope_id) DO UPDATE SET
                limit_usd = excluded.limit_usd,
                limit_tokens = excluded.limit_tokens,
                updated_at = excluded.updated_at
            """,
            (scope, scope_id, limit_usd, limit_tokens, now),
        )
    return {
        "scope": scope,
        "scope_id": scope_id,
        "limit_usd": limit_usd,
        "limit_tokens": limit_tokens,
        "updated_at": now,
    }


def delete_budget(scope: str, scope_id: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM budgets WHERE scope = ? AND scope_id = ?", (scope, scope_id)
        )
        return cursor.rowcount > 0


def _spent(scope: str, scope_id: str) -> dict[str, float]:
    query = "SELECT COALESCE(SUM(cost_usd), 0) AS usd, COALESCE(SUM(total_tokens), 0) AS tokens FROM usage_events"
    params: tuple[Any, ...] = ()
    if scope == "project":
        query += " WHERE project_id = ?"
        params = (scope_id,)
    elif scope == "task":
        query += " WHERE reference_id = ?"
        params = (scope_id,)
    with get_connection() as connection:
        row = connection.execute(query, params).fetchone()
    return {"usd": float(row["usd"] or 0.0), "tokens": int(row["tokens"] or 0)}


def check_budget(project_id: str | None = None, task_id: str | None = None) -> dict[str, Any]:
    """Check configured budgets before a provider call is allowed."""
    checks: list[dict[str, Any]] = []
    scopes: list[tuple[str, str]] = [("global", "global")]
    if project_id:
        scopes.append(("project", project_id))
    if task_id:
        scopes.append(("task", task_id))
    allowed = True
    reasons: list[str] = []
    remaining_values: list[float] = []
    for scope, scope_id in scopes:
        budget = get_budget(scope, scope_id)
        if budget is None:
            continue
        spent = _spent(scope, scope_id)
        label = f"{scope} budget" if scope == "global" else f"{scope} budget for {scope_id[:8]}"
        if budget["limit_usd"] is not None:
            remaining = round(float(budget["limit_usd"]) - spent["usd"], 6)
            remaining_values.append(remaining)
            if remaining <= 0:
                allowed = False
                reasons.append(f"{label} exhausted (${spent['usd']:.4f} of ${budget['limit_usd']:.4f}).")
        if budget["limit_tokens"] is not None:
            remaining_tokens = int(budget["limit_tokens"]) - spent["tokens"]
            if remaining_tokens <= 0:
                allowed = False
                reasons.append(
                    f"{label} token limit exhausted ({spent['tokens']} of {budget['limit_tokens']})."
                )
        checks.append(
            {
                "scope": scope,
                "scope_id": scope_id,
                "limit_usd": budget["limit_usd"],
                "spent_usd": round(spent["usd"], 6),
                "limit_tokens": budget["limit_tokens"],
                "spent_tokens": spent["tokens"],
            }
        )
    return {
        "allowed": allowed,
        "reason": " ".join(reasons),
        "remaining_usd": min(remaining_values) if remaining_values else None,
        "checks": checks,
    }


def summarize_usage(project_id: str | None = None) -> dict[str, Any]:
    scope = owner_scope_id()
    if project_id:
        get_project(project_id)
        where = " WHERE project_id = ?"
        params: tuple[Any, ...] = (project_id,)
    elif scope is not None:
        where = " WHERE project_id IN (SELECT id FROM projects WHERE owner_id = ?)"
        params = (scope,)
    else:
        where = ""
        params = ()
    with get_connection() as connection:
        totals = connection.execute(
            f"""
            SELECT COUNT(*) AS calls,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(total_tokens), 0) AS total_tokens,
                   COALESCE(SUM(CASE WHEN tokens_estimated = 1 THEN 1 ELSE 0 END), 0) AS estimated_token_calls,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd
            FROM usage_events{where}
            """,
            params,
        ).fetchone()
        by_provider_model = connection.execute(
            f"""
            SELECT provider_id, model, COUNT(*) AS calls,
                   COALESCE(SUM(total_tokens), 0) AS total_tokens,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd
            FROM usage_events{where}
            GROUP BY provider_id, model
            ORDER BY total_tokens DESC
            """,
            params,
        ).fetchall()
        by_kind = connection.execute(
            f"SELECT kind, COUNT(*) AS calls, COALESCE(SUM(total_tokens), 0) AS total_tokens FROM usage_events{where} GROUP BY kind",
            params,
        ).fetchall()
        recent = connection.execute(
            f"SELECT * FROM usage_events{where} ORDER BY id DESC LIMIT 50", params
        ).fetchall()
        since = (datetime.now(timezone.utc) - timedelta(days=14)).date().isoformat()
        daily_where = f"{where} AND substr(created_at, 1, 10) >= ?" if where else " WHERE substr(created_at, 1, 10) >= ?"
        daily_params = params + (since,)
        by_day = connection.execute(
            f"""
            SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS calls,
                   COALESCE(SUM(total_tokens), 0) AS total_tokens, COALESCE(SUM(cost_usd), 0) AS cost_usd
            FROM usage_events{daily_where}
            GROUP BY day ORDER BY day
            """,
            daily_params,
        ).fetchall()
    return {
        "project_id": project_id,
        "totals": {
            "calls": int(totals["calls"]),
            "prompt_tokens": int(totals["prompt_tokens"]),
            "completion_tokens": int(totals["completion_tokens"]),
            "total_tokens": int(totals["total_tokens"]),
            "estimated_token_calls": int(totals["estimated_token_calls"]),
            "cost_usd": round(float(totals["cost_usd"] or 0.0), 6),
            "cost_note": "Costs are estimates from discovered model pricing; providers did not report billed amounts.",
        },
        "by_provider_model": [
            {
                "provider_id": row["provider_id"],
                "model": row["model"],
                "calls": int(row["calls"]),
                "total_tokens": int(row["total_tokens"]),
                "cost_usd": round(float(row["cost_usd"] or 0.0), 6),
            }
            for row in by_provider_model
        ],
        "by_kind": [
            {"kind": row["kind"], "calls": int(row["calls"]), "total_tokens": int(row["total_tokens"])}
            for row in by_kind
        ],
        "by_day": [
            {
                "day": row["day"],
                "calls": int(row["calls"]),
                "total_tokens": int(row["total_tokens"]),
                "cost_usd": round(float(row["cost_usd"] or 0.0), 6),
            }
            for row in by_day
        ],
        "recent": [
            {
                "id": row["id"],
                "project_id": row["project_id"],
                "provider_id": row["provider_id"],
                "model": row["model"],
                "kind": row["kind"],
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "total_tokens": row["total_tokens"],
                "tokens_estimated": bool(row["tokens_estimated"]),
                "cost_usd": row["cost_usd"],
                "cost_estimated": bool(row["cost_estimated"]),
                "reference_id": row["reference_id"],
                "created_at": row["created_at"],
            }
            for row in recent
        ],
    }
