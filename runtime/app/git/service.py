"""Project-scoped local Git inspection and approval-bound local commits.

Read operations never contact a remote. Local commits use a one-time approval
bound to the exact staged index, diff, branch, HEAD, and commit message.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import stat
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.core.audit import record_audit
from app.core.settings import get_setting
from app.core.utils import redact_text, truncate
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import project_workspace_root

MAX_GIT_OUTPUT_BYTES = 128 * 1024
MAX_COMMIT_DIFF_BYTES = 512 * 1024
MAX_COMMIT_PATHS = 200
GIT_PUSH_TIMEOUT_SECONDS = 60
SUPPORTED_PUSH_HOSTS = {"github.com", "gitlab.com", "bitbucket.org"}
MAX_STATUS_ENTRIES = 100
GIT_COMMAND_TIMEOUT_SECONDS = 8


class GitInspectionError(Exception):
    """Raised when a project Git repository cannot be inspected safely."""


class GitApprovalRequiredError(GitInspectionError):
    """Raised when a local Git write lacks a matching one-time approval."""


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


async def _git(
    project_id: str,
    *args: str,
    limit: int = MAX_GIT_OUTPUT_BYTES,
    allow_global_config: bool = False,
    extra_env: dict[str, str] | None = None,
    timeout: float = GIT_COMMAND_TIMEOUT_SECONDS,
) -> bytes:
    _, root = _validated_repo(project_id)
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_PAGER": "cat",
        "GIT_ATTR_NOSYSTEM": "1",
    })
    if not allow_global_config:
        env["GIT_CONFIG_GLOBAL"] = os.devnull
    if extra_env:
        env.update(extra_env)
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
        await asyncio.wait_for(process.wait(), timeout=timeout)
        stdout, stderr = await asyncio.gather(stdout_task, stderr_task)
    except asyncio.TimeoutError as exc:
        if process.returncode is None:
            process.kill()
        await process.wait()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        raise GitInspectionError("Git command exceeded the time limit.") from exc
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
    decoded = [item.decode("utf-8", errors="replace") for item in raw.split(b"\0") if item]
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
        raw = staged_raw + (b"\n" if staged_raw and worktree_raw else b"") + worktree_raw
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



def _validate_commit_message(message: str) -> str:
    if not isinstance(message, str):
        raise GitInspectionError("Commit message must be text.")
    cleaned = message.strip()
    if not cleaned or len(cleaned) > 500 or "\x00" in cleaned:
        raise GitInspectionError("Commit message must contain 1–500 characters and no NUL bytes.")
    return cleaned


def _index_sha256(root: Path) -> str:
    index_path = root / ".git" / "index"
    try:
        descriptor = os.open(index_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError as exc:
        raise GitInspectionError("The Git index is missing; stage at least one file before committing.") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 32 * 1024 * 1024:
            raise GitInspectionError("The Git index is not a supported regular file.")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read(32 * 1024 * 1024 + 1)
        if len(data) > 32 * 1024 * 1024:
            raise GitInspectionError("The Git index exceeds the supported size limit.")
        return hashlib.sha256(data).hexdigest()
    finally:
        os.close(descriptor)


async def _commit_snapshot(project_id: str, message: str) -> tuple[dict[str, Any], bytes, Path]:
    project, root = _validated_repo(project_id)
    clean_message = _validate_commit_message(message)
    index_before = _index_sha256(root)
    branch_raw = await _git(project_id, "branch", "--show-current", limit=4096)
    branch = branch_raw.decode("utf-8", errors="replace").strip()
    if not branch:
        raise GitInspectionError("A commit requires an attached local branch; detached HEAD is not supported.")
    try:
        head_raw = await _git(project_id, "rev-parse", "--verify", "HEAD", limit=4096)
        head_sha = head_raw.decode("ascii", errors="strict").strip()
    except GitInspectionError:
        symbolic_head = (await _git(project_id, "symbolic-ref", "--quiet", "HEAD", limit=4096)).decode("utf-8", errors="replace").strip()
        if not symbolic_head.startswith("refs/heads/"):
            raise GitInspectionError("A first commit requires an attached local branch.")
        head_sha = ""
    paths_raw = await _git(
        project_id, "diff", "--cached", "--name-only", "-z", "--no-renames", "--", ".",
        limit=512 * 1024,
    )
    raw_paths = [item for item in paths_raw.split(b"\0") if item]
    if not raw_paths:
        raise GitInspectionError("There are no staged changes to commit. Stage the intended files first.")
    if len(raw_paths) > MAX_COMMIT_PATHS:
        raise GitInspectionError(f"A single commit is limited to {MAX_COMMIT_PATHS} staged files.")
    try:
        paths = [item.decode("utf-8", errors="strict") for item in raw_paths]
    except UnicodeDecodeError as exc:
        raise GitInspectionError("Staged filenames must be valid UTF-8 for a reviewed commit.") from exc
    unsafe_paths = [path for path in paths if not _safe_diff_path(path)]
    if unsafe_paths:
        preview = ", ".join(path[:100] for path in unsafe_paths[:5])
        raise GitInspectionError("Staged changes include protected secret/config paths: " + preview)
    diff = await _git(
        project_id, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv",
        "--no-color", "--no-renames", "--", ".",
        limit=MAX_COMMIT_DIFF_BYTES + 1,
    )
    if len(diff) > MAX_COMMIT_DIFF_BYTES:
        raise GitInspectionError(f"Staged diff exceeds the {MAX_COMMIT_DIFF_BYTES}-byte review limit.")
    if not diff:
        raise GitInspectionError("There are no staged content changes to commit.")
    index_digest = _index_sha256(root)
    if index_digest != index_before:
        raise GitApprovalRequiredError("The Git index changed while preparing the commit review. Refresh and try again.")
    payload: dict[str, Any] = {
        "action": "commit",
        "project_id": project_id,
        "branch": branch,
        "head_sha": head_sha,
        "staged_diff_sha256": hashlib.sha256(diff).hexdigest(),
        "index_sha256": index_digest,
        "staged_paths": sorted(paths),
        "message": clean_message,
    }
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "branch": branch,
        "head_sha": head_sha,
        "message": clean_message,
        "staged_paths": sorted(paths),
        "staged_diff_sha256": payload["staged_diff_sha256"],
        "diff": diff.decode("utf-8", errors="replace"),
        "requires_approval": True,
        "approval_kind": "git_write",
        "approval_payload": payload,
        "read_only_preview": True,
    }, diff, root


async def git_commit_preview(project_id: str, message: str) -> dict[str, Any]:
    preview, _, _ = await _commit_snapshot(project_id, message)
    _audit(project_id, "commit.preview", f"branch={preview['branch']} files={len(preview['staged_paths'])}")
    return preview


async def git_commit(project_id: str, message: str, approval_id: str | None) -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise GitInspectionError("Global emergency stop is active; local Git commits are blocked.")
    preview, _, root = await _commit_snapshot(project_id, message)
    payload = preview["approval_payload"]
    try:
        consume_approval(approval_id, "git_write", project_id, payload)
    except ApprovalError as exc:
        if "payload no longer matches" in str(exc).lower():
            raise GitApprovalRequiredError(
                "Staged files, branch, HEAD, or commit message changed after approval. Review and approve the new snapshot."
            ) from exc
        raise GitApprovalRequiredError(str(exc)) from exc

    # Create the commit object from the approved tree, then atomically advance
    # HEAD with compare-and-swap. This avoids committing a different staged tree
    # if the index changes after the approval snapshot.
    tree_raw = await _git(project_id, "write-tree", limit=4096)
    tree_sha = tree_raw.decode("ascii", errors="strict").strip()
    index_digest_after_tree = _index_sha256(root)
    latest, _, _ = await _commit_snapshot(project_id, message)
    latest_payload = latest["approval_payload"]
    snapshot_fields = ("action", "project_id", "branch", "head_sha", "staged_diff_sha256", "staged_paths", "message")
    if any(latest_payload.get(key) != payload.get(key) for key in snapshot_fields):
        raise GitApprovalRequiredError("Staged files or branch changed after approval. Review and approve the new snapshot.")
    if get_setting("system.global_stop", False):
        raise GitInspectionError("Global emergency stop became active; the Git commit was stopped.")

    try:
        author_name = (await _git(project_id, "config", "--get", "user.name", limit=2048, allow_global_config=True)).decode("utf-8").strip()
        author_email = (await _git(project_id, "config", "--get", "user.email", limit=2048, allow_global_config=True)).decode("utf-8").strip()
    except GitInspectionError as exc:
        raise GitInspectionError("Configure Git user.name and user.email in your local Git settings before committing.") from exc
    if (
        not author_name
        or not author_email
        or len(author_name) > 200
        or len(author_email) > 254
        or any(ord(char) < 32 or ord(char) == 127 for char in author_name + author_email)
        or "@" not in author_email
    ):
        raise GitInspectionError("Configure valid Git user.name and user.email values before committing.")

    commit_env = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }
    commit_args = ["commit-tree", tree_sha]
    if payload["head_sha"]:
        commit_args.extend(["-p", payload["head_sha"]])
    commit_args.extend(["-m", payload["message"]])
    commit_raw = await _git(
        project_id, *commit_args,
        limit=4096, allow_global_config=True, extra_env=commit_env,
    )
    commit_sha = commit_raw.decode("ascii", errors="strict").strip()
    if get_setting("system.global_stop", False):
        raise GitInspectionError("Global emergency stop became active; the commit object was not added to the branch.")
    current_branch = (await _git(project_id, "branch", "--show-current", limit=4096)).decode("utf-8", errors="replace").strip()
    if current_branch != payload["branch"]:
        raise GitApprovalRequiredError("The active branch changed after approval. Review and approve the intended branch again.")
    if payload["head_sha"]:
        expected_old = payload["head_sha"]
    else:
        object_format = (await _git(project_id, "rev-parse", "--show-object-format", limit=4096)).decode("ascii").strip()
        expected_old = "0" * (64 if object_format == "sha256" else 40)
    await _git(
        project_id,
        "update-ref",
        f"refs/heads/{payload['branch']}",
        commit_sha,
        expected_old,
        limit=4096,
    )

    index_refreshed = False
    try:
        current_branch = (await _git(project_id, "branch", "--show-current", limit=4096)).decode("utf-8", errors="replace").strip()
        if current_branch == payload["branch"] and _index_sha256(root) == index_digest_after_tree:
            await _git(project_id, "reset", "--mixed", commit_sha, limit=4096)
            index_refreshed = True
    except GitInspectionError:
        index_refreshed = False
    _audit(project_id, "commit", f"branch={payload['branch']} commit={commit_sha[:12]} files={len(payload['staged_paths'])}")
    return {
        "committed": True,
        "pushed": False,
        "project_id": project_id,
        "branch": payload["branch"],
        "commit_sha": commit_sha,
        "message": payload["message"],
        "committed_paths": payload["staged_paths"],
        "index_refreshed": index_refreshed,
        "note": "Committed locally only. No remote push or deployment was performed.",
    }



def _validate_push_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").casefold()
        port = parsed.port
    except ValueError as exc:
        raise GitInspectionError("The Git remote URL is invalid.") from exc
    if (
        parsed.scheme.casefold() != "https"
        or host not in SUPPORTED_PUSH_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or len([part for part in parsed.path.split("/") if part]) < 2
        or any(token in parsed.path.casefold() for token in ("%2f", "%5c", "%2e"))
        or any(part in {".", ".."} for part in parsed.path.split("/"))
    ):
        raise GitInspectionError(
            "Remote push is limited to credential-free HTTPS URLs on github.com, gitlab.com, or bitbucket.org."
        )
    return host


async def git_remotes(project_id: str) -> dict[str, Any]:
    project, _ = _validated_repo(project_id)
    raw = await _git(project_id, "remote", limit=16 * 1024)
    names = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
    remotes: list[dict[str, str]] = []
    for name in names[:20]:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name):
            continue
        try:
            push_raw = await _git(project_id, "remote", "get-url", "--push", "--all", name, limit=4096)
            urls = [line.strip() for line in push_raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
            if len(urls) != 1:
                remotes.append({"name": name, "host": "", "push_supported": False})
                continue
            host = _validate_push_url(urls[0])
            remotes.append({"name": name, "host": host, "push_supported": True})
        except GitInspectionError:
            remotes.append({"name": name, "host": "", "push_supported": "false"})
    _audit(project_id, "remotes", f"count={len(remotes)}")
    return {"project_id": project_id, "remotes": remotes, "read_only": True}


async def _push_snapshot(project_id: str, remote: str) -> dict[str, Any]:
    _validated_repo(project_id)
    if not isinstance(remote, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", remote):
        raise GitInspectionError("Remote name is invalid.")
    branch = (await _git(project_id, "branch", "--show-current", limit=4096)).decode("utf-8", errors="replace").strip()
    if not branch:
        raise GitInspectionError("Push requires an attached local branch.")
    head_sha = (await _git(project_id, "rev-parse", "--verify", "HEAD", limit=4096)).decode("ascii", errors="strict").strip()
    push_raw = await _git(
        project_id, "remote", "get-url", "--push", "--all", remote,
        limit=4096, allow_global_config=True,
    )
    urls = [line.strip() for line in push_raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
    if len(urls) != 1:
        raise GitInspectionError("A push remote must have exactly one configured push URL.")
    push_url = urls[0]
    host = _validate_push_url(push_url)
    payload = {
        "action": "push",
        "project_id": project_id,
        "remote": remote,
        "remote_url_sha256": hashlib.sha256(push_url.encode("utf-8")).hexdigest(),
        "host": host,
        "branch": branch,
        "head_sha": head_sha,
        "refspec": f"refs/heads/{branch}:refs/heads/{branch}",
        "force": False,
    }
    return payload


async def git_push_preview(project_id: str, remote: str) -> dict[str, Any]:
    project, _ = _validated_repo(project_id)
    payload = await _push_snapshot(project_id, remote)
    _audit(project_id, "push.preview", f"remote={remote} branch={payload['branch']} head={payload['head_sha'][:12]}")
    return {
        "project_id": project_id,
        "project_name": project["name"],
        "remote": remote,
        "host": payload["host"],
        "branch": payload["branch"],
        "head_sha": payload["head_sha"],
        "refspec": payload["refspec"],
        "force": False,
        "approval_kind": "git_write",
        "approval_payload": payload,
        "requires_approval": True,
        "note": "Push sends only this branch to the selected HTTPS remote. Force push and tag push are disabled.",
    }


async def git_push(project_id: str, remote: str, approval_id: str | None) -> dict[str, Any]:
    if get_setting("system.global_stop", False):
        raise GitInspectionError("Global emergency stop is active; remote Git push is blocked.")
    payload = await _push_snapshot(project_id, remote)
    try:
        consume_approval(approval_id, "git_write", project_id, payload)
    except ApprovalError as exc:
        raise GitApprovalRequiredError(str(exc)) from exc
    if get_setting("system.global_stop", False):
        raise GitInspectionError("Global emergency stop became active; the Git push was stopped.")
    # Ignore repository-local credential helpers (which can be arbitrary commands).
    # Reuse only helpers explicitly configured by the user in their global Git config.
    try:
        helper_raw = await _git(
            project_id, "config", "--global", "--get-all", "credential.helper",
            limit=8192, allow_global_config=True,
        )
        global_helpers = [
            item.strip() for item in helper_raw.decode("utf-8", errors="replace").splitlines()
            if item.strip() and len(item.strip()) <= 500
        ][:5]
    except GitInspectionError:
        global_helpers = []

    # Explicit non-force refspec: no tags, no mirror, no implicit configured push refspecs.
    push_args = [
        "-c", f"remote.{remote}.mirror=false",
        "-c", "push.followTags=false",
        "-c", "push.default=nothing",
        "-c", "core.hooksPath=/dev/null",
        "-c", "http.followRedirects=false",
        "-c", "credential.helper=",
    ]
    for helper in global_helpers:
        push_args.extend(["-c", f"credential.helper={helper}"])
    await _git(
        project_id,
        *push_args,
        "push",
        "--porcelain",
        "--no-follow-tags",
        "--recurse-submodules=no",
        remote,
        payload["refspec"],
        limit=32 * 1024,
        allow_global_config=True,
        timeout=GIT_PUSH_TIMEOUT_SECONDS,
    )
    _audit(project_id, "push", f"remote={remote} branch={payload['branch']} head={payload['head_sha'][:12]}")
    return {
        "pushed": True,
        "remote": remote,
        "host": payload["host"],
        "branch": payload["branch"],
        "commit_sha": payload["head_sha"],
        "force": False,
        "note": "Only the approved branch was pushed. No tags, force update, or deployment was performed.",
    }
