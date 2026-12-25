"""Safe project-scoped workspace listing, preview, and atomic file writes."""

from __future__ import annotations

import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.database.connection import get_workspace_root
from app.projects.service import ProjectNotFoundError, get_project

MAX_DIRECTORY_ENTRIES = 250
MAX_TEXT_FILE_BYTES = 1_048_576
IGNORED_NAMES = {
    ".git",
    ".ssh",
    ".aws",
    ".nexus",
    "node_modules",
    ".venv",
    "__pycache__",
    "dist",
    "build",
}


class InvalidWorkspacePathError(Exception):
    """Raised when a requested path escapes or violates workspace policy."""


class WorkspaceEntryNotFoundError(Exception):
    """Raised when a requested file or directory does not exist."""


class WorkspaceFileTooLargeError(Exception):
    """Raised when a file exceeds the safe preview or write limit."""


class UnsupportedTextFileError(Exception):
    """Raised when a file cannot be decoded as UTF-8 text."""


class WorkspaceConflictError(Exception):
    """Raised when a file changed since the client last read it."""


def _project_root(project_id: str) -> Path:
    project = get_project(project_id)
    workspace_root = get_workspace_root().expanduser().resolve()
    try:
        project_root = (workspace_root / project["workspace_path"]).resolve(strict=True)
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Project workspace directory was not found.") from exc

    if project_root == workspace_root or workspace_root not in project_root.parents:
        raise InvalidWorkspacePathError("Project workspace is outside the configured root.")
    if not project_root.is_dir():
        raise WorkspaceEntryNotFoundError("Project workspace directory was not found.")
    return project_root


def _relative_parts(relative_path: str) -> list[str]:
    normalized = relative_path.replace("\\", "/")
    if "\x00" in normalized:
        raise InvalidWorkspacePathError("Null bytes are not allowed in workspace paths.")

    posix_path = PurePosixPath(normalized)
    windows_path = PureWindowsPath(relative_path)
    if posix_path.is_absolute() or windows_path.is_absolute() or windows_path.drive:
        raise InvalidWorkspacePathError("Absolute paths are not allowed.")
    if any(part == ".." for part in posix_path.parts):
        raise InvalidWorkspacePathError("Parent-directory traversal is not allowed.")

    parts = [part for part in posix_path.parts if part not in {"", "."}]
    for part in parts:
        if part.casefold() in IGNORED_NAMES or part.casefold().startswith((".env", ".nexus-write-")):
            raise InvalidWorkspacePathError("This workspace path is excluded by policy.")
    return parts


def _resolve_relative(root: Path, relative_path: str, *, allow_root: bool = False) -> Path:
    parts = _relative_parts(relative_path)
    if not parts:
        if allow_root:
            return root
        raise InvalidWorkspacePathError("A relative file path is required.")

    candidate = root
    for part in parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise InvalidWorkspacePathError("Symbolic links are not followed by the workspace API.")

    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry was not found.") from exc

    if root not in resolved.parents:
        raise InvalidWorkspacePathError("Resolved path is outside the project workspace.")
    return resolved


