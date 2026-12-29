"""Reusable, conditional workflows with approval gates, command steps, and schedules."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app.agents.roles import AGENT_ROLES
from app.auth.principal import acting_user_id, owner_allowed, owner_scope_id
from app.agents.runner import AgentExecutionError, run_agent_task
from app.approvals.service import ApprovalError, consume_approval, create_approval, get_approval
from app.core.audit import record_audit
from app.core.settings import get_setting
from app.core.utils import json_dumps, json_loads, new_id, redact_text, truncate, utc_now
from app.database.connection import get_connection
from app.memory.service import add_memory
from app.projects.service import ProjectNotFoundError, get_project
from app.proposals.service import ProposalError, create_proposal
from app.terminal.service import (
    SandboxUnavailableError,
    TerminalApprovalRequiredError,
    TerminalError,
    build_approval_payload,
    detect_sandbox,
    execute_command,
)

logger = logging.getLogger(__name__)

STEP_TYPES = ("agent", "condition", "approval_gate", "command")
CONDITION_OPERATORS = (
    "equals",
    "not_equals",
    "contains",
    "not_contains",
    "starts_with",
    "ends_with",
    "greater_than",
    "less_than",
    "exists",
    "not_exists",
)
ON_FALSE_ACTIONS = ("stop", "fail", "continue")
FINAL_STATUSES = {"completed", "failed", "cancelled"}
MAX_STEPS = 30
MAX_ACTIVE_WORKFLOWS = 3
KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")

_active: dict[str, asyncio.Task[Any]] = {}


class WorkflowError(Exception):
    """Base workflow error."""


class WorkflowNotFoundError(WorkflowError):
    """Raised when a workflow or run is missing."""


class WorkflowValidationError(WorkflowError):
    """Raised for invalid workflow definitions or requests."""


class WorkflowLimitError(WorkflowError):
    """Raised when too many workflow runs are active."""


def _normalize_schedule(schedule: Any) -> dict[str, Any]:
    if schedule in (None, {}, False):
        return {"enabled": False, "interval_minutes": 60}
    if not isinstance(schedule, dict):
        raise WorkflowValidationError("schedule must be an object or omitted.")
    enabled = bool(schedule.get("enabled", False))
    try:
        interval = int(schedule.get("interval_minutes", 60))
    except (TypeError, ValueError) as exc:
        raise WorkflowValidationError("schedule.interval_minutes must be an integer.") from exc
    if interval < 5 or interval > 10_080:
        raise WorkflowValidationError("schedule.interval_minutes must be between 5 minutes and 7 days.")
    return {"enabled": enabled, "interval_minutes": interval}


def _normalize_steps(steps: Any, project_id: str | None) -> list[dict[str, Any]]:
    if not isinstance(steps, list) or not steps:
        raise WorkflowValidationError("A workflow needs at least one step.")
    if len(steps) > MAX_STEPS:
        raise WorkflowValidationError(f"A workflow can contain at most {MAX_STEPS} steps.")
    normalized: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for index, raw in enumerate(steps, start=1):
        if not isinstance(raw, dict):
            raise WorkflowValidationError(f"Step {index} must be an object.")
        step_type = str(raw.get("type") or "").strip().lower()
        if step_type not in STEP_TYPES:
            raise WorkflowValidationError(f"Step {index} has unsupported type '{step_type}'. Supported: {', '.join(STEP_TYPES)}.")
        key = str(raw.get("key") or f"step_{index}").strip()
        if not KEY_PATTERN.match(key):
            raise WorkflowValidationError(f"Step {index} key must use letters, digits, dashes, or underscores (max 40 chars).")
        if key in seen_keys:
            raise WorkflowValidationError(f"Duplicate step key: {key}")
        seen_keys.add(key)
        title = str(raw.get("title") or f"{step_type.replace('_', ' ').title()} {index}").strip()[:160]
        step: dict[str, Any] = {"key": key, "type": step_type, "title": title}
        if step_type == "agent":
            if not project_id:
                raise WorkflowValidationError("Agent steps require the workflow to be assigned to a project.")
            role = str(raw.get("role") or "").strip().lower()
            if role not in AGENT_ROLES:
                raise WorkflowValidationError(f"Step '{key}' has unknown role '{role}'.")
            instructions = str(raw.get("instructions") or raw.get("prompt") or "").strip()
            if len(instructions) < 3:
                raise WorkflowValidationError(f"Step '{key}' needs instructions.")
            try:
                max_tokens = int(raw.get("max_tokens", 1400))
            except (TypeError, ValueError) as exc:
                raise WorkflowValidationError(f"Step '{key}' max_tokens must be an integer.") from exc
            if not 128 <= max_tokens <= 8000:
                raise WorkflowValidationError(f"Step '{key}' max_tokens must be between 128 and 8000.")
            step.update({"role": role, "instructions": instructions[:8000], "max_tokens": max_tokens})
        elif step_type == "condition":
            rule = raw.get("rule") if isinstance(raw.get("rule"), dict) else raw
            path = str(rule.get("path") or "").strip()
            operator = str(rule.get("operator") or "").strip().lower()
            if not path or not re.match(r"^[A-Za-z0-9_.-]+$", path):
                raise WorkflowValidationError(f"Condition step '{key}' needs a rule path such as 'last.verdict'.")
            if operator not in CONDITION_OPERATORS:
                raise WorkflowValidationError(f"Condition step '{key}' has unsupported operator '{operator}'.")
            if operator in {"equals", "not_equals", "contains", "not_contains", "starts_with", "ends_with", "greater_than", "less_than"} and "value" not in rule:
                raise WorkflowValidationError(f"Condition step '{key}' operator '{operator}' requires a value.")
            on_false = str(step.get("on_false") or rule.get("on_false") or "stop").strip().lower()
            if on_false not in ON_FALSE_ACTIONS:
                raise WorkflowValidationError(f"Condition step '{key}' on_false must be one of: {', '.join(ON_FALSE_ACTIONS)}.")
            condition_rule: dict[str, Any] = {"path": path, "operator": operator, "on_false": on_false}
            if "value" in rule:
                value = rule["value"]
                if not isinstance(value, (str, int, float, bool)) and value is not None:
                    raise WorkflowValidationError(f"Condition step '{key}' value must be a string, number, or boolean.")
                condition_rule["value"] = value
            step["rule"] = condition_rule
        elif step_type == "approval_gate":
            step["message"] = str(raw.get("message") or f"Approve '{title}' to continue.").strip()[:500]
        elif step_type == "command":
            if not project_id:
                raise WorkflowValidationError("Command steps require the workflow to be assigned to a project.")
            command = str(raw.get("command") or "").strip()
            if not command:
                raise WorkflowValidationError(f"Command step '{key}' needs a command.")
            if len(command) > 4000:
                raise WorkflowValidationError(f"Command step '{key}' is too long.")
            try:
                timeout_seconds = int(raw.get("timeout_seconds", 30))
            except (TypeError, ValueError) as exc:
                raise WorkflowValidationError(f"Command step '{key}' timeout_seconds must be an integer.") from exc
            if not 1 <= timeout_seconds <= 300:
                raise WorkflowValidationError(f"Command step '{key}' timeout_seconds must be between 1 and 300.")
            step.update(
                {
                    "command": command,
                    "timeout_seconds": timeout_seconds,
                    "allow_failure": bool(raw.get("allow_failure", False)),
                    "message": str(raw.get("message") or f"Run command for step '{title}'.").strip()[:500],
                }
            )
        normalized.append(step)
    return normalized


def _workflow_from_row(row: Any, *, include_steps: bool = True) -> dict[str, Any]:
    workflow: dict[str, Any] = {
        "id": row["id"],
        "project_id": row["project_id"],
        "owner_id": row["owner_id"],
        "name": row["name"],
        "description": row["description"],
        "step_count": len(json_loads(row["steps_json"], [])),
        "schedule": _normalize_schedule(json_loads(row["schedule_json"], {})) if "schedule_json" in row.keys() else {"enabled": False, "interval_minutes": 60},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_steps:
        workflow["steps"] = json_loads(row["steps_json"], [])
    return workflow


def _run_from_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "project_id": row["project_id"],
        "status": row["status"],
        "context": json_loads(row["context_json"], {}),
        "steps_state": json_loads(row["steps_state_json"], []),
        "report": json_loads(row["report_json"], {}),
        "summary": json_loads(row["report_json"], {}).get("summary", ""),
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "active": row["id"] in _active and not _active[row["id"]].done(),
    }


def list_workflows(project_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 200))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("owner_id = ?")
        params.append(scope)
    if project_id:
        clauses.append("project_id = ?")
        params.append(project_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM workflows {where} ORDER BY updated_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [_workflow_from_row(row) for row in rows]


def _require_workflow_row(connection: Any, workflow_id: str) -> Any:
    row = connection.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
    if row is None or not owner_allowed(row["owner_id"]):
        raise WorkflowNotFoundError("Workflow not found.")
    return row


def get_workflow(workflow_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = _require_workflow_row(connection, workflow_id)
    return _workflow_from_row(row)


def create_workflow(
    name: str,
    steps: list[dict[str, Any]],
    *,
    project_id: str | None = None,
    description: str = "",
    schedule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    clean_name = " ".join(name.split())[:120]
    if not clean_name:
        raise WorkflowValidationError("Workflow name is required.")
    owner_id: str | None = None
    if project_id:
        try:
            owner_id = get_project(project_id)["owner_id"]
        except ProjectNotFoundError as exc:
            raise WorkflowValidationError(str(exc)) from exc
    else:
        owner_id = acting_user_id()
    normalized_steps = _normalize_steps(steps, project_id)
    normalized_schedule = _normalize_schedule(schedule)
    workflow_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO workflows (id, project_id, owner_id, name, description, steps_json, schedule_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workflow_id,
                project_id,
                owner_id,
                clean_name,
                description.strip()[:2000],
                json_dumps(normalized_steps),
                json_dumps(normalized_schedule),
                now,
                now,
            ),
        )
        record_audit(connection, "workflow.create", workflow_id, f"name={clean_name} steps={len(normalized_steps)} project={project_id or '-'}")
    return get_workflow(workflow_id)


def update_workflow(workflow_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    current = get_workflow(workflow_id)
    name = current["name"]
    description = current["description"]
    project_id = current["project_id"]
    owner_id = current.get("owner_id")
    steps = current["steps"]
    schedule = current["schedule"]
    if "name" in updates and updates["name"] is not None:
        name = " ".join(str(updates["name"]).split())[:120]
        if not name:
            raise WorkflowValidationError("Workflow name cannot be empty.")
    if "description" in updates and updates["description"] is not None:
        description = str(updates["description"]).strip()[:2000]
    if "project_id" in updates:
        project_id = updates["project_id"]
        if project_id:
            try:
                owner_id = get_project(project_id)["owner_id"]
            except ProjectNotFoundError as exc:
                raise WorkflowValidationError(str(exc)) from exc
    if "steps" in updates and updates["steps"] is not None:
        steps = _normalize_steps(updates["steps"], project_id)
    else:
        steps = _normalize_steps(steps, project_id)
    if "schedule" in updates and updates["schedule"] is not None:
        schedule = _normalize_schedule(updates["schedule"])
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE workflows SET project_id = ?, owner_id = ?, name = ?, description = ?, steps_json = ?, schedule_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (project_id, owner_id, name, description, json_dumps(steps), json_dumps(schedule), now, workflow_id),
        )
        record_audit(connection, "workflow.update", workflow_id, f"name={name}")
    return get_workflow(workflow_id)


def delete_workflow(workflow_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute("SELECT owner_id FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
        if row is None or not owner_allowed(row["owner_id"]):
            return False
        active = connection.execute(
            "SELECT COUNT(*) AS count FROM workflow_runs WHERE workflow_id = ? AND status IN ('queued', 'running', 'awaiting_approval')",
            (workflow_id,),
        ).fetchone()["count"]
        if active:
            raise WorkflowError("Cancel active workflow runs before deleting this workflow.")
        cursor = connection.execute("DELETE FROM workflows WHERE id = ?", (workflow_id,))
        if cursor.rowcount:
            record_audit(connection, "workflow.delete", workflow_id, "")
        return cursor.rowcount > 0


def list_workflow_runs(
    *,
    workflow_id: str | None = None,
    project_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 100))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("w.owner_id = ?")
        params.append(scope)
    if workflow_id:
        clauses.append("r.workflow_id = ?")
        params.append(workflow_id)
    if project_id:
        clauses.append("r.project_id = ?")
        params.append(project_id)
    if status:
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT r.* FROM workflow_runs r
            JOIN workflows w ON w.id = r.workflow_id
            {where}
            ORDER BY r.created_at DESC, r.rowid DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [_run_from_row(row) for row in rows]


def _require_workflow_run_row(connection: Any, run_id: str) -> Any:
    row = connection.execute(
        """
        SELECT r.*, w.owner_id AS workflow_owner_id
        FROM workflow_runs r
        JOIN workflows w ON w.id = r.workflow_id
        WHERE r.id = ?
        """,
        (run_id,),
    ).fetchone()
    if row is None or not owner_allowed(row["workflow_owner_id"]):
        raise WorkflowNotFoundError("Workflow run not found.")
    return row


def get_workflow_run(run_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = _require_workflow_run_row(connection, run_id)
        run = _run_from_row(row)
        workflow_row = connection.execute("SELECT id, name, steps_json FROM workflows WHERE id = ?", (run["workflow_id"],)).fetchone()
    if workflow_row is not None:
        run["workflow"] = {"id": workflow_row["id"], "name": workflow_row["name"], "step_count": len(json_loads(workflow_row["steps_json"], []))}
        if workflow_row is not None:
            steps = json_loads(workflow_row["steps_json"], [])
            for index, state in enumerate(run["steps_state"]):
                if index < len(steps):
                    state["title"] = steps[index].get("title", state.get("title", ""))
                    state["step_type"] = steps[index].get("type", state.get("type", ""))
    return run


def _active_count() -> int:
    return sum(1 for task in _active.values() if not task.done())


def start_workflow_run(
    workflow_id: str,
    *,
    context: dict[str, Any] | None = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise WorkflowError("Global emergency stop is active. Resume execution in Security Center before running workflows.")
    workflow = get_workflow(workflow_id)
    if trigger not in {"manual", "schedule"}:
        raise WorkflowValidationError("Unsupported workflow trigger.")
    input_context = context or {}
    if not isinstance(input_context, dict):
        raise WorkflowValidationError("context must be an object.")
    if len(json_dumps(input_context)) > 10_000:
        raise WorkflowValidationError("context must be 10,000 characters or fewer.")
    if _active_count() >= MAX_ACTIVE_WORKFLOWS:
        raise WorkflowLimitError(f"At most {MAX_ACTIVE_WORKFLOWS} workflow runs can execute at once.")
    if workflow["project_id"]:
        try:
            get_project(workflow["project_id"])
        except ProjectNotFoundError as exc:
            raise WorkflowValidationError(str(exc)) from exc
    steps = workflow["steps"]
    initial_state = [
        {
            "key": step["key"],
            "type": step["type"],
            "title": step["title"],
            "status": "pending",
            "attempts": 0,
            "started_at": None,
            "finished_at": None,
            "output": {},
            "error": "",
        }
        for step in steps
    ]
    run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO workflow_runs (id, workflow_id, project_id, status, context_json, steps_state_json, report_json, error, created_at)
            VALUES (?, ?, ?, 'queued', ?, ?, '{}', '', ?)
            """,
            (run_id, workflow_id, workflow["project_id"], json_dumps(input_context), json_dumps(initial_state), now),
        )
        record_audit(connection, "workflow.run.start", run_id, f"workflow={workflow_id} trigger={trigger}")
    _launch_run(run_id)
    return get_workflow_run(run_id)


