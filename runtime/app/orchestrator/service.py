"""Autonomous run orchestration: planning, agent execution, proposals, and reporting."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from app.agents.runner import AgentExecutionError, run_agent_task
from app.auth.principal import owner_scope_id
from app.chats.service import ChatNotFoundError, get_chat
from app.providers.errors import ProviderError
from app.core.audit import record_audit
from app.core.settings import get_setting
from app.core.utils import json_dumps, json_loads, new_id, redact_text, truncate, utc_now
from app.database.connection import get_connection
from app.memory.service import add_memory
from app.orchestrator.planner import MODE_FULL, VALID_MODES, build_plan
from app.projects.service import ProjectNotFoundError, get_project
from app.proposals.service import ProposalError, create_proposal, get_proposal

logger = logging.getLogger(__name__)

FINAL_RUN_STATUSES = {"completed", "failed", "cancelled"}
MAX_ACTIVE_RUNS = 3
MAX_RUNS_RETURNED = 100
MAX_TASK_ATTEMPTS = 3
TASK_RETRY_BASE_DELAY_SECONDS = 0.5
DEFAULT_MAX_PARALLEL_TASKS = 4


def _max_parallel_tasks() -> int:
    """Cap for concurrent tasks within a wave (NEXUS_MAX_PARALLEL_TASKS, 1-8)."""
    raw = os.getenv("NEXUS_MAX_PARALLEL_TASKS", "").strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_PARALLEL_TASKS
    except ValueError:
        value = DEFAULT_MAX_PARALLEL_TASKS
    return max(1, min(value, 8))

_active: dict[str, asyncio.Task[Any]] = {}
_cancel_requested: set[str] = set()


class OrchestratorError(Exception):
    """Base error for run orchestration."""


class RunNotFoundError(OrchestratorError):
    """Raised when a run does not exist."""


class RunValidationError(OrchestratorError):
    """Raised for invalid run requests."""


class TooManyRunsError(OrchestratorError):
    """Raised when too many runs are active at once."""


def _require_project_scope(project_id: str | None, message: str = "Run not found.") -> None:
    if owner_scope_id() is None:
        return
    if not project_id:
        raise RunNotFoundError(message)
    try:
        get_project(project_id)
    except ProjectNotFoundError as exc:
        raise RunNotFoundError(message) from exc


def _run_from_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "chat_id": row["chat_id"],
        "goal": row["goal"],
        "title": row["title"],
        "status": row["status"],
        "summary": row["summary"],
        "report": json_loads(row["report_json"], {}),
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "active": row["id"] in _active and not _active[row["id"]].done(),
    }


def _task_from_row(row: Any) -> dict[str, Any]:
    contract = json_loads(row["contract_json"], {})
    result = json_loads(row["result_json"], {})
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "seq": row["seq"],
        "key": contract.get("key"),
        "title": row["title"],
        "description": row["description"],
        "role": row["role"],
        "status": row["status"],
        "dependencies": json_loads(row["dependencies_json"], []),
        "assigned_provider": row["assigned_provider"],
        "assigned_model": row["assigned_model"],
        "attempt": row["attempt"],
        "max_attempts": row["max_attempts"],
        "acceptance_criteria": contract.get("acceptance_criteria", []),
        "result": result,
        "error": row["error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def _event(
    connection: Any,
    run_id: str,
    type_: str,
    message: str,
    *,
    task_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        "INSERT INTO task_events (run_id, task_id, type, message, data_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, task_id, type_, message, json_dumps(data or {}), utc_now()),
    )


def _title_from_goal(goal: str) -> str:
    first_line = next((line.strip() for line in goal.splitlines() if line.strip()), goal.strip())
    cleaned = " ".join(first_line.split())
    return truncate(cleaned, 80) or "Autonomous task"


def create_run(project_id: str, goal: str, mode: str = MODE_FULL, *, chat_id: str | None = None, model_mode: str = "free") -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise RunValidationError("Global emergency stop is active. Resume execution in Security Center before starting a run.")
    clean_goal = goal.strip()
    if len(clean_goal) < 4:
        raise RunValidationError("Describe the goal in at least a few words.")
    if len(clean_goal) > 4000:
        raise RunValidationError("Goal must be 4000 characters or fewer.")
    if model_mode not in {"free", "pro"}:
        raise RunValidationError("Model mode must be free or pro.")
    if mode not in VALID_MODES:
        raise RunValidationError(f"Mode must be one of: {', '.join(VALID_MODES)}.")
    try:
        project = get_project(project_id)
    except ProjectNotFoundError as exc:
        raise RunValidationError(f"Project not found: {project_id}") from exc
    if sum(1 for task in _active.values() if not task.done()) >= MAX_ACTIVE_RUNS:
        raise TooManyRunsError(f"At most {MAX_ACTIVE_RUNS} autonomous runs can execute at once. Wait for one to finish or cancel it.")
    try:
        plan = build_plan(clean_goal, mode)
    except ValueError as exc:
        raise RunValidationError(str(exc)) from exc
    if not plan:
        raise RunValidationError("The planner did not produce any tasks for this goal.")

    run_id = new_id()
    now = utc_now()
    key_to_id = {planned.key: new_id() for planned in plan}
    title = _title_from_goal(clean_goal)
    if chat_id:
        try:
            get_chat(chat_id)
        except ChatNotFoundError:
            chat_id = None
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO task_runs (id, project_id, chat_id, goal, title, status, summary, report_json, error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'queued', '', '{}', '', ?, ?)
            """,
            (run_id, project_id, chat_id, clean_goal, title, now, now),
        )
        for index, planned in enumerate(plan, start=1):
            dependency_ids = [key_to_id[key] for key in planned.depends_on if key in key_to_id]
            contract = {
                "key": planned.key,
                "acceptance_criteria": planned.acceptance_criteria,
                "planned_dependencies": planned.depends_on,
            }
            connection.execute(
                """
                INSERT INTO tasks (
                    id, run_id, seq, title, description, role, status, dependencies_json,
                    contract_json, result_json, error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, '{}', '', ?, ?)
                """,
                (
                    key_to_id[planned.key],
                    run_id,
                    index,
                    planned.title,
                    planned.description,
                    planned.role,
                    json_dumps(dependency_ids),
                    json_dumps(contract),
                    now,
                    now,
                ),
            )
        _event(
            connection,
            run_id,
            "run_created",
            f"Queued {len(plan)}-task {mode} run for project '{project['name']}'.",
            data={"mode": mode, "model_mode": model_mode, "task_count": len(plan), "roles": [item.role for item in plan]},
        )
        record_audit(connection, "run.create", run_id, f"project={project_id} mode={mode} model_mode={model_mode} tasks={len(plan)}")
    _launch(run_id)
    return get_run(run_id)


