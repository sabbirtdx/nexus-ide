"""Persistent lifecycle for approval-gated specialist-agent runs."""
from __future__ import annotations
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from app.database.connection import get_connection
from app.tasks.orchestrator_store import PlanNotFoundError, PlanStateConflictError

class RunNotFoundError(Exception):
    pass

class RunStateConflictError(Exception):
    pass

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

def create_run(plan_id: str, provider: str, model: str) -> dict:
    run_id, now = str(uuid.uuid4()), _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        plan = connection.execute("SELECT status, topological_order FROM orchestrator_plans WHERE id = ?", (plan_id,)).fetchone()
        if plan is None:
            raise PlanNotFoundError(plan_id)
        if plan["status"] != "approved":
            raise PlanStateConflictError("Only approved plans can start agent execution.")
        existing = connection.execute("SELECT id FROM orchestrator_runs WHERE plan_id = ?", (plan_id,)).fetchone()
        if existing is not None:
            raise RunStateConflictError("This plan already has an execution run.")
        nodes = connection.execute("SELECT * FROM orchestrator_plan_nodes WHERE plan_id = ?", (plan_id,)).fetchall()
        by_id = {node["node_id"]: node for node in nodes}
        order = json.loads(plan["topological_order"])
        connection.execute(
            """INSERT INTO orchestrator_runs
            (id, plan_id, status, execution_provider, execution_model, created_at, updated_at)
            VALUES (?, ?, 'queued', ?, ?, ?, ?)""",
            (run_id, plan_id, provider, model, now, now),
        )
        for index, node_id in enumerate(order):
            node = by_id[node_id]
            connection.execute(
                """INSERT INTO orchestrator_node_runs
                (run_id, node_id, role, title, description, depends_on, status, sequence_index)
                VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)""",
                (run_id, node_id, node["role"], node["title"], node["description"], node["depends_on"], index),
            )
        connection.execute(
            "INSERT INTO orchestrator_run_events(run_id, event_type, message, created_at) VALUES (?, 'queued', 'Approved plan queued for sequential local specialist-agent execution.', ?)",
            (run_id, now),
        )
    return get_run(run_id)

