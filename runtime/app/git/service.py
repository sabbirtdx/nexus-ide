"""Read-only, project-scoped local Git inspection.

This module never performs network operations or mutates the repository. Git
writes are intentionally handled by a separate, approval-bound implementation.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import stat
from pathlib import Path
from typing import Any

from app.core.audit import record_audit
from app.core.utils import redact_text, truncate
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import project_workspace_root

MAX_GIT_OUTPUT_BYTES = 128 * 1024
MAX_STATUS_ENTRIES = 100
GIT_COMMAND_TIMEOUT_SECONDS = 8


class GitInspectionError(Exception):
    """Raised when a project Git repository cannot be inspected safely."""


class GitNotRepositoryError(GitInspectionError):
    """Raised when the project has no supported local Git repository."""


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> bytes:
    captured = bytearray()
    while True:
        chunk = await stream.read(16 * 1024)
        if not chunk:
            break
        remaining = limit - len(captured)
        if remaining > 0:
            captured.extend(chunk[:remaining])
    return bytes(captured)


def _validated_repo(project_id: str) -> tuple[dict[str, str], Path]:
    try:
        project = get_project(project_id)
        root = project_workspace_root(project_id)
    except ProjectNotFoundError as exc:
        raise GitInspectionError("Project was not found.") from exc
    git_dir = root / ".git"
    try:
        info = git_dir.lstat()
    except FileNotFoundError as exc:
        raise GitNotRepositoryError("This project is not initialized as a local Git repository.") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise GitInspectionError("Git worktree files and symbolic .git paths are not supported for safety.")
    if not shutil.which("git"):
        raise GitInspectionError("Git is not installed or is not available on PATH.")
    return project, root


async def _git(project_id: str, *args: str, limit: int = MAX_GIT_OUTPUT_BYTES) -> bytes:
    _, root = _validated_repo(project_id)
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_PAGER": "cat",
        "GIT_ATTR_NOSYSTEM": "1",
    })
    try:
        process = await asyncio.create_subprocess_exec(
            "git", "-C", str(root), "-c", "core.quotepath=false", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "diff.external=", *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except FileNotFoundError as exc:
        raise GitInspectionError("Git is not installed or is not available on PATH.") from exc
    assert process.stdout is not None and process.stderr is not None
    stdout_task = asyncio.create_task(_read_bounded(process.stdout, limit))
    stderr_task = asyncio.create_task(_read_bounded(process.stderr, 4000))
    try:
        await asyncio.wait_for(process.wait(), timeout=GIT_COMMAND_TIMEOUT_SECONDS)
        stdout, stderr = await asyncio.gather(stdout_task, stderr_task)
    except asyncio.TimeoutError as exc:
        if process.returncode is None:
            process.kill()
        await process.wait()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        raise GitInspectionError("Git inspection exceeded the time limit.") from exc
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.wait()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        raise
    if process.returncode != 0:
        detail = truncate(redact_text(stderr.decode("utf-8", errors="replace")), 300)
        raise GitInspectionError(detail or f"Git inspection failed with exit code {process.returncode}.")
    return stdout


def _audit(project_id: str, action: str, detail: str) -> None:
    with get_connection() as connection:
        record_audit(connection, f"git.{action}", project_id, detail[:300])


async def git_status(project_id: str) -> dict[str, Any]:
    project, _ = _validated_repo(project_id)
    raw = await _git(project_id, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=normal")
    entries = raw.split(b"\0")
    branch = ""
    changes: list[dict[str, str]] = []
    truncated = False
    for item in entries:
        if not item:
            continue
        decoded = item.decode("utf-8", errors="replace")
        if len(decoded) < 4:
            continue
        if len(changes) >= MAX_STATUS_ENTRIES:
            truncated = True
            break
        changes.append({"index_status": decoded[0], "worktree_status": decoded[1], "path": decoded[3:503]})
    branch_raw = await _git(project_id, "branch", "--show-current", limit=4096)
    branch = branch_raw.decode("utf-8", errors="replace").strip()[:200]
    _audit(project_id, "status", f"branch={branch[:120]} entries={len(changes)}")
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "branch": branch,
        "changes": changes,
        "change_count": len(changes),
        "truncated": truncated,
        "read_only": True,
        "writes_require_approval": True,
    }


async def git_branches(project_id: str) -> dict[str, Any]:
    project, _ = _validated_repo(project_id)
    current_raw = await _git(project_id, "branch", "--show-current", limit=4096)
    branches_raw = await _git(project_id, "for-each-ref", "--format=%(refname:short)", "refs/heads", limit=32 * 1024)
    current = current_raw.decode("utf-8", errors="replace").strip()[:200]
    branches = [
        line[:200] for line in branches_raw.decode("utf-8", errors="replace").splitlines()
        if line and len(line) <= 200
    ][:100]
    _audit(project_id, "branches", f"count={len(branches)}")
    return {"project_id": project_id, "project_name": project["name"], "current": current, "branches": branches, "read_only": True}


def _safe_diff_path(path: str) -> bool:
    parts = [part.casefold() for part in path.replace("\\", "/").split("/") if part]
    if not parts:
        return False
    ignored = {".git", ".ssh", ".aws", ".nexus", "node_modules", ".venv", "__pycache__", "dist", "build"}
    if any(part in ignored or part.startswith(".env") for part in parts):
        return False
    filename = parts[-1]
    if filename in {"credentials", "credentials.json", "secrets", "secrets.json", "id_rsa", "id_ed25519"}:
        return False
    if filename.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")):
        return False
    if filename.startswith(("id_rsa.", "id_ed25519.")):
        return False
    return True


async def _diff_paths(project_id: str, *, staged: bool) -> tuple[list[str], bool]:
    args = ["diff", "--name-only", "-z", "--no-ext-diff", "--no-textconv"]
    if staged:
        args.append("--cached")
    args.extend(["--", "."])
    raw = await _git(project_id, *args, limit=512 * 1024)
    decoded = [item.decode("utf-8", errors="replace") for item in raw.split(b"\\0") if item]
    safe = [path for path in decoded if _safe_diff_path(path)]
    return safe[:200], len(safe) > 200


async def _diff_for_paths(project_id: str, paths: list[str], *, staged: bool, limit: int) -> bytes:
    if not paths or limit <= 0:
        return b""
    args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames"]
    if staged:
        args.append("--cached")
    args.append("--")
    # Literal pathspecs prevent filenames beginning with ':' from becoming Git pathspec syntax.
    args.extend(f":(literal){path}" for path in paths)
    return await _git(project_id, *args, limit=limit)


async def git_diff(project_id: str, *, staged: bool = False) -> dict[str, Any]:
    project, _ = _validated_repo(project_id)
    if staged:
        paths, paths_truncated = await _diff_paths(project_id, staged=True)
        raw = await _diff_for_paths(project_id, paths, staged=True, limit=MAX_GIT_OUTPUT_BYTES + 1)
    else:
        staged_paths, staged_truncated = await _diff_paths(project_id, staged=True)
        worktree_paths, worktree_truncated = await _diff_paths(project_id, staged=False)
        paths = list(dict.fromkeys(staged_paths + worktree_paths))
        paths_truncated = staged_truncated or worktree_truncated or len(paths) > 200
        paths = paths[:200]
        staged_raw = await _diff_for_paths(project_id, staged_paths, staged=True, limit=MAX_GIT_OUTPUT_BYTES + 1)
        remaining = max(1, MAX_GIT_OUTPUT_BYTES + 1 - len(staged_raw))
        worktree_raw = await _diff_for_paths(project_id, worktree_paths, staged=False, limit=remaining)
        raw = staged_raw + (b"\\n" if staged_raw and worktree_raw else b"") + worktree_raw
    truncated = len(raw) > MAX_GIT_OUTPUT_BYTES or paths_truncated
    preview = raw[:MAX_GIT_OUTPUT_BYTES].decode("utf-8", errors="replace")
    _audit(project_id, "diff", f"staged={staged} files={len(paths)} bytes={len(raw)}")
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "staged": staged,
        "diff": preview,
        "bytes": min(len(raw), MAX_GIT_OUTPUT_BYTES),
        "files_included": len(paths),
        "truncated": truncated,
        "note": "Secret/config paths and ignored build directories are excluded. Untracked files appear in Git status but are not included in this diff.",
    }