def _launch(run_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    existing = _active.get(run_id)
    if existing is not None and not existing.done():
        return
    task = loop.create_task(_execute_run(run_id), name=f"nexus-run-{run_id}")
    _active[run_id] = task

    def _cleanup(_: asyncio.Task[Any]) -> None:
        if _active.get(run_id) is task:
            _active.pop(run_id, None)
        _cancel_requested.discard(run_id)

    task.add_done_callback(_cleanup)


def _mark_tasks_cancelled(run_id: str, *, statuses: tuple[str, ...] = ("pending", "running")) -> None:
    now = utc_now()
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT id FROM tasks WHERE run_id = ? AND status IN ({','.join('?' for _ in statuses)})",
            (run_id, *statuses),
        ).fetchall()
        for row in rows:
            connection.execute(
                "UPDATE tasks SET status = 'cancelled', error = 'Cancelled by user.', updated_at = ?, finished_at = ? WHERE id = ?",
                (now, now, row["id"]),
            )
            _event(connection, run_id, "task_cancelled", "Task was cancelled before completion.", task_id=row["id"])


def _finalize_run(
    run_id: str,
    status: str,
    *,
    summary: str,
    report: dict[str, Any],
    error: str = "",
) -> None:
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE task_runs SET status = ?, summary = ?, report_json = ?, error = ?, updated_at = ?, finished_at = ?
            WHERE id = ?
            """,
            (status, summary, json_dumps(report), error, now, now, run_id),
        )
        event_type = {
            "completed": "run_completed",
            "failed": "run_failed",
            "cancelled": "run_cancelled",
        }.get(status, "run_updated")
        _event(connection, run_id, event_type, summary or error or f"Run {status}.", data={"status": status})
        record_audit(connection, f"run.{status}", run_id, truncate(summary or error, 500))


def _record_run_memory(run: dict[str, Any], status: str, summary: str, report: dict[str, Any]) -> None:
    project_id = run.get("project_id")
    if not project_id:
        return
    lines = [f"Status: {status}", f"Mode: {run.get('mode', report.get('mode', 'full'))}", f"Summary: {summary}"]
    for item in report.get("task_summaries", []):
        lines.append(f"\n[{item.get('role')}] {item.get('title')} ({item.get('status')}): {item.get('summary')}")
    for proposal in report.get("proposals", []):
        lines.append(f"\nProposal {proposal.get('id')} ({proposal.get('status')}): {proposal.get('title')} -> {', '.join(proposal.get('paths', []))}")
    try:
        add_memory(
            project_id,
            f"Run: {run.get('title', 'Autonomous task')}",
            "\n".join(lines)[:100_000],
            kind="task_summary",
            tags=["orchestrator", status],
            source=f"run:{run.get('id', report.get('run_id', ''))}",
        )
    except Exception:  # pragma: no cover - memory persistence should not fail a run
        logger.exception("Failed to persist run memory for %s", run.get("id"))


async def _execute_run(run_id: str) -> None:
    try:
        with get_connection() as connection:
            run_row = connection.execute("SELECT * FROM task_runs WHERE id = ?", (run_id,)).fetchone()
            if run_row is None:
                return
            run = _run_from_row(run_row)
        if run["status"] not in {"queued", "running"}:
            return
        project: dict[str, Any] | None = None
        if run["project_id"]:
            try:
                project = get_project(run["project_id"])
            except ProjectNotFoundError:
                project = None
        now = utc_now()
        with get_connection() as connection:
            connection.execute(
                "UPDATE task_runs SET status = 'running', started_at = COALESCE(started_at, ?), updated_at = ? WHERE id = ?",
                (now, now, run_id),
            )
            _event(connection, run_id, "run_started", "Run started: agents are executing the planned tasks.")

        with get_connection() as connection:
            task_rows = connection.execute("SELECT * FROM tasks WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
        tasks = [_task_from_row(row) for row in task_rows]
        tasks_by_id = {task["id"]: task for task in tasks}
        plan_mode = None
        model_mode = "free"
        with get_connection() as connection:
            created_event = connection.execute(
                "SELECT data_json FROM task_events WHERE run_id = ? AND type = 'run_created' ORDER BY id LIMIT 1", (run_id,)
            ).fetchone()
        if created_event:
            created_data = json_loads(created_event["data_json"], {})
            plan_mode = created_data.get("mode")
            model_mode = created_data.get("model_mode", "free")

        report: dict[str, Any] = {
            "run_id": run_id,
            "goal": run["goal"],
            "mode": plan_mode or MODE_FULL,
            "model_mode": model_mode,
            "project_id": run["project_id"],
            "task_summaries": [],
            "proposals": [],
            "verification": [],
            "files_proposed": 0,
        }
        failure_error = ""

        async def _execute_one(task: dict[str, Any]) -> str:
            """Run one task with bounded retries.

            Returns "" on success or the final failure message. Retryable
            provider failures (rate limit, server error, timeout, network)
            are retried up to MAX_TASK_ATTEMPTS with exponential backoff;
            non-retryable errors (policy, budget, contract) fail immediately.
            """
            dependencies = [tasks_by_id[dep] for dep in task["dependencies"] if dep in tasks_by_id]
            last_message = ""
            for attempt in range(1, MAX_TASK_ATTEMPTS + 1):
                if run_id in _cancel_requested:
                    raise asyncio.CancelledError()
                now = utc_now()
                with get_connection() as connection:
                    connection.execute(
                        "UPDATE tasks SET status = 'running', attempt = attempt + 1, started_at = COALESCE(started_at, ?), updated_at = ?, error = '' WHERE id = ?",
                        (now, now, task["id"]),
                    )
                    _event(
                        connection,
                        run_id,
                        "task_started",
                        f"{task['role']} started: {task['title']}"
                        + (f" (attempt {attempt}/{MAX_TASK_ATTEMPTS})" if attempt > 1 else ""),
                        task_id=task["id"],
                        data={"role": task["role"], "attempt": attempt},
                    )
                dep_context = [
                    {
                        "role": dep["role"],
                        "title": dep["title"],
                        "status": dep["status"],
                        "summary": dep["result"].get("summary", ""),
                        "findings": dep["result"].get("findings", []),
                        "assumptions": dep["result"].get("assumptions", []),
                        "verification": dep["result"].get("verification", []),
                        "proposed_paths": dep["result"].get("proposed_paths", []),
                        "proposal_id": dep["result"].get("proposal_id"),
                    }
                    for dep in dependencies
                ]
                try:
                    agent_result = await run_agent_task(
                        task["role"],
                        run["goal"],
                        task["title"],
                        task["description"],
                        project_id=run["project_id"],
                        project_name=project["name"] if project else None,
                        run_id=run_id,
                        task_id=task["id"],
                        dependencies=dep_context,
                        acceptance_criteria=task["acceptance_criteria"],
                        model_mode=model_mode,
                    )
                except AgentExecutionError as exc:
                    message = redact_text(str(exc))[:1500]
                    last_message = message
                    cause = exc.__cause__
                    retryable = isinstance(cause, ProviderError) and cause.retryable
                    if retryable and attempt < MAX_TASK_ATTEMPTS:
                        delay = TASK_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1))
                        with get_connection() as connection:
                            _event(
                                connection,
                                run_id,
                                "task_retry",
                                f"{task['role']} attempt {attempt} failed, retrying in {delay:.1f}s: {message}",
                                task_id=task["id"],
                                data={"role": task["role"], "attempt": attempt, "delay_seconds": delay, "error": message},
                            )
                        await asyncio.sleep(delay)
                        continue
                    now = utc_now()
                    with get_connection() as connection:
                        connection.execute(
                            "UPDATE tasks SET status = 'failed', error = ?, updated_at = ?, finished_at = ? WHERE id = ?",
                            (message, now, now, task["id"]),
                        )
                        _event(
                            connection,
                            run_id,
                            "task_failed",
                            f"{task['role']} failed: {message}",
                            task_id=task["id"],
                            data={"error": message, "attempts": attempt},
                        )
                    task["status"] = "failed"
                    task["error"] = message
                    report["task_summaries"].append(
                        {"task_id": task["id"], "role": task["role"], "title": task["title"], "status": "failed", "summary": message, "verdict": "not_applicable"}
                    )
                    return message

                output = agent_result["output"]
                files = output.get("files", [])
                proposal_info: dict[str, Any] | None = None
                proposal_error = ""
                if files:
                    try:
                        proposal = create_proposal(
                            run["project_id"],
                            f"{task['title']} ({agent_result['role']})",
                            files,
                            summary=truncate(output.get("summary", ""), 2000),
                            run_id=run_id,
                            task_id=task["id"],
                        )
                        proposal_info = {
                            "id": proposal["id"],
                            "title": proposal["title"],
                            "status": proposal["status"],
                            "files": len(proposal.get("changes", files)),
                            "paths": [item["path"] for item in proposal.get("changes", [])][:20],
                            "task_id": task["id"],
                            "role": agent_result["role"],
                        }
                        report["proposals"].append(proposal_info)
                        report["files_proposed"] += len(proposal.get("changes", []))
                    except ProposalError as exc:
                        proposal_error = str(exc)
                        with get_connection() as connection:
                            _event(
                                connection,
                                run_id,
                                "proposal_skipped",
                                f"Proposed files from {task['role']} were not saved: {proposal_error}",
                                task_id=task["id"],
                            )
                result_payload: dict[str, Any] = {
                    "summary": output.get("summary", ""),
                    "findings": output.get("findings", []),
                    "assumptions": output.get("assumptions", []),
                    "verification": output.get("verification", []),
                    "verdict": output.get("verdict", "not_applicable"),
                    "parsed": output.get("parsed", False),
                    "files_count": len(files),
                    "proposed_paths": proposal_info.get("paths", []) if proposal_info else [],
                    "proposal_id": proposal_info["id"] if proposal_info else None,
                    "proposal_error": proposal_error,
                    "usage": output.get("usage", {}),
                    "agent_run_id": agent_result["agent_run_id"],
                    "latency_ms": output.get("latency_ms", 0),
                }
                now = utc_now()
                with get_connection() as connection:
                    connection.execute(
                        """
                        UPDATE tasks SET status = 'completed', assigned_provider = ?, assigned_model = ?, result_json = ?, error = '',
                            updated_at = ?, finished_at = ? WHERE id = ?
                        """,
                        (
                            agent_result["provider_id"],
                            agent_result["model"],
                            json_dumps(result_payload),
                            now,
                            now,
                            task["id"],
                        ),
                    )
                    message = f"{task['role']} completed: {task['title']}"
                    if proposal_info:
                        message += f" — proposal {proposal_info['id']} awaiting review"
                    _event(
                        connection,
                        run_id,
                        "task_completed",
                        message,
                        task_id=task["id"],
                        data={
                            "role": task["role"],
                            "verdict": result_payload["verdict"],
                            "proposal_id": result_payload["proposal_id"],
                            "files_count": len(files),
                        },
                    )
                    _event(
                        connection,
                        run_id,
                        "info",
                        f"{task['role']} answered with {agent_result['provider_id']}/{agent_result['model']}"
                        + ("" if output.get("parsed") else " (unstructured output — parsed as plain summary)"),
                        task_id=task["id"],
                        data={"provider_id": agent_result["provider_id"], "model": agent_result["model"], "parsed": output.get("parsed", False)},
                    )
                task["status"] = "completed"
                task["result"] = result_payload
                report["task_summaries"].append(
                    {
                        "task_id": task["id"],
                        "role": task["role"],
                        "title": task["title"],
                        "status": "completed",
                        "summary": truncate(output.get("summary", ""), 1500),
                        "verdict": result_payload["verdict"],
                        "provider_id": agent_result["provider_id"],
                        "model": agent_result["model"],
                        "proposal_id": result_payload["proposal_id"],
                        "findings": output.get("findings", [])[:10],
                        "assumptions": output.get("assumptions", [])[:8],
                    }
                )
                for item in output.get("verification", []):
                    report["verification"].append(
                        {
                            "role": task["role"],
                            "item": item.get("item", ""),
                            "status": item.get("status", "not_tested"),
                            "detail": item.get("detail", ""),
                        }
                    )
                return ""
            return last_message

        # Wave scheduler: tasks whose dependencies are all completed run
        # concurrently (bounded by NEXUS_MAX_PARALLEL_TASKS); dependent tasks
        # start in a later wave. A failed wave stops further waves.
        pending_ids = {task["id"] for task in tasks}
        while pending_ids:
            if run_id in _cancel_requested:
                raise asyncio.CancelledError()
            wave: list[dict[str, Any]] = []
            for task in tasks:
                if task["id"] not in pending_ids or task["status"] != "pending":
                    continue
                dependencies = [tasks_by_id[dep] for dep in task["dependencies"] if dep in tasks_by_id]
                if all(dep["status"] == "completed" for dep in dependencies):
                    wave.append(task)
            if not wave:
                # Nothing runnable: remaining tasks are blocked by deps that
                # never completed (defensive; normally handled by failure path).
                for task in tasks:
                    if task["id"] not in pending_ids or task["status"] != "pending":
                        continue
                    dependencies = [tasks_by_id[dep] for dep in task["dependencies"] if dep in tasks_by_id]
                    unmet = [dep for dep in dependencies if dep["status"] != "completed"]
                    now = utc_now()
                    message = "Skipped because dependency task(s) did not complete: " + ", ".join(
                        f"{dep['role']} ({dep['status']})" for dep in unmet
                    )
                    with get_connection() as connection:
                        connection.execute(
                            "UPDATE tasks SET status = 'skipped', error = ?, updated_at = ?, finished_at = ? WHERE id = ?",
                            (message, now, now, task["id"]),
                        )
                        _event(connection, run_id, "task_skipped", message, task_id=task["id"])
                    task["status"] = "skipped"
                    pending_ids.discard(task["id"])
                break
            wave = wave[: _max_parallel_tasks()]
            outcomes = await asyncio.gather(*(_execute_one(task) for task in wave), return_exceptions=True)
            for task, outcome in zip(wave, outcomes):
                pending_ids.discard(task["id"])
                if isinstance(outcome, BaseException):
                    raise outcome
                if outcome:
                    failure_error = failure_error or f"Task '{task['title']}' ({task['role']}) failed: {outcome}"
            if failure_error:
                break

        if failure_error:
            now_skip = utc_now()
            with get_connection() as connection:
                pending_rows = connection.execute(
                    "SELECT id FROM tasks WHERE run_id = ? AND status = 'pending'", (run_id,)
                ).fetchall()
                for pending in pending_rows:
                    connection.execute(
                        "UPDATE tasks SET status = 'skipped', error = 'Skipped because an earlier task failed.', updated_at = ?, finished_at = ? WHERE id = ?",
                        (now_skip, now_skip, pending["id"]),
                    )
                    _event(connection, run_id, "task_skipped", "Skipped because an earlier task failed.", task_id=pending["id"])
            failed_count = sum(1 for task in tasks if task["status"] == "failed")
            with get_connection() as connection:
                pending_count = connection.execute(
                    "SELECT COUNT(*) AS count FROM tasks WHERE run_id = ? AND status = 'pending'", (run_id,)
                ).fetchone()["count"]
            summary = f"Run failed: {truncate(failure_error, 500)}"
            report["unfinished_tasks"] = pending_count
            report["failed_tasks"] = failed_count
            _finalize_run(run_id, "failed", summary=summary, report=report, error=truncate(failure_error, 1500))
            _record_run_memory(run, "failed", summary, report)
            return

        completed = sum(1 for task in tasks if task["status"] == "completed")
        proposal_count = len(report["proposals"])
        pending_proposals = sum(1 for item in report["proposals"] if item.get("status") == "pending")
        summary = f"{completed}/{len(tasks)} tasks completed."
        if proposal_count:
            summary += f" {proposal_count} proposal(s) saved for review ({pending_proposals} pending). Nothing was written to project files automatically."
        else:
            summary += " No file changes were proposed."
        report["completed_tasks"] = completed
        report["total_tasks"] = len(tasks)
        report["awaiting_review"] = pending_proposals
        _finalize_run(run_id, "completed", summary=summary, report=report)
        _record_run_memory(run, "completed", summary, report)
    except asyncio.CancelledError:
        with get_connection() as connection:
            row = connection.execute("SELECT status FROM task_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return
            previous = row["status"]
        if previous in FINAL_RUN_STATUSES:
            return
        _mark_tasks_cancelled(run_id)
        now = utc_now()
        with get_connection() as connection:
            report_row = connection.execute("SELECT report_json, goal, project_id, title FROM task_runs WHERE id = ?", (run_id,)).fetchone()
            report = json_loads(report_row["report_json"], {}) if report_row else {}
            report.setdefault("run_id", run_id)
            report["cancelled"] = True
        summary = "Run cancelled by user. No further agent tasks will execute."
        _finalize_run(run_id, "cancelled", summary=summary, report=report, error="Cancelled by user.")
        if report_row:
            _record_run_memory(
                {"id": run_id, "project_id": report_row["project_id"], "title": report_row["title"], "mode": report.get("mode")},
                "cancelled",
                summary,
                report,
            )
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Unexpected orchestrator failure for run %s", run_id)
        message = redact_text(f"{type(exc).__name__}: {exc}")[:1000]
        with get_connection() as connection:
            row = connection.execute("SELECT status, report_json FROM task_runs WHERE id = ?", (run_id,)).fetchone()
        if row and row["status"] not in FINAL_RUN_STATUSES:
            _mark_tasks_cancelled(run_id)
            report = json_loads(row["report_json"], {})
            report.setdefault("run_id", run_id)
            _finalize_run(run_id, "failed", summary=f"Run failed: {message}", report=report, error=message)


def get_run(run_id: str, *, include_events: bool = True) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM task_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError("Run not found.")
        _require_project_scope(row["project_id"])
        run = _run_from_row(row)
        task_rows = connection.execute("SELECT * FROM tasks WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()
        run["tasks"] = [_task_from_row(task_row) for task_row in task_rows]
        if include_events:
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
            run["events"] = [
                {
                    "id": event["id"],
                    "run_id": event["run_id"],
                    "task_id": event["task_id"],
                    "type": event["type"],
                    "message": event["message"],
                    "data": json_loads(event["data_json"], {}),
                    "created_at": event["created_at"],
                }
                for event in event_rows
            ]
    return run


def list_runs(
    project_id: str | None = None,
    *,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 100))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("p.owner_id = ?")
        params.append(scope)
    if project_id:
        clauses.append("task_runs.project_id = ?")
        params.append(project_id)
    if status:
        clauses.append("task_runs.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT task_runs.* FROM task_runs
            JOIN projects p ON p.id = task_runs.project_id
            {where}
            ORDER BY task_runs.created_at DESC, task_runs.rowid DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [_run_from_row(row) for row in rows]


async def cancel_run(run_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM task_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise RunNotFoundError("Run not found.")
    _require_project_scope(row["project_id"])
    if row["status"] in FINAL_RUN_STATUSES:
        return get_run(run_id)
    _cancel_requested.add(run_id)
    task = _active.get(run_id)
    if task is not None and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=8)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    with get_connection() as connection:
        row = connection.execute("SELECT status FROM task_runs WHERE id = ?", (run_id,)).fetchone()
        still_open = row is not None and row["status"] not in FINAL_RUN_STATUSES
    if still_open:
        _mark_tasks_cancelled(run_id, statuses=("pending", "running", "queued"))
        _finalize_run(
            run_id,
            "cancelled",
            summary="Run cancelled by user. No further agent tasks will execute.",
            report={"run_id": run_id, "cancelled": True},
            error="Cancelled by user.",
        )
    _cancel_requested.discard(run_id)
    return get_run(run_id)


async def cancel_all_runs() -> int:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM task_runs WHERE status IN ('queued', 'running')"
        ).fetchall()
    count = 0
    for row in rows:
        await cancel_run(row["id"])
        count += 1
    return count


INTERRUPTED_MESSAGE = "Interrupted by a runtime restart before the run finished."


def recover_stale_runs() -> int:
    """Fail runs left queued/running by a crashed process.

    Called once at startup, before any run tasks exist: a run still marked
    queued or running at that point can only be the residue of a hard crash
    (the graceful shutdown path cancels them via cancel_all_runs).
    """
    now = utc_now()
    recovered = 0
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM task_runs WHERE status IN ('queued', 'running')"
        ).fetchall()
        for row in rows:
            run_id = row["id"]
            cursor = connection.execute(
                """
                UPDATE task_runs SET status = 'failed', error = ?, summary = ?, updated_at = ?, finished_at = ?
                WHERE id = ? AND status IN ('queued', 'running')
                """,
                (INTERRUPTED_MESSAGE, f"Run interrupted: {INTERRUPTED_MESSAGE}", now, now, run_id),
            )
            if cursor.rowcount == 0:
                continue
            task_rows = connection.execute(
                "SELECT id FROM tasks WHERE run_id = ? AND status NOT IN ('completed', 'failed', 'cancelled', 'skipped')",
                (run_id,),
            ).fetchall()
            for task_row in task_rows:
                connection.execute(
                    "UPDATE tasks SET status = 'failed', error = ?, updated_at = ?, finished_at = ? WHERE id = ?",
                    (INTERRUPTED_MESSAGE, now, now, task_row["id"]),
                )
                _event(
                    connection,
                    run_id,
                    "task_failed",
                    "Task interrupted by a runtime restart.",
                    task_id=task_row["id"],
                    data={"recovered": True},
                )
            connection.execute(
                "UPDATE agent_runs SET status = 'failed', error = ?, finished_at = ? WHERE run_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')",
                (INTERRUPTED_MESSAGE, now, run_id),
            )
            _event(
                connection,
                run_id,
                "run_failed",
                INTERRUPTED_MESSAGE,
                data={"status": "failed", "recovered": True},
            )
            record_audit(connection, "run.recovered", run_id, INTERRUPTED_MESSAGE)
            recovered += 1
    if recovered:
        logger.info("Recovered %s stale run(s) left by a runtime crash.", recovered)
    return recovered


def delete_run(run_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute("SELECT status, project_id FROM task_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return False
        try:
            _require_project_scope(row["project_id"])
        except RunNotFoundError:
            return False
        if row["status"] not in FINAL_RUN_STATUSES:
            raise OrchestratorError("Cancel the run before deleting its history.")
        connection.execute("DELETE FROM task_runs WHERE id = ?", (run_id,))
        record_audit(connection, "run.delete", run_id, "")
    return True


def get_task(task_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT t.*, r.project_id AS run_project_id
            FROM tasks t
            JOIN task_runs r ON r.id = t.run_id
            WHERE t.id = ?
            """,
            (task_id,),
        ).fetchone()
        if row is None:
            raise RunNotFoundError("Task not found.")
        _require_project_scope(row["run_project_id"], "Task not found.")
        task = _task_from_row(row)
        agents = connection.execute(
            "SELECT id, role, provider_id, model, status, error, created_at, finished_at FROM agent_runs WHERE task_id = ? ORDER BY created_at DESC",
            (task_id,),
        ).fetchall()
    task["agent_runs"] = [dict(agent) for agent in agents]
    return task