def get_run(run_id: str) -> dict:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM orchestrator_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        nodes = [dict(node) for node in connection.execute(
            "SELECT * FROM orchestrator_node_runs WHERE run_id = ? ORDER BY sequence_index",
            (run_id,),
        ).fetchall()]
        events = [dict(event) for event in connection.execute(
            "SELECT id, node_id, event_type, message, created_at FROM orchestrator_run_events WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()]
        return {**dict(row), "nodes": nodes, "events": events}

def get_plan_run(plan_id: str) -> dict | None:
    with get_connection() as connection:
        row = connection.execute("SELECT id FROM orchestrator_runs WHERE plan_id = ?", (plan_id,)).fetchone()
    return get_run(row["id"]) if row else None

def start_run(run_id: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        if row["status"] != "queued":
            raise RunStateConflictError("Only queued runs can start.")
        connection.execute("UPDATE orchestrator_runs SET status='running', started_at=?, updated_at=? WHERE id=?",
                           (now, now, run_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,event_type,message,created_at) VALUES (?,'started','Sequential local agent execution started.',?)",
                           (run_id, now))
    return get_run(run_id)

def start_node(run_id: str, node_id: str) -> None:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_node_runs WHERE run_id=? AND node_id=?",
                                 (run_id, node_id)).fetchone()
        if row is None or row["status"] != "queued":
            raise RunStateConflictError("Only queued agent nodes can start.")
        connection.execute("UPDATE orchestrator_node_runs SET status='running', started_at=? WHERE run_id=? AND node_id=?",
                           (now, run_id, node_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,node_id,event_type,message,created_at) VALUES (?,?,'agent_started',?,?)",
                           (run_id, node_id, f"Specialist agent '{node_id}' started.", now))

def finish_node(run_id: str, node_id: str, result: str) -> None:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_node_runs WHERE run_id=? AND node_id=?",
                                 (run_id, node_id)).fetchone()
        if row is None or row["status"] != "running":
            raise RunStateConflictError("Only running agent nodes can complete.")
        connection.execute("UPDATE orchestrator_node_runs SET status='succeeded', result=?, completed_at=? WHERE run_id=? AND node_id=?",
                           (result[:12000], now, run_id, node_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,node_id,event_type,message,created_at) VALUES (?,?,'agent_succeeded','Specialist agent completed its report.',?)",
                           (run_id, node_id, now))

def fail_run(run_id: str, node_id: str | None, error: str) -> dict:
    now, safe_error = _now(), (error or "Local agent failed.")[:1000]
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        if row["status"] not in {"queued", "running"}:
            return get_run(run_id)
        if node_id is not None:
            connection.execute("UPDATE orchestrator_node_runs SET status='failed', error=?, completed_at=? WHERE run_id=? AND node_id=? AND status IN ('queued','running')",
                               (safe_error, now, run_id, node_id))
        connection.execute("UPDATE orchestrator_node_runs SET status='cancelled', error='Cancelled because another specialist agent failed.', completed_at=? WHERE run_id=? AND status='running' AND node_id != ?",
                           (now, run_id, node_id or ''))
        connection.execute("UPDATE orchestrator_node_runs SET status='blocked', error='Blocked because the agent run failed.', completed_at=? WHERE run_id=? AND status='queued'",
                           (now, run_id))
        connection.execute("UPDATE orchestrator_runs SET status='failed', error=?, updated_at=?, completed_at=? WHERE id=? AND status IN ('queued','running')",
                           (safe_error, now, now, run_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,node_id,event_type,message,created_at) VALUES (?,?,'failed',?,?)",
                           (run_id, node_id, safe_error, now))
    return get_run(run_id)

def finish_run(run_id: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        if row["status"] != "running":
            return get_run(run_id)
        unfinished = connection.execute(
            "SELECT COUNT(*) AS total FROM orchestrator_node_runs WHERE run_id=? AND status != 'succeeded'",
            (run_id,),
        ).fetchone()["total"]
        if unfinished:
            raise RunStateConflictError("All specialist nodes must succeed before the run can finish.")
        connection.execute("UPDATE orchestrator_runs SET status='succeeded', updated_at=?, completed_at=? WHERE id=?",
                           (now, now, run_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,event_type,message,created_at) VALUES (?,'succeeded','All specialist agents completed successfully.',?)",
                           (run_id, now))
    return get_run(run_id)

def retry_run(run_id: str) -> dict:
    """Requeue only unsuccessful nodes while preserving successful node evidence."""
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        if row["status"] not in {"failed", "cancelled"}:
            raise RunStateConflictError("Only failed or cancelled agent runs can be retried.")
        retryable = connection.execute(
            "SELECT COUNT(*) AS total FROM orchestrator_node_runs WHERE run_id=? AND status IN ('failed','blocked','cancelled')",
            (run_id,),
        ).fetchone()["total"]
        if not retryable:
            raise RunStateConflictError("This run has no unsuccessful nodes to retry.")
        connection.execute(
            """UPDATE orchestrator_node_runs
            SET status='queued', result=NULL, error=NULL, started_at=NULL, completed_at=NULL
            WHERE run_id=? AND status IN ('failed','blocked','cancelled')""",
            (run_id,),
        )
        connection.execute(
            """UPDATE orchestrator_runs
            SET status='queued', error=NULL, started_at=NULL, completed_at=NULL,
                attempt=attempt+1, updated_at=?
            WHERE id=?""",
            (now, run_id),
        )
        connection.execute(
            "INSERT INTO orchestrator_run_events(run_id,event_type,message,created_at) VALUES (?,'retry','Unsuccessful specialist nodes were re-queued; successful node reports were preserved.',?)",
            (run_id, now),
        )
    return get_run(run_id)


def cancel_run(run_id: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(run_id)
        if row["status"] not in {"queued", "running"}:
            raise RunStateConflictError(f"Run cannot be cancelled from '{row['status']}'.")
        connection.execute("UPDATE orchestrator_runs SET status='cancelled', updated_at=?, completed_at=? WHERE id=?",
                           (now, now, run_id))
        connection.execute("UPDATE orchestrator_node_runs SET status='cancelled', completed_at=? WHERE run_id=? AND status IN ('queued','running')",
                           (now, run_id))
        connection.execute("INSERT INTO orchestrator_run_events(run_id,event_type,message,created_at) VALUES (?,'cancelled','Agent execution cancelled by user.',?)",
                           (run_id, now))
    return get_run(run_id)


def recover_interrupted_runs() -> int:
    now = _now()
    message = "Runtime restarted before agent execution finished."
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("SELECT id FROM orchestrator_runs WHERE status IN ('queued', 'running')").fetchall()
        for row in rows:
            run_id = row["id"]
            connection.execute("UPDATE orchestrator_node_runs SET status='failed', error=?, completed_at=? WHERE run_id=? AND status='running'", (message, now, run_id))
            connection.execute("UPDATE orchestrator_node_runs SET status='blocked', error='Blocked after runtime restart.', completed_at=? WHERE run_id=? AND status='queued'", (now, run_id))
            connection.execute("UPDATE orchestrator_runs SET status='failed', error=?, updated_at=?, completed_at=? WHERE id=? AND status IN ('queued', 'running')", (message, now, now, run_id))
            connection.execute("INSERT INTO orchestrator_run_events(run_id,event_type,message,created_at) VALUES (?,'interrupted',?,?)", (run_id, message, now))
        return len(rows)
