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


def _write_workspace_file_posix(
    root: Path,
    parts: list[str],
    content_bytes: bytes,
    expected_sha256: str | None,
) -> tuple[bool, str]:
    """Write relative to pinned directory descriptors; never follow workspace symlinks."""
    import errno
    import stat

    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    root_fd = os.open(root, directory_flags)
    parent_fd = root_fd
    owned_parent_fd = False
    temporary_name = f".nexus-write-{uuid.uuid4().hex}.tmp"
    temporary_created = False
    try:
        for component in parts[:-1]:
            try:
                next_fd = os.open(component, directory_flags, dir_fd=parent_fd)
            except OSError as exc:
                if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                    raise InvalidWorkspacePathError(
                        "Symbolic links and non-directory path components are not allowed."
                    ) from exc
                if exc.errno == errno.ENOENT:
                    raise WorkspaceEntryNotFoundError("Parent directory was not found.") from exc
                raise
            if owned_parent_fd:
                os.close(parent_fd)
            parent_fd = next_fd
            owned_parent_fd = True

        target_name = parts[-1]
        exists = False
        original_mode = None
        try:
            target_fd = os.open(target_name, os.O_RDONLY | nofollow, dir_fd=parent_fd)
        except FileNotFoundError:
            target_fd = None
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.EMLINK}:
                raise InvalidWorkspacePathError("Symbolic links are not allowed for file writes.") from exc
            raise

        if target_fd is not None:
            try:
                target_stat = os.fstat(target_fd)
                if not stat.S_ISREG(target_stat.st_mode):
                    raise WorkspaceEntryNotFoundError("Target path is not a regular file.")
                if target_stat.st_size > MAX_TEXT_FILE_BYTES:
                    raise WorkspaceFileTooLargeError("Existing file exceeds the safe write limit.")
                current = bytearray()
                while True:
                    chunk = os.read(target_fd, min(65536, MAX_TEXT_FILE_BYTES + 1 - len(current)))
                    if not chunk:
                        break
                    current.extend(chunk)
                    if len(current) > MAX_TEXT_FILE_BYTES:
                        raise WorkspaceFileTooLargeError("Existing file exceeds the safe write limit.")
                current_hash = hashlib.sha256(current).hexdigest()
                if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
                    raise WorkspaceConflictError(
                        "File changed or was not loaded before editing. Reload it before saving."
                    )
                original_mode = stat.S_IMODE(target_stat.st_mode)
                exists = True
            finally:
                os.close(target_fd)
        elif expected_sha256 is not None:
            raise WorkspaceConflictError("File no longer exists. Reload the workspace before saving.")

        temporary_fd = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow,
            0o600,
            dir_fd=parent_fd,
        )
        temporary_created = True
        try:
            with os.fdopen(temporary_fd, "wb") as handle:
                handle.write(content_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            if original_mode is not None:
                os.chmod(temporary_name, original_mode, dir_fd=parent_fd, follow_symlinks=False)
            # Both names are resolved against the same pinned directory descriptor.
            # Replacing a raced-in symlink replaces the link itself; it never follows it.
            os.replace(
                temporary_name,
                target_name,
                src_dir_fd=parent_fd,
                dst_dir_fd=parent_fd,
            )
            temporary_created = False
            try:
                os.fsync(parent_fd)
            except OSError:
                pass
        finally:
            if temporary_created:
                try:
                    os.unlink(temporary_name, dir_fd=parent_fd)
                except OSError:
                    pass

        return not exists, hashlib.sha256(content_bytes).hexdigest()
    finally:
        if owned_parent_fd:
            os.close(parent_fd)
        os.close(root_fd)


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

    content_bytes = content.encode("utf-8")
    if len(content_bytes) > MAX_TEXT_FILE_BYTES:
        raise WorkspaceFileTooLargeError(
            f"File exceeds the {MAX_TEXT_FILE_BYTES}-byte write limit."
        )

    # POSIX dir_fd operations pin the parent directory and reject symlinks at
    # every traversed component. Windows uses the guarded path-based fallback.
    supports_dir_fd = os.name == "posix" and os.open in os.supports_dir_fd and os.replace in os.supports_dir_fd
    if supports_dir_fd:
        created, digest = _write_workspace_file_posix(
            root, parts, content_bytes, expected_sha256
        )
    else:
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
            if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
                raise WorkspaceConflictError(
                    "File changed or was not loaded before editing. Reload it before saving."
                )
        elif expected_sha256 is not None:
            raise WorkspaceConflictError("File no longer exists. Reload the workspace before saving.")

        temporary = parent / f".nexus-write-{uuid.uuid4().hex}.tmp"
        file_descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            if exists:
                os.chmod(temporary, target.stat().st_mode & 0o777)
            # Re-check the parent and target immediately before replacement.
            if parent.resolve(strict=True) != (root / parent_relative).resolve(strict=True):
                raise InvalidWorkspacePathError("Workspace parent changed during save.")
            if target.is_symlink():
                raise InvalidWorkspacePathError("Symbolic links are not allowed for file writes.")
            os.replace(temporary, target)
            try:
                directory_fd = os.open(parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        created = not exists
        digest = hashlib.sha256(content_bytes).hexdigest()

    return {
        "project_id": project_id,
        "path": relative_path.replace("\\", "/"),
        "size_bytes": len(content_bytes),
        "sha256": digest,
        "created": created,
    }