def list_agent_runs(project_id: str | None = None, limit: int = 50, role: str | None = None) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 100))
    clauses: list[str] = ["agent_runs.status = 'completed'"]
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("p.owner_id = ?")
        params.append(scope)
    if project_id:
        clauses.append("agent_runs.project_id = ?")
        params.append(project_id)
    if role:
        clauses.append("agent_runs.role = ?")
        params.append(role)
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT agent_runs.* FROM agent_runs
            LEFT JOIN projects p ON p.id = agent_runs.project_id
            WHERE {' AND '.join(clauses)}
            ORDER BY agent_runs.created_at DESC LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [_agent_run_from_row(row) for row in rows]


def _agent_run_from_row(row: Any, *, include_contract: bool = False) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": row["id"],
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "workflow_run_id": row["workflow_run_id"],
        "project_id": row["project_id"],
        "role": row["role"],
        "provider_id": row["provider_id"],
        "model": row["model"],
        "status": row["status"],
        "error": row["error"],
        "output": json_loads(row["output_json"], {}),
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if include_contract:
        record["contract"] = json_loads(row["contract_json"], {})
    return record


def get_agent_run(agent_run_id: str) -> dict[str, Any]:
    clauses = ["agent_runs.id = ?"]
    params: list[Any] = [agent_run_id]
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("p.owner_id = ?")
        params.append(scope)
    with get_connection() as connection:
        row = connection.execute(
            f"""
            SELECT agent_runs.* FROM agent_runs
            LEFT JOIN projects p ON p.id = agent_runs.project_id
            WHERE {' AND '.join(clauses)}
            """,
            params,
        ).fetchone()
    if row is None:
        raise RunNotFoundError("Agent run not found.")
    if scope is not None:
        if not row["project_id"]:
            raise RunNotFoundError("Agent run not found.")
        try:
            get_project(row["project_id"])
        except ProjectNotFoundError as exc:
            raise RunNotFoundError("Agent run not found.") from exc
    return _agent_run_from_row(row, include_contract=True)


async def wait_for_run(run_id: str, timeout: float = 60.0) -> dict[str, Any]:
    task = _active.get(run_id)
    if task is not None and not task.done():
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            pass
    return get_run(run_id)


def active_run_ids() -> list[str]:
    return [run_id for run_id, task in _active.items() if not task.done()]


def proposal_status_snapshot(run_id: str) -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM proposals WHERE run_id = ? ORDER BY created_at", (run_id,)
        ).fetchall()
    snapshot = []
    for row in rows:
        try:
            proposal = get_proposal(row["id"], include_content=False)
            snapshot.append({"id": proposal["id"], "title": proposal["title"], "status": proposal["status"]})
        except Exception:
            continue
    return snapshot