def list_workspace_entries(project_id: str, relative_path: str = "") -> dict:
    root = _project_root(project_id)
    directory = _resolve_relative(root, relative_path, allow_root=True)
    if not directory.is_dir():
        raise WorkspaceEntryNotFoundError("Requested workspace path is not a directory.")

    entries = []
    truncated = False
    with os.scandir(directory) as iterator:
        for entry in iterator:
            if entry.name.casefold() in IGNORED_NAMES or entry.name.casefold().startswith((".env", ".nexus-write-")):
                continue
            if entry.is_symlink():
                continue

            path = Path(entry.path)
            stat = entry.stat(follow_symlinks=False)
            if entry.is_dir(follow_symlinks=False):
                kind = "directory"
                size_bytes = None
            elif entry.is_file(follow_symlinks=False):
                kind = "file"
                size_bytes = stat.st_size
            else:
                continue

            if len(entries) >= MAX_DIRECTORY_ENTRIES:
                truncated = True
                break

            relative_entry = path.relative_to(root).as_posix()
            entries.append({
                "name": entry.name,
                "path": relative_entry,
                "kind": kind,
                "size_bytes": size_bytes,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            })

    entries.sort(key=lambda item: (item["kind"] != "directory", item["name"].casefold()))
    return {
        "project_id": project_id,
        "current_path": relative_path.replace("\\", "/").strip("/"),
        "parent_path": (
            PurePosixPath(relative_path.replace("\\", "/")).parent.as_posix()
            if relative_path and PurePosixPath(relative_path.replace("\\", "/")).parent.as_posix() != "."
            else None
        ),
        "entries": entries,
        "truncated": truncated,
    }


def read_workspace_text_file(project_id: str, relative_path: str) -> dict:
    root = _project_root(project_id)
    target = _resolve_relative(root, relative_path)
    if not target.is_file():
        raise WorkspaceEntryNotFoundError("Requested workspace entry is not a file.")

    size_bytes = target.stat().st_size
    if size_bytes > MAX_TEXT_FILE_BYTES:
        raise WorkspaceFileTooLargeError(
            f"File exceeds the {MAX_TEXT_FILE_BYTES}-byte preview limit."
        )

    try:
        content_bytes = target.read_bytes()
        content = content_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedTextFileError("Only UTF-8 text files can be previewed.") from exc

    return {
        "project_id": project_id,
        "path": relative_path.replace("\\", "/"),
        "size_bytes": len(content_bytes),
        "content": content,
        "sha256": hashlib.sha256(content_bytes).hexdigest(),
        "encoding": "utf-8",
    }


def write_workspace_text_file(
    project_id: str,
    relative_path: str,
    content: str,
    expected_sha256: str | None,
) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")

    filename = parts[-1]
    parent_relative = "/".join(parts[:-1])
    parent = _resolve_relative(root, parent_relative, allow_root=True)
    if not parent.is_dir():
        raise WorkspaceEntryNotFoundError("Parent directory was not found.")

    target = parent / filename
    if target.is_symlink():
        raise InvalidWorkspacePathError("Symbolic links are not followed by the workspace API.")

    exists = target.exists()
    if exists and not target.is_file():
        raise WorkspaceEntryNotFoundError("Target path is not a regular file.")

    if exists:
        current_size = target.stat().st_size
        if current_size > MAX_TEXT_FILE_BYTES:
            raise WorkspaceFileTooLargeError("Existing file exceeds the safe write limit.")
        current_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if expected_sha256 is None or not hmac.compare_digest(
            expected_sha256.lower(), current_hash
        ):
            raise WorkspaceConflictError(
                "File changed or was not loaded before editing. Reload it before saving."
            )
    elif expected_sha256 is not None:
        raise WorkspaceConflictError("File no longer exists. Reload the workspace before saving.")

    content_bytes = content.encode("utf-8")
    if len(content_bytes) > MAX_TEXT_FILE_BYTES:
        raise WorkspaceFileTooLargeError(
            f"File exceeds the {MAX_TEXT_FILE_BYTES}-byte write limit."
        )

    temporary = parent / f".nexus-write-{uuid.uuid4().hex}.tmp"
    file_descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(file_descriptor, "wb") as handle:
            handle.write(content_bytes)
            handle.flush()
            os.fsync(handle.fileno())

        if exists:
            os.chmod(temporary, target.stat().st_mode & 0o777)

        os.replace(temporary, target)
        try:
            directory_fd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            # Directory fsync is not supported on every platform.
            pass
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "project_id": project_id,
        "path": relative_path.replace("\\", "/"),
        "size_bytes": len(content_bytes),
        "sha256": hashlib.sha256(content_bytes).hexdigest(),
        "created": not exists,
    }
