"""AI code-change proposals with review, conflict detection, and approved apply."""

from __future__ import annotations

import difflib
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.auth.principal import owner_scope_id
from app.core.audit import record_audit
from app.core.utils import new_id, utc_now
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import (
    InvalidWorkspacePathError,
    WorkspaceConflictError,
    WorkspaceEntryNotFoundError,
    WorkspaceFileTooLargeError,
    delete_workspace_entry,
    inspect_workspace_file,
    normalize_workspace_relative_path,
    read_workspace_text_file,
    write_workspace_text_file,
)

MAX_FILES_PER_PROPOSAL = 20
MAX_TOTAL_PROPOSAL_BYTES = 2_000_000


class ProposalError(Exception):
    """Raised for invalid proposal state or input."""


class ProposalNotFoundError(ProposalError):
    """Raised when a proposal does not exist."""


def _proposal_from_row(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "title": row["title"],
        "summary": row["summary"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "reviewed_at": row["reviewed_at"],
    }


def _change_from_row(row: Any, *, include_content: bool = True) -> dict[str, Any]:
    change: dict[str, Any] = {
        "id": row["id"],
        "proposal_id": row["proposal_id"],
        "path": row["path"],
        "action": row["action"],
        "base_sha256": row["base_sha256"],
        "rationale": row["rationale"],
        "status": row["status"],
        "applied_sha256": row["applied_sha256"],
    }
    if include_content:
        change["content"] = row["content"]
        change["size_bytes"] = len(row["content"].encode("utf-8"))
    return change


def get_proposal(proposal_id: str, *, include_content: bool = True) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
        if row is None:
            raise ProposalNotFoundError(proposal_id)
        try:
            get_project(row["project_id"])
        except ProjectNotFoundError as exc:
            raise ProposalNotFoundError(proposal_id) from exc
        change_rows = connection.execute(
            "SELECT * FROM proposal_changes WHERE proposal_id = ? ORDER BY path", (proposal_id,)
        ).fetchall()
    proposal = _proposal_from_row(row)
    proposal["changes"] = [
        _change_from_row(change_row, include_content=include_content) for change_row in change_rows
    ]
    return proposal


def list_proposals(
    project_id: str | None = None,
    status: str | None = None,
    run_id: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 200))
    clauses: list[str] = []
    params: list[Any] = []
    scope = owner_scope_id()
    if scope is not None:
        clauses.append("p.owner_id = ?")
        params.append(scope)
    if project_id:
        clauses.append("pr.project_id = ?")
        params.append(project_id)
    if status:
        clauses.append("pr.status = ?")
        params.append(status)
    if run_id:
        clauses.append("pr.run_id = ?")
        params.append(run_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(limit)
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT pr.* FROM proposals pr
            JOIN projects p ON p.id = pr.project_id
            {where}
            ORDER BY pr.created_at DESC, pr.rowid DESC LIMIT ?
            """,
            params,
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            proposal = _proposal_from_row(row)
            counts = connection.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'applied' THEN 1 ELSE 0 END) AS applied FROM proposal_changes WHERE proposal_id = ?",
                (row["id"],),
            ).fetchone()
            proposal["change_count"] = int(counts["total"] or 0)
            proposal["applied_count"] = int(counts["applied"] or 0)
            results.append(proposal)
    return results


def create_proposal(
    project_id: str,
    title: str,
    files: list[dict[str, Any]],
    *,
    summary: str = "",
    run_id: str | None = None,
    task_id: str | None = None,
    expected_base_sha: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Persist a proposed set of file changes. Never writes project files."""
    get_project(project_id)
    if not files:
        raise ProposalError("A proposal must include at least one file change.")
    if len(files) > MAX_FILES_PER_PROPOSAL:
        raise ProposalError(f"A proposal can include at most {MAX_FILES_PER_PROPOSAL} files.")

    base_sha: dict[str, str] | None = None
    seen_paths: set[str] = set()
    total_bytes = 0
    for item in files:
        if not isinstance(item, dict):
            raise ProposalError("Each proposed file must be an object.")
        raw_path = item.get("path")
        if not isinstance(raw_path, str):
            raise ProposalError("Each proposed file needs a path.")
        normalized = normalize_workspace_relative_path(raw_path)
        if normalized in seen_paths:
            raise ProposalError(f"Duplicate path in proposal: {normalized}")
        seen_paths.add(normalized)
        action = str(item.get("action") or "write")
        if action not in {"write", "delete"}:
            raise ProposalError(f"Unsupported proposal action: {action}")
        content = item.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise ProposalError("Proposed file content must be text.")
        total_bytes += len(content.encode("utf-8"))
        if total_bytes > MAX_TOTAL_PROPOSAL_BYTES:
            raise ProposalError("Proposal content exceeds the 2 MB total limit.")
        try:
            info = inspect_workspace_file(project_id, normalized)
        except (InvalidWorkspacePathError, WorkspaceFileTooLargeError) as exc:
            raise ProposalError(str(exc)) from exc
        if info["exists"] and not info["is_file"]:
            raise ProposalError(f"Path is not a regular file: {normalized}")
        if expected_base_sha is not None:
            if normalized not in expected_base_sha:
                raise ProposalError(f"No expected base was provided for: {normalized}")
            current_base = info["sha256"] if info["is_file"] else None
            expected_base = expected_base_sha[normalized]
            if (current_base or None) != (expected_base or None):
                raise WorkspaceConflictError(
                    f"Project file changed during proposal preparation: {normalized}"
                )
        base_sha = base_sha or {}
        base_sha[normalized] = info["sha256"] or ""

    proposal_id = new_id()
    now = utc_now()
    title_clean = (title.strip() or "Proposed changes")[:160]
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO proposals (id, project_id, run_id, task_id, title, summary, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (proposal_id, project_id, run_id, task_id, title_clean, summary.strip()[:2000], now, now),
        )
        seen: set[str] = set()
        for item in files:
            normalized = normalize_workspace_relative_path(item["path"])
            if normalized in seen:
                continue
            seen.add(normalized)
            current_sha = base_sha[normalized] if base_sha and base_sha.get(normalized) else None
            connection.execute(
                """
                INSERT INTO proposal_changes (
                    id, proposal_id, path, action, content, base_sha256, rationale, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    new_id(),
                    proposal_id,
                    normalized,
                    str(item.get("action") or "write"),
                    str(item.get("content") or ""),
                    current_sha,
                    str(item.get("rationale") or "")[:1000],
                ),
            )
        record_audit(
            connection,
            "proposal.create",
            proposal_id,
            f"project={project_id} files={len(seen)} run={run_id or 'none'}",
        )
    return get_proposal(proposal_id)


def reject_proposal(proposal_id: str) -> dict[str, Any]:
    now = utc_now()
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
        if row is None:
            raise ProposalNotFoundError(proposal_id)
        try:
            get_project(row["project_id"])
        except ProjectNotFoundError as exc:
            raise ProposalNotFoundError(proposal_id) from exc
        if row["status"] in {"applied", "partially_applied"}:
            raise ProposalError("Applied proposals cannot be rejected.")
        connection.execute(
            "UPDATE proposals SET status = 'rejected', reviewed_at = ?, updated_at = ? WHERE id = ?",
            (now, now, proposal_id),
        )
        connection.execute(
            "UPDATE proposal_changes SET status = 'rejected' WHERE proposal_id = ? AND status = 'pending'",
            (proposal_id,),
        )
        record_audit(connection, "proposal.reject", proposal_id, "")
    return get_proposal(proposal_id)


def preview_proposal(proposal_id: str) -> dict[str, Any]:
    proposal = get_proposal(proposal_id)
    items = []
    for change in proposal["changes"]:
        info = inspect_workspace_file(proposal["project_id"], change["path"])
        current_content = ""
        if info["exists"] and info["is_file"]:
            try:
                current_content = read_workspace_text_file(proposal["project_id"], change["path"])["content"]
            except Exception:
                current_content = ""
        conflicts: list[str] = []
        if change["action"] == "write":
            if change["base_sha256"] is None and info["exists"]:
                conflicts.append("File was created after the proposal was prepared.")
            if change["base_sha256"] is not None:
                if not info["exists"] or not info["is_file"]:
                    conflicts.append("Base file no longer exists.")
                elif info["sha256"] != change["base_sha256"]:
                    conflicts.append("File changed since the proposal was prepared.")
        elif change["action"] == "delete":
            if not info["exists"] or not info["is_file"]:
                conflicts.append("File to delete no longer exists.")
            elif info["sha256"] != change["base_sha256"]:
                conflicts.append("File changed since the proposal was prepared.")
        proposed_lines = change["content"].splitlines()
        current_lines = current_content.splitlines()
        diff = "\n".join(
            difflib.unified_diff(
                current_lines,
                proposed_lines if change["action"] == "write" else [],
                fromfile=f"a/{change['path']}",
                tofile=f"b/{change['path']}",
                lineterm="",
            )
        )
        with get_connection() as connection:
            competing_rows = connection.execute(
                """
                SELECT p.id, p.title, p.status
                FROM proposals p
                JOIN proposal_changes pc ON pc.proposal_id = p.id
                WHERE p.project_id = ?
                  AND p.id != ?
                  AND pc.path = ?
                  AND p.status IN ('pending', 'conflict', 'partially_applied')
                  AND pc.status IN ('pending', 'conflict', 'failed')
                ORDER BY p.created_at ASC
                LIMIT 20
                """,
                (proposal["project_id"], proposal_id, change["path"]),
            ).fetchall()
        proposal_conflicts = [
            {"proposal_id": row["id"], "title": row["title"], "status": row["status"]}
            for row in competing_rows
        ]
        items.append(
            {
                "path": change["path"],
                "proposal_conflicts": proposal_conflicts,
                "action": change["action"],
                "rationale": change["rationale"],
                "status": change["status"],
                "exists_now": info["exists"],
                "current_sha256": info["sha256"],
                "base_sha256": change["base_sha256"],
                "conflicts": conflicts,
                "lines_added": sum(1 for line in difflib.ndiff(current_lines, proposed_lines) if line.startswith("+ ")),
                "lines_removed": sum(1 for line in difflib.ndiff(current_lines, proposed_lines) if line.startswith("- ")),
                "unified_diff": diff[:40_000],
            }
        )
    return {
        "proposal": {key: value for key, value in proposal.items() if key != "changes"},
        "files": items,
        "has_conflicts": any(
            item["conflicts"] or item["proposal_conflicts"] for item in items
        ),
    }


def apply_proposal(proposal_id: str, approval_id: str) -> dict[str, Any]:
    """Apply a reviewed proposal after explicit approval. Never overwrites conflicting files."""
    proposal = get_proposal(proposal_id)
    project_id = proposal["project_id"]
    if proposal["status"] in {"applied"}:
        raise ProposalError("This proposal has already been applied.")
    if proposal["status"] == "rejected":
        raise ProposalError("This proposal was rejected and cannot be applied.")

    # Competing pending changes must be resolved before approval is consumed.
    # This prevents two individually approved proposals from silently overwriting
    # one another when they target the same project file.
    with get_connection() as connection:
        competing = connection.execute(
            """
            SELECT pc.path, p.id, p.title, p.status
            FROM proposal_changes pc
            JOIN proposals p ON p.id = pc.proposal_id
            WHERE pc.proposal_id != ?
              AND p.id != ?
              AND p.project_id = ?
              AND pc.path IN (
                  SELECT own.path FROM proposal_changes own
                  WHERE own.proposal_id = ?
              )
              AND p.status IN ('pending', 'conflict', 'partially_applied')
              AND pc.status IN ('pending', 'conflict', 'failed')
            ORDER BY pc.path, p.created_at ASC
            LIMIT 50
            """,
            (proposal_id, proposal_id, project_id, proposal_id),
        ).fetchall()
    if competing:
        details = [
            {"path": row["path"], "proposal_id": row["id"], "title": row["title"], "status": row["status"]}
            for row in competing
        ]
        raise ProposalError(
            "Another unresolved proposal changes one or more of the same files. "
            "Resolve the competing proposal before applying this change set."
        )

    now = utc_now()
    changes = proposal["changes"]
    precheck: dict[str, str] = {}
    for change in changes:
        if change["status"] == "applied":
            continue
        try:
            info = inspect_workspace_file(project_id, change["path"])
        except (InvalidWorkspacePathError, WorkspaceFileTooLargeError, ProjectNotFoundError) as exc:
            precheck[change["id"]] = str(exc)
            continue
        if change["action"] == "write":
            if change["base_sha256"] is None:
                if info["exists"]:
                    precheck[change["id"]] = "File appeared after the proposal was prepared."
            else:
                if not info["exists"] or not info["is_file"]:
                    precheck[change["id"]] = "Base file no longer exists."
                elif info["sha256"] != change["base_sha256"]:
                    precheck[change["id"]] = "File changed after the proposal was prepared."
        elif change["action"] == "delete":
            if not info["exists"] or not info["is_file"]:
                precheck[change["id"]] = "File to delete no longer exists."
            elif info["sha256"] != change["base_sha256"]:
                precheck[change["id"]] = "File changed after the proposal was prepared."

    if precheck:
        with get_connection() as connection:
            for change_id, reason in precheck.items():
                connection.execute(
                    "UPDATE proposal_changes SET status = 'conflict' WHERE id = ?", (change_id,)
                )
            connection.execute(
                "UPDATE proposals SET status = 'conflict', reviewed_at = ?, updated_at = ? WHERE id = ?",
                (now, now, proposal_id),
            )
            record_audit(connection, "proposal.apply", proposal_id, f"conflict · {len(precheck)} file(s)")
        result = get_proposal(proposal_id)
        result["apply_error"] = "One or more files changed since review. Nothing was written; regenerate the proposal."
        result["conflicts"] = precheck
        return result

    # Consume the approval only after all non-mutating conflict checks pass.
    # A stale proposal must remain retryable/reviewable without burning approval.
    try:
        consume_approval(approval_id, "proposal_apply", proposal_id, {})
    except ApprovalError as exc:
        raise ProposalError(str(exc)) from exc

    applied: list[str] = []
    failed: dict[str, str] = {}
    for change in changes:
        if change["status"] == "applied":
            continue
        try:
            if change["action"] == "write":
                result = write_workspace_text_file(
                    project_id,
                    change["path"],
                    change["content"],
                    change["base_sha256"],
                    create_parents=True,
                )
                applied_sha = result["sha256"]
            else:
                delete_workspace_entry(project_id, change["path"], change["base_sha256"])
                applied_sha = None
            with get_connection() as connection:
                connection.execute(
                    "UPDATE proposal_changes SET status = 'applied', applied_sha256 = ? WHERE id = ?",
                    (applied_sha, change["id"]),
                )
            applied.append(change["path"])
        except (WorkspaceConflictError, InvalidWorkspacePathError, WorkspaceEntryNotFoundError, WorkspaceFileTooLargeError) as exc:
            failed[change["path"]] = str(exc)
            with get_connection() as connection:
                connection.execute(
                    "UPDATE proposal_changes SET status = 'conflict' WHERE id = ?", (change["id"],)
                )
        except OSError as exc:
            failed[change["path"]] = f"Filesystem error: {exc.strerror or exc}"
            with get_connection() as connection:
                connection.execute(
                    "UPDATE proposal_changes SET status = 'failed' WHERE id = ?", (change["id"],)
                )

    status = "applied" if not failed else ("partially_applied" if applied else "failed")
    with get_connection() as connection:
        connection.execute(
            "UPDATE proposals SET status = ?, reviewed_at = ?, updated_at = ? WHERE id = ?",
            (status, now, now, proposal_id),
        )
        record_audit(
            connection,
            "proposal.apply",
            proposal_id,
            f"status={status} applied={len(applied)} failed={len(failed)}",
        )
    result = get_proposal(proposal_id)
    result["failed"] = failed
    return result