def _launch_run(run_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    existing = _active.get(run_id)
    if existing is not None and not existing.done():
        return
    task = loop.create_task(_execute_workflow_run(run_id), name=f"nexus-workflow-{run_id}")
    _active[run_id] = task

    def _cleanup(_: asyncio.Task[Any]) -> None:
        if _active.get(run_id) is task:
            _active.pop(run_id, None)

    task.add_done_callback(_cleanup)


def _persist_state(
    run_id: str,
    state: list[dict[str, Any]],
    *,
    status: str | None = None,
    summary: str | None = None,
    error: str | None = None,
    report: dict[str, Any] | None = None,
    started: bool = False,
    finished: bool = False,
) -> None:
    now = utc_now()
    assignments = ["steps_state_json = ?", "updated_at = ?"]
    params: list[Any] = [json_dumps(state), now]
    if status is not None:
        assignments.append("status = ?")
        params.append(status)
    if summary is not None:
        assignments.append("report_json = ?")
        params.append(json_dumps({"summary": summary, **(report or {})}))
    if error is not None:
        assignments.append("error = ?")
        params.append(error)
    if started:
        assignments.append("started_at = COALESCE(started_at, ?)")
        params.append(now)
    if finished:
        assignments.append("finished_at = ?")
        params.append(now)
    params.append(run_id)
    with get_connection() as connection:
        connection.execute(f"UPDATE workflow_runs SET {', '.join(assignments)} WHERE id = ?", params)


def _resolve_path(variables: dict[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = variables
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def evaluate_condition(rule: dict[str, Any], variables: dict[str, Any]) -> tuple[bool, Any]:
    found, actual = _resolve_path(variables, rule["path"])
    operator = rule["operator"]
    expected = rule.get("value")
    if operator == "exists":
        return found and actual not in (None, "", [], {}), actual if found else None
    if operator == "not_exists":
        return (not found) or actual in (None, "", [], {}), actual if found else None
    if not found:
        return False, None
    if operator == "equals":
        if isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and not isinstance(actual, bool) and not isinstance(expected, bool):
            return float(actual) == float(expected), actual
        return actual == expected, actual
    if operator == "not_equals":
        if isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and not isinstance(actual, bool) and not isinstance(expected, bool):
            return float(actual) != float(expected), actual
        return actual != expected, actual
    if operator in {"contains", "not_contains"}:
        if isinstance(actual, str):
            needle = "" if expected is None else str(expected)
            matched = needle.casefold() in actual.casefold()
        elif isinstance(actual, (list, tuple, set)):
            matched = expected in actual
        elif isinstance(actual, dict):
            matched = str(expected) in actual
        else:
            matched = False
        return (matched if operator == "contains" else not matched), actual
    if operator == "starts_with":
        return isinstance(actual, str) and actual.startswith(str(expected)), actual
    if operator == "ends_with":
        return isinstance(actual, str) and actual.endswith(str(expected)), actual
    if operator in {"greater_than", "less_than"}:
        left = _as_number(actual)
        right = _as_number(expected)
        if left is None or right is None:
            return False, actual
        return (left > right if operator == "greater_than" else left < right), actual
    return False, actual


def _gate_payload(run_id: str, step: dict[str, Any]) -> dict[str, Any]:
    return {"workflow_run_id": run_id, "step_key": step["key"], "step_type": step["type"], "title": step["title"]}


def _step_summary(step: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    output = state.get("output") or {}
    return {
        "key": step["key"],
        "title": step["title"],
        "type": step["type"],
        "status": state.get("status", "pending"),
        "summary": truncate(str(output.get("summary") or state.get("error") or ""), 2000),
        "verdict": output.get("verdict", ""),
        "proposal_id": output.get("proposal_id"),
        "role": step.get("role"),
        "attempts": state.get("attempts", 0),
        "started_at": state.get("started_at"),
        "finished_at": state.get("finished_at"),
    }


def _context_variables(run: dict[str, Any], workflow: dict[str, Any], steps: list[dict[str, Any]], state: list[dict[str, Any]], index: int) -> dict[str, Any]:
    completed = []
    for position, step in enumerate(steps[:index]):
        step_state = state[position] if position < len(state) else {}
        completed.append(_step_summary(step, step_state))
    return {
        "context": run.get("context", {}),
        "workflow": {"id": workflow["id"], "name": workflow["name"]},
        "run": {"id": run["id"]},
        "steps": {item["key"]: item for item in completed},
        "last": completed[-1] if completed else {},
    }


def _mark_remaining_skipped(state: list[dict[str, Any]], start_index: int, message: str) -> None:
    for position in range(start_index, len(state)):
        if state[position]["status"] == "pending":
            state[position]["status"] = "skipped"
            state[position]["error"] = message
            state[position]["finished_at"] = utc_now()


def _report_steps(steps: list[dict[str, Any]], state: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_step_summary(step, step_state) for step, step_state in zip(steps, state)]


def _finalize_success(run_id: str, workflow: dict[str, Any], run: dict[str, Any], steps: list[dict[str, Any]], state: list[dict[str, Any]], *, notes: str = "") -> None:
    completed = sum(1 for item in state if item["status"] == "completed")
    proposals = [item["proposal_id"] for item in state if item.get("output", {}).get("proposal_id")]
    summary = f"{completed}/{len(steps)} steps completed."
    if proposals:
        summary += f" {len(proposals)} proposal(s) awaiting review; nothing was written to project files automatically."
    if notes:
        summary += " " + notes
    report = {
        "run_id": run_id,
        "workflow_id": workflow["id"],
        "workflow_name": workflow["name"],
        "completed_steps": completed,
        "total_steps": len(steps),
        "proposals": proposals,
        "steps": _report_steps(steps, state),
    }
    _persist_state(run_id, state, status="completed", summary=summary, error="", report=report, finished=True)
    with get_connection() as connection:
        record_audit(connection, "workflow.run.completed", run_id, summary)
    _store_run_memory(run, workflow, "completed", summary, report)


def _finalize_failure(run_id: str, workflow: dict[str, Any], run: dict[str, Any], steps: list[dict[str, Any]], state: list[dict[str, Any]], error: str, *, status: str = "failed") -> None:
    message = redact_text(error)[:1500]
    report = {
        "run_id": run_id,
        "workflow_id": workflow["id"],
        "workflow_name": workflow["name"],
        "steps": _report_steps(steps, state),
        "proposals": [item["proposal_id"] for item in state if item.get("output", {}).get("proposal_id")],
    }
    _persist_state(run_id, state, status=status, summary=f"Workflow {status}: {message}", error=message, report=report, finished=True)
    with get_connection() as connection:
        record_audit(connection, f"workflow.run.{status}", run_id, message)
        for item in state:
            approval_id = item.get("output", {}).get("approval_id")
            if approval_id and item["status"] in {"awaiting_approval", "pending", "running"}:
                connection.execute(
                    "UPDATE approvals SET status = 'expired', decision_note = 'Workflow run ended before decision.', decided_at = ? WHERE id = ? AND status = 'pending'",
                    (utc_now(), approval_id),
                )
    _store_run_memory(run, workflow, status, f"Workflow {status}: {message}", report)


def _store_run_memory(run: dict[str, Any], workflow: dict[str, Any], status: str, summary: str, report: dict[str, Any]) -> None:
    if not run.get("project_id"):
        return
    lines = [f"Workflow: {workflow['name']}", f"Status: {status}", f"Summary: {summary}"]
    for item in report.get("steps", []):
        lines.append(f"- [{item.get('type')}] {item.get('title')} ({item.get('status')}): {item.get('summary')}")
    try:
        add_memory(
            run["project_id"],
            f"Workflow run: {workflow['name']} ({status})",
            "\n".join(lines)[:100_000],
            kind="task_summary",
            tags=["workflow", status],
            source=f"workflow_run:{run['id']}",
        )
    except Exception:
        logger.exception("Failed to persist workflow memory for %s", run["id"])


async def _execute_workflow_run(run_id: str) -> None:
    try:
        with get_connection() as connection:
            run_row = connection.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if run_row is None:
                return
            run = _run_from_row(run_row)
            workflow_row = connection.execute("SELECT * FROM workflows WHERE id = ?", (run["workflow_id"],)).fetchone()
            if workflow_row is None:
                raise WorkflowError("Workflow definition no longer exists.")
            workflow = _workflow_from_row(workflow_row)
        if run["status"] in FINAL_STATUSES:
            return
        steps: list[dict[str, Any]] = workflow["steps"]
        state: list[dict[str, Any]] = run["steps_state"]
        if not state or len(state) != len(steps):
            state = [
                {
                    "key": step["key"],
                    "type": step["type"],
                    "title": step["title"],
                    "status": "pending",
                    "attempts": 0,
                    "started_at": None,
                    "finished_at": None,
                    "output": {},
                    "error": "",
                }
                for step in steps
            ]
        project = None
        project_name = None
        if run["project_id"]:
            try:
                project = get_project(run["project_id"])
                project_name = project["name"]
            except ProjectNotFoundError:
                project = None

        _persist_state(run_id, state, status="running", started=True)
        index = 0
        while index < len(steps):
            step = steps[index]
            step_state = state[index]
            if step_state["status"] == "completed":
                index += 1
                continue
            if step_state["status"] == "skipped":
                index += 1
                continue
            if step_state["status"] in {"failed", "rejected", "cancelled"}:
                _finalize_failure(run_id, workflow, run, steps, state, step_state.get("error") or f"Step '{step['key']}' did not complete.")
                return

            if step_state["status"] == "awaiting_approval":
                approval_id = step_state.get("output", {}).get("approval_id")
                approval = get_approval(approval_id) if approval_id else None
                if approval is None:
                    step_state["status"] = "failed"
                    step_state["error"] = "Approval record for this step is missing."
                    step_state["finished_at"] = utc_now()
                    _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                    return
                if approval["status"] == "pending":
                    _persist_state(run_id, state, status="awaiting_approval")
                    return
                if approval["status"] != "approved":
                    step_state["status"] = "rejected"
                    step_state["error"] = f"Approval was {approval['status']}."
                    step_state["finished_at"] = utc_now()
                    _mark_remaining_skipped(state, index + 1, "Workflow stopped after approval was not granted.")
                    _finalize_failure(run_id, workflow, run, steps, state, f"Step '{step['title']}' was not approved ({approval['status']}).", status="cancelled")
                    return
                if step["type"] == "approval_gate":
                    try:
                        consume_approval(approval_id, "workflow_gate", run_id, _gate_payload(run_id, step))
                    except ApprovalError as exc:
                        step_state["status"] = "failed"
                        step_state["error"] = str(exc)
                        step_state["finished_at"] = utc_now()
                        _finalize_failure(run_id, workflow, run, steps, state, f"Approval gate '{step['title']}' could not be consumed: {exc}")
                        return
                    step_state["status"] = "completed"
                    step_state["finished_at"] = utc_now()
                    step_state["output"] = {
                        **(step_state.get("output") or {}),
                        "approved": True,
                        "summary": f"Approval gate '{step['title']}' approved.",
                        "decision_note": approval.get("decision_note", ""),
                    }
                    _persist_state(run_id, state, status="running")
                    index += 1
                    continue
                if step["type"] == "command":
                    if not run["project_id"]:
                        step_state["status"] = "failed"
                        step_state["error"] = "Command step requires an assigned project."
                        step_state["finished_at"] = utc_now()
                        _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                        return
                    try:
                        terminal_run = await execute_command(
                            run["project_id"],
                            step["command"],
                            timeout_seconds=step["timeout_seconds"],
                            approval_id=approval_id,
                        )
                    except (TerminalApprovalRequiredError, SandboxUnavailableError, TerminalError) as exc:
                        step_state["status"] = "failed"
                        step_state["error"] = str(exc)
                        step_state["finished_at"] = utc_now()
                        _finalize_failure(run_id, workflow, run, steps, state, f"Command step '{step['title']}' failed: {exc}")
                        return
                    step_state["finished_at"] = utc_now()
                    step_state["output"] = {
                        **(step_state.get("output") or {}),
                        "terminal_run_id": terminal_run["id"],
                        "exit_code": terminal_run["exit_code"],
                        "timed_out": terminal_run["timed_out"],
                        "duration_ms": terminal_run["duration_ms"],
                        "stdout": truncate(terminal_run["stdout"], 4000),
                        "stderr": truncate(terminal_run["stderr"], 4000),
                        "summary": f"Command exited with code {terminal_run['exit_code']} ({terminal_run['status']}).",
                    }
                    if terminal_run["status"] == "completed" or (step.get("allow_failure") and not terminal_run["timed_out"]):
                        step_state["status"] = "completed"
                        step_state["error"] = ""
                        _persist_state(run_id, state, status="running")
                        index += 1
                        continue
                    step_state["status"] = "failed"
                    step_state["error"] = terminal_run["error"] or f"Command exited with code {terminal_run['exit_code']}."
                    _persist_state(run_id, state, status="running")
                    _mark_remaining_skipped(state, index + 1, "Workflow stopped after command step failed.")
                    _finalize_failure(run_id, workflow, run, steps, state, f"Command step '{step['title']}' failed: {step_state['error']}")
                    return
                step_state["status"] = "failed"
                step_state["error"] = f"Unsupported awaited step type: {step['type']}"
                _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                return

            step_state["status"] = "running"
            step_state["attempts"] = int(step_state.get("attempts", 0)) + 1
            step_state["started_at"] = utc_now()
            step_state["error"] = ""
            progress = f"Running step {index + 1}/{len(steps)}: {step['title']}"
            _persist_state(
                run_id,
                state,
                status="running",
                summary=progress,
                report={"run_id": run_id, "workflow_id": workflow["id"], "workflow_name": workflow["name"], "steps": _report_steps(steps, state), "summary": progress},
            )

            if step["type"] == "agent":
                variables = _context_variables(run, workflow, steps, state, index)
                dependencies = [
                    {
                        "role": item.get("role") or "previous",
                        "title": item["title"],
                        "status": item["status"],
                        "summary": item["summary"],
                    }
                    for item in variables["steps"].values()
                ]
                try:
                    result = await run_agent_task(
                        step["role"],
                        workflow["description"] or workflow["name"],
                        step["title"],
                        step["instructions"],
                        project_id=run["project_id"],
                        project_name=project_name,
                        workflow_run_id=run_id,
                        dependencies=dependencies,
                        acceptance_criteria=[],
                        max_tokens=step.get("max_tokens", 1400),
                    )
                except AgentExecutionError as exc:
                    step_state["status"] = "failed"
                    step_state["error"] = redact_text(str(exc))[:1200]
                    step_state["finished_at"] = utc_now()
                    _mark_remaining_skipped(state, index + 1, "Workflow stopped after agent step failed.")
                    _finalize_failure(run_id, workflow, run, steps, state, f"Agent step '{step['title']}' failed: {step_state['error']}")
                    return
                output = result["output"]
                step_output: dict[str, Any] = {
                    "summary": output.get("summary", ""),
                    "findings": output.get("findings", []),
                    "assumptions": output.get("assumptions", []),
                    "verification": output.get("verification", []),
                    "verdict": output.get("verdict", "not_applicable"),
                    "parsed": output.get("parsed", False),
                    "agent_run_id": result["agent_run_id"],
                    "provider_id": result["provider_id"],
                    "model": result["model"],
                    "usage": result["usage"],
                }
                files = output.get("files", [])
                if files:
                    try:
                        proposal = create_proposal(
                            run["project_id"],
                            f"{workflow['name']}: {step['title']} ({step['role']})",
                            files,
                            summary=truncate(f"[workflow run {run_id}] {output.get('summary', '')}", 2000),
                        )
                        step_output["proposal_id"] = proposal["id"]
                        step_output["files_proposed"] = len(proposal.get("changes", files))
                    except ProposalError as exc:
                        step_output["proposal_error"] = str(exc)
                step_state["output"] = step_output
                step_state["status"] = "completed"
                step_state["finished_at"] = utc_now()
                _persist_state(run_id, state, status="running")
                with get_connection() as connection:
                    record_audit(connection, "workflow.step.completed", run_id, f"step={step['key']} type=agent role={step['role']}")
                index += 1
                continue

            if step["type"] == "condition":
                rule = step["rule"]
                variables = _context_variables(run, workflow, steps, state, index)
                passed, actual = evaluate_condition(rule, variables)
                step_state["output"] = {
                    "passed": passed,
                    "summary": f"Condition '{rule['path']}' {rule['operator']} {'matched' if passed else 'did not match'} (resolved: {truncate(repr(actual), 120)}).",
                    "resolved_value": truncate(repr(actual), 300),
                }
                if passed:
                    step_state["status"] = "completed"
                    step_state["finished_at"] = utc_now()
                    _persist_state(run_id, state, status="running")
                    index += 1
                    continue
                on_false = rule.get("on_false", "stop")
                if on_false == "continue":
                    step_state["status"] = "completed"
                    step_state["finished_at"] = utc_now()
                    _persist_state(run_id, state, status="running")
                    index += 1
                    continue
                if on_false == "stop":
                    step_state["status"] = "completed"
                    step_state["finished_at"] = utc_now()
                    _mark_remaining_skipped(state, index + 1, "Stopped by condition step.")
                    _finalize_success(run_id, workflow, run, steps, state, notes=f"Stopped by condition step '{step['title']}'.")
                    return
                step_state["status"] = "failed"
                step_state["error"] = f"Condition '{rule['path']}' evaluated false and is configured to fail the workflow."
                step_state["finished_at"] = utc_now()
                _mark_remaining_skipped(state, index + 1, "Workflow stopped after condition failed.")
                _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                return

            if step["type"] == "approval_gate":
                approval = create_approval(
                    "workflow_gate",
                    run_id,
                    payload=_gate_payload(run_id, step),
                    reason=step.get("message") or f"Approve gate '{step['title']}' to continue workflow '{workflow['name']}'.",
                    requested_by="workflow",
                )
                step_state["status"] = "awaiting_approval"
                step_state["output"] = {
                    "approval_id": approval["id"],
                    "message": step.get("message", ""),
                    "summary": f"Waiting for approval gate '{step['title']}'.",
                }
                _persist_state(
                    run_id,
                    state,
                    status="awaiting_approval",
                    summary=f"Waiting for approval at step '{step['title']}' (approval {approval['id']}).",
                    report={"run_id": run_id, "workflow_id": workflow["id"], "workflow_name": workflow["name"], "steps": _report_steps(steps, state)},
                )
                with get_connection() as connection:
                    record_audit(connection, "workflow.gate.waiting", run_id, f"step={step['key']} approval={approval['id']}")
                return

            if step["type"] == "command":
                if not run["project_id"]:
                    step_state["status"] = "failed"
                    step_state["error"] = "Command step requires an assigned project."
                    step_state["finished_at"] = utc_now()
                    _mark_remaining_skipped(state, index + 1, "Workflow stopped after step failed.")
                    _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                    return
                sandbox = detect_sandbox()
                if not sandbox["available"]:
                    step_state["status"] = "failed"
                    step_state["error"] = sandbox["reason"]
                    step_state["finished_at"] = utc_now()
                    _mark_remaining_skipped(state, index + 1, "Workflow stopped because the terminal sandbox is unavailable.")
                    _finalize_failure(run_id, workflow, run, steps, state, f"Command step '{step['title']}' cannot run: {sandbox['reason']}")
                    return
                try:
                    payload = build_approval_payload(run["project_id"], step["command"], step["timeout_seconds"])
                except TerminalError as exc:
                    step_state["status"] = "failed"
                    step_state["error"] = str(exc)
                    step_state["finished_at"] = utc_now()
                    _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
                    return
                approval = create_approval(
                    "terminal_command",
                    run["project_id"],
                    payload=payload,
                    reason=step.get("message") or f"Workflow '{workflow['name']}' requests permission to run a sandboxed command for step '{step['title']}'.",
                    requested_by="workflow",
                )
                step_state["status"] = "awaiting_approval"
                step_state["output"] = {
                    "approval_id": approval["id"],
                    "command": step["command"],
                    "summary": f"Waiting for command approval for step '{step['title']}'.",
                }
                _persist_state(
                    run_id,
                    state,
                    status="awaiting_approval",
                    summary=f"Waiting for command approval at step '{step['title']}' ({approval['id']}).",
                    report={"run_id": run_id, "workflow_id": workflow["id"], "workflow_name": workflow["name"], "steps": _report_steps(steps, state)},
                )
                with get_connection() as connection:
                    record_audit(connection, "workflow.command.waiting", run_id, f"step={step['key']} approval={approval['id']}")
                return

            step_state["status"] = "failed"
            step_state["error"] = f"Unsupported step type: {step['type']}"
            _finalize_failure(run_id, workflow, run, steps, state, step_state["error"])
            return

        _finalize_success(run_id, workflow, run, steps, state)
    except asyncio.CancelledError:
        _handle_cancellation(run_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Unexpected workflow failure for run %s", run_id)
        try:
            with get_connection() as connection:
                row = connection.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
                workflow_row = connection.execute("SELECT * FROM workflows WHERE id = ?", (row["workflow_id"],)).fetchone() if row else None
            if row is not None and row["status"] not in FINAL_STATUSES and workflow_row is not None:
                run = _run_from_row(row)
                workflow = _workflow_from_row(workflow_row)
                steps = workflow["steps"]
                state = run["steps_state"] or [
                    {"key": step["key"], "type": step["type"], "title": step["title"], "status": "pending", "attempts": 0, "started_at": None, "finished_at": None, "output": {}, "error": ""}
                    for step in steps
                ]
                _finalize_failure(run_id, workflow, run, steps, state, f"{type(exc).__name__}: {exc}")
        except Exception:
            logger.exception("Failed to finalize failed workflow run %s", run_id)


def _handle_cancellation(run_id: str) -> None:
    try:
        with get_connection() as connection:
            row = connection.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["status"] in FINAL_STATUSES:
                return
            state = json_loads(row["steps_state_json"], [])
            now = utc_now()
            for item in state:
                if item["status"] in {"running", "awaiting_approval"}:
                    item["status"] = "cancelled"
                    item["error"] = "Cancelled by user."
                    item["finished_at"] = now
                elif item["status"] == "pending":
                    item["status"] = "skipped"
                    item["error"] = "Run cancelled."
                    item["finished_at"] = now
            connection.execute(
                "UPDATE workflow_runs SET status = 'cancelled', steps_state_json = ?, error = 'Cancelled by user.', updated_at = ?, finished_at = ? WHERE id = ?",
                (json_dumps(state), now, now, run_id),
            )
            for item in state:
                approval_id = item.get("output", {}).get("approval_id")
                if approval_id:
                    connection.execute(
                        "UPDATE approvals SET status = 'expired', decision_note = 'Workflow run cancelled.', decided_at = ? WHERE id = ? AND status = 'pending'",
                        (now, approval_id),
                    )
            record_audit(connection, "workflow.run.cancelled", run_id, "Cancelled by user.")
    except Exception:
        logger.exception("Failed to record workflow cancellation for %s", run_id)


async def cancel_workflow_run(run_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = _require_workflow_run_row(connection, run_id)
    if row["status"] in FINAL_STATUSES:
        return get_workflow_run(run_id)
    task = _active.get(run_id)
    if task is not None and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=8)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    _handle_cancellation(run_id)
    return get_workflow_run(run_id)


async def process_pending_workflow_approvals(run_id: str | None = None) -> int:
    """Resume workflow runs whose gate/command approvals were decided externally."""
    with get_connection() as connection:
        if run_id:
            rows = connection.execute(
                "SELECT id FROM workflow_runs WHERE status = 'awaiting_approval' AND id = ?",
                (run_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id FROM workflow_runs WHERE status = 'awaiting_approval'"
            ).fetchall()
    resumed = 0
    for row in rows:
        run_id = row["id"]
        if run_id in _active and not _active[run_id].done():
            continue
        with get_connection() as connection:
            run_row = connection.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
        if run_row is None:
            continue
        state = json_loads(run_row["steps_state_json"], [])
        waiting = next((item for item in state if item["status"] == "awaiting_approval"), None)
        approval_id = (waiting or {}).get("output", {}).get("approval_id")
        if not approval_id:
            continue
        approval = get_approval(approval_id)
        if approval is None or approval["status"] == "pending":
            continue
        with get_connection() as connection:
            cursor = connection.execute(
                "UPDATE workflow_runs SET status = 'running', updated_at = ? WHERE id = ? AND status = 'awaiting_approval'",
                (utc_now(), run_id),
            )
            claimed = cursor.rowcount > 0
        if not claimed:
            continue
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            with get_connection() as connection:
                connection.execute(
                    "UPDATE workflow_runs SET status = 'awaiting_approval' WHERE id = ? AND status = 'running'", (run_id,)
                )
            continue
        _active[run_id] = loop.create_task(_execute_workflow_run(run_id), name=f"nexus-workflow-{run_id}")

        def _cleanup(_: asyncio.Task[Any], run_key: str = run_id) -> None:
            task = _active.get(run_key)
            if task is not None and task.done():
                _active.pop(run_key, None)

        _active[run_id].add_done_callback(_cleanup)
        resumed += 1
    return resumed


def maybe_run_scheduled_workflows() -> int:
    if get_setting("system.global_stop", False):
        return 0
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM workflows WHERE schedule_json LIKE '%\"enabled\": true%' OR schedule_json LIKE '%\"enabled\":true%'"
        ).fetchall()
    started = 0
    for row in rows:
        schedule = _normalize_schedule(json_loads(row["schedule_json"], {}))
        if not schedule["enabled"]:
            continue
        with get_connection() as connection:
            last = connection.execute(
                "SELECT created_at FROM workflow_runs WHERE workflow_id = ? ORDER BY created_at DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            active = connection.execute(
                "SELECT COUNT(*) AS count FROM workflow_runs WHERE workflow_id = ? AND status IN ('queued', 'running', 'awaiting_approval')",
                (row["id"],),
            ).fetchone()["count"]
        if active:
            continue
        reference = datetime.fromisoformat(last["created_at"]) if last else datetime.fromisoformat(row["updated_at"])
        if now - reference < timedelta(minutes=schedule["interval_minutes"]):
            continue
        try:
            start_workflow_run(row["id"], context={"trigger": "schedule"}, trigger="schedule")
            started += 1
        except (WorkflowError, WorkflowLimitError):
            continue
    return started


async def workflow_scheduler_loop(stop_event: asyncio.Event, *, tick_seconds: float = 2.0, schedule_every: int = 15) -> None:
    counter = 0
    try:
        while not stop_event.is_set():
            try:
                await process_pending_workflow_approvals()
            except Exception:
                logger.exception("Workflow approval poll failed")
            counter += 1
            if counter % schedule_every == 0:
                try:
                    await asyncio.to_thread(maybe_run_scheduled_workflows)
                except Exception:
                    logger.exception("Scheduled workflow check failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=tick_seconds)
            except asyncio.TimeoutError:
                continue
    except asyncio.CancelledError:
        return


async def cancel_all_workflow_runs() -> int:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM workflow_runs WHERE status IN ('queued', 'running', 'awaiting_approval')"
        ).fetchall()
    count = 0
    for row in rows:
        await cancel_workflow_run(row["id"])
        count += 1
    return count


WORKFLOW_INTERRUPTED_MESSAGE = "Interrupted by a runtime restart before the workflow finished."


def recover_stale_workflow_runs() -> int:
    """Fail workflow runs left queued/running by a crashed process.

    Called once at startup. Runs in 'awaiting_approval' are deliberately left
    untouched: their asyncio task died with the process, but the gate approval
    is still pending in the database, so process_pending_workflow_approvals can
    resume them after the decision (or resume them once decided externally).
    """
    now = utc_now()
    recovered = 0
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, steps_state_json FROM workflow_runs WHERE status IN ('queued', 'running')"
        ).fetchall()
        for row in rows:
            run_id = row["id"]
            state = json_loads(row["steps_state_json"], [])
            for item in state:
                status = item.get("status")
                if status in {"running", "awaiting_approval"}:
                    item["status"] = "failed"
                    item["error"] = WORKFLOW_INTERRUPTED_MESSAGE
                    item["finished_at"] = now
                elif status == "pending":
                    item["status"] = "skipped"
                    item["error"] = "Workflow interrupted by a runtime restart before this step ran."
                    item["finished_at"] = now
            cursor = connection.execute(
                """
                UPDATE workflow_runs SET status = 'failed', steps_state_json = ?, error = ?, updated_at = ?, finished_at = ?
                WHERE id = ? AND status IN ('queued', 'running')
                """,
                (json_dumps(state), WORKFLOW_INTERRUPTED_MESSAGE, now, now, run_id),
            )
            if cursor.rowcount == 0:
                continue
            for item in state:
                approval_id = (item.get("output") or {}).get("approval_id")
                if approval_id:
                    connection.execute(
                        "UPDATE approvals SET status = 'expired', decision_note = 'Workflow run ended after a runtime restart.', decided_at = ? WHERE id = ? AND status = 'pending'",
                        (now, approval_id),
                    )
            connection.execute(
                "UPDATE approvals SET status = 'expired', decision_note = 'Workflow run ended after a runtime restart.', decided_at = ? WHERE kind = 'workflow_gate' AND subject_id = ? AND status = 'pending'",
                (now, run_id),
            )
            connection.execute(
                "UPDATE agent_runs SET status = 'failed', error = ?, finished_at = ? WHERE workflow_run_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                (WORKFLOW_INTERRUPTED_MESSAGE, now, run_id),
            )
            record_audit(connection, "workflow.run.recovered", run_id, WORKFLOW_INTERRUPTED_MESSAGE)
            recovered += 1
    if recovered:
        logger.info("Recovered %s stale workflow run(s) left by a runtime crash.", recovered)
    return recovered


def active_workflow_run_ids() -> list[str]:
    return [run_id for run_id, task in _active.items() if not task.done()]
