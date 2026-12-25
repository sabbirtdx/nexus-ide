"""SQLite persistence for validated orchestrator plans and approval events."""
from __future__ import annotations
import json
import sqlite3
from datetime import datetime, timezone
from app.database.connection import get_connection

class PlanNotFoundError(Exception):
    pass

class PlanStateConflictError(Exception):
    pass

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

def _plan(row: sqlite3.Row, nodes: list[dict], events: list[dict]) -> dict:
    return {
        "id": row["id"], "summary": row["summary"], "user_prompt": row["user_prompt"], "project_id": row["project_id"],
        "execution_policy": row["execution_policy"], "status": row["status"],
        "model": {"provider": row["model_provider"], "name": row["model_name"], "scope": "local_device"},
        "topological_order": json.loads(row["topological_order"]),
        "nodes": nodes, "events": events,
        "requires_approval_before_execution": row["status"] == "awaiting_approval",
        "execution_started": False, "created_at": row["created_at"], "updated_at": row["updated_at"],
    }

def save_plan(plan: dict) -> dict:
    now = _now()
    model = plan["model"]
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """INSERT INTO orchestrator_plans
            (id, summary, user_prompt, project_id, execution_policy, status, model_provider, model_name,
             topological_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'read_only_plan', 'awaiting_approval', ?, ?, ?, ?, ?)""",
            (plan["id"], plan["summary"], plan["user_prompt"], plan.get("project_id"), model["provider"], model["name"],
             json.dumps(plan["topological_order"]), now, now),
        )
        for position, node in enumerate(plan["nodes"]):
            connection.execute(
                """INSERT INTO orchestrator_plan_nodes
                (plan_id, node_id, role, title, description, depends_on, status, execution_enabled, position)
                VALUES (?, ?, ?, ?, ?, ?, 'planned', 0, ?)""",
                (plan["id"], node["id"], node["role"], node["title"], node["description"],
                 json.dumps(node["depends_on"]), position),
            )
        connection.execute(
            """INSERT INTO orchestrator_plan_events(plan_id, event_type, message, created_at)
            VALUES (?, 'created', 'Local model plan generated; execution is disabled.', ?)""",
            (plan["id"], now),
        )
    return get_plan(plan["id"])

def get_plan(plan_id: str) -> dict:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM orchestrator_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise PlanNotFoundError(plan_id)
        nodes = [
            {"id": item["node_id"], "role": item["role"], "title": item["title"],
             "description": item["description"], "depends_on": json.loads(item["depends_on"]),
             "status": item["status"], "execution_enabled": bool(item["execution_enabled"])}
            for item in connection.execute(
                "SELECT * FROM orchestrator_plan_nodes WHERE plan_id = ? ORDER BY position",
                (plan_id,),
            ).fetchall()
        ]
        events = [dict(item) for item in connection.execute(
            "SELECT id, event_type, message, created_at FROM orchestrator_plan_events WHERE plan_id = ? ORDER BY id",
            (plan_id,),
        ).fetchall()]
        return _plan(row, nodes, events)

def list_plans(limit: int = 50) -> list[dict]:
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT p.id, p.summary, p.status, p.model_provider, p.model_name,
                      p.project_id, p.created_at, p.updated_at, COUNT(n.node_id) AS node_count
               FROM orchestrator_plans p LEFT JOIN orchestrator_plan_nodes n ON n.plan_id = p.id
               GROUP BY p.id ORDER BY p.created_at DESC, p.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

def _transition(plan_id: str, target: str, event_type: str, message: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM orchestrator_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            raise PlanNotFoundError(plan_id)
        current = row["status"]
        allowed = {"awaiting_approval": {"approved", "cancelled"}, "approved": {"cancelled"}, "cancelled": set()}
        if target not in allowed[current]:
            raise PlanStateConflictError(f"Plan cannot transition from '{current}' to '{target}'.")
        connection.execute(
            "UPDATE orchestrator_plans SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
            (target, now, plan_id, current),
        )
        connection.execute(
            "INSERT INTO orchestrator_plan_events(plan_id, event_type, message, created_at) VALUES (?, ?, ?, ?)",
            (plan_id, event_type, message, now),
        )
    return get_plan(plan_id)

def approve_plan(plan_id: str) -> dict:
    return _transition(plan_id, "approved", "approved",
                       "User approved the plan for a future execution stage; no agent was started.")

def cancel_plan(plan_id: str) -> dict:
    return _transition(plan_id, "cancelled", "cancelled", "User cancelled the plan.")
