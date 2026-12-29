"""Safe project-scoped workspace listing, preview, and atomic file writes."""

from __future__ import annotations

import difflib
import hashlib
import hmac
import os
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.database.connection import get_workspace_root, get_data_dir
from app.projects.service import ProjectNotFoundError, get_project
from app.core.windows_acl import is_reparse_point, secure_directory
from app.workspace.secure_fs import (
    UnsafeFilesystemPath, FileConflict, read_file as secure_read_file,
    atomic_write as secure_atomic_write, delete_file as secure_delete_file,
    rename_file as secure_rename_file, parent_handle as secure_parent_handle,
    directory_handle as secure_directory_handle,
)

MAX_DIRECTORY_ENTRIES = 250
MAX_TEXT_FILE_BYTES = 1_048_576
MAX_PREVIEW_IMAGE_BYTES = 5 * 1_048_576
PREVIEW_TEXT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".ts": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".py": "text/plain; charset=utf-8",
    ".sh": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
}
PREVIEW_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
PREVIEW_DOCUMENT_TYPES = {"text/html; charset=utf-8", "text/html"}
MAX_IMPORT_FILES = 1_000
MAX_IMPORT_TOTAL_BYTES = 50 * 1_048_576
MAX_IMPORT_ENTRIES = 5_000
MAX_IMPORT_SECONDS = 15.0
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


def _read_bounded_bytes(path: Path, limit: int) -> bytes:
    """Read at most limit + 1 bytes so concurrent file growth cannot bypass limits."""
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise WorkspaceFileTooLargeError(f"File exceeds the {limit}-byte workspace limit.")
    return data


def _project_root(project_id: str) -> Path:
    project = get_project(project_id)
    workspace_root = get_workspace_root().expanduser().resolve()
    configured_project_root = workspace_root / project["workspace_path"]
    if configured_project_root.is_symlink():
        raise InvalidWorkspacePathError("Project workspace directory cannot be a symbolic link.")
    try:
        project_root = configured_project_root.resolve(strict=True)
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Project workspace directory was not found.") from exc

    if project_root == workspace_root or workspace_root not in project_root.parents:
        raise InvalidWorkspacePathError("Project workspace is outside the configured root.")
    if not project_root.is_dir():
        raise WorkspaceEntryNotFoundError("Project workspace directory was not found.")
    if os.name != "nt":
        os.chmod(workspace_root, 0o700)
        os.chmod(project_root, 0o700)
    else:
        try:
            secure_directory(workspace_root)
            secure_directory(project_root)
        except Exception as exc:
            raise InvalidWorkspacePathError("Workspace root ACL could not be secured.") from exc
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
    parts = _relative_parts(relative_path)
    entries = []
    truncated = False
    try:
        with secure_directory_handle(root, parts) as (fd, directory):
            iterator = os.scandir(fd if fd is not None else directory)
            with iterator:
                for entry in iterator:
                    if entry.name.casefold() in IGNORED_NAMES or entry.name.casefold().startswith((".env", ".nexus-write-")):
                        continue
                    if entry.is_symlink():
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if entry.is_dir(follow_symlinks=False):
                        kind, size_bytes = "directory", None
                    elif entry.is_file(follow_symlinks=False):
                        kind, size_bytes = "file", info.st_size
                    else:
                        continue
                    if len(entries) >= MAX_DIRECTORY_ENTRIES:
                        truncated = True
                        break
                    relative_entry = PurePosixPath(*parts, entry.name).as_posix()
                    entries.append({
                        "name": entry.name, "path": relative_entry, "kind": kind,
                        "size_bytes": size_bytes,
                        "modified_at": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
                    })
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Requested workspace directory was not found.") from exc
    entries.sort(key=lambda item: (item["kind"] != "directory", item["name"].casefold()))
    normalized = "/".join(parts)
    return {
        "project_id": project_id,
        "current_path": normalized,
        "parent_path": PurePosixPath(normalized).parent.as_posix() if normalized and PurePosixPath(normalized).parent.as_posix() != "." else None,
        "entries": entries,
        "truncated": truncated,
    }
def read_workspace_text_file(project_id: str, relative_path: str) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    try:
        content_bytes = secure_read_file(root, parts, MAX_TEXT_FILE_BYTES)
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError(f"File exceeds the {MAX_TEXT_FILE_BYTES}-byte preview limit.") from exc
        raise
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry was not found.") from exc
    except OSError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry could not be read.") from exc
    try:
        content = content_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedTextFileError("Only UTF-8 text files can be previewed.") from exc
    return {"project_id": project_id, "path": "/".join(parts), "size_bytes": len(content_bytes),
            "content": content, "sha256": hashlib.sha256(content_bytes).hexdigest(), "encoding": "utf-8"}
def _ensure_parent_directory(root: Path, parent_parts: list[str], *, create: bool) -> Path:
    """Resolve a parent directory, optionally creating missing directories safely."""
    candidate = root
    for part in parent_parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise InvalidWorkspacePathError("Symbolic links are not followed by the workspace API.")
        if candidate.exists():
            if not candidate.is_dir():
                raise WorkspaceEntryNotFoundError("A workspace path component is not a directory.")
            continue
        if not create:
            raise WorkspaceEntryNotFoundError("Parent directory was not found.")
        try:
            candidate.mkdir(mode=0o700)
        except FileExistsError:
            if candidate.is_symlink() or not candidate.is_dir():
                raise InvalidWorkspacePathError("Workspace path could not be created safely.") from None
    resolved = candidate.resolve(strict=True)
    if resolved != root and root not in resolved.parents:
        raise InvalidWorkspacePathError("Resolved path is outside the project workspace.")
    return resolved



def write_workspace_text_file(project_id: str, relative_path: str, content: str,
                              expected_sha256: str | None, *, create_parents: bool = False) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")
    data = content.encode("utf-8")
    if len(data) > MAX_TEXT_FILE_BYTES:
        raise WorkspaceFileTooLargeError(f"File exceeds the {MAX_TEXT_FILE_BYTES}-byte write limit.")
    try:
        created, digest = secure_atomic_write(root, parts, data, expected_sha256, create_parents=create_parents)
    except FileConflict as exc:
        raise WorkspaceConflictError(str(exc)) from exc
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Parent directory was not found.") from exc
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError("Existing file exceeds the safe write limit.") from exc
        raise
    return {"project_id": project_id, "path": "/".join(parts), "size_bytes": len(data),
            "sha256": digest, "created": created}

def create_workspace_directory(project_id: str, relative_path: str) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative directory path is required.")
    try:
        with secure_parent_handle(root, parts, create=True) as (fd, name, parent):
            if fd is None:
                target = parent / name
                if target.is_symlink() or target.exists():
                    raise WorkspaceConflictError("A file or directory with that name already exists.")
                target.mkdir(mode=0o700)
                if os.name == "nt":
                    secure_directory(target)
            else:
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError as exc:
                    raise WorkspaceConflictError("A file or directory with that name already exists.") from exc
                if os.name == "nt":
                    secure_directory(parent / name)
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    return {"project_id": project_id, "path": "/".join(parts), "kind": "directory"}

def delete_workspace_entry(project_id: str, relative_path: str, expected_sha256: str | None) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")
    try:
        digest = secure_delete_file(root, parts, expected_sha256 or "")
    except FileConflict as exc:
        raise WorkspaceConflictError(str(exc)) from exc
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry was not found.") from exc
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError("File exceeds the safe mutation limit.") from exc
        raise
    return {"project_id": project_id, "path": "/".join(parts), "sha256": digest, "deleted": True}

def rename_workspace_entry(project_id: str, from_path: str, to_path: str,
                           expected_sha256: str | None) -> dict:
    root = _project_root(project_id)
    source_parts = _relative_parts(from_path)
    destination_parts = _relative_parts(to_path)
    if not source_parts or not destination_parts:
        raise InvalidWorkspacePathError("Source and destination paths are required.")
    try:
        digest = secure_rename_file(root, source_parts, destination_parts, expected_sha256 or "")
    except FileConflict as exc:
        raise WorkspaceConflictError(str(exc)) from exc
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Source or destination parent was not found.") from exc
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError("File exceeds the safe mutation limit.") from exc
        raise
    return {"project_id": project_id, "from_path": "/".join(source_parts),
            "path": "/".join(destination_parts), "sha256": digest, "renamed": True}
def search_workspace_files(
    project_id: str,
    query: str,
    *,
    max_matches: int = 80,
    max_files: int = 2000,
    max_file_bytes: int = 524_288,
) -> dict:
    root = _project_root(project_id)
    needle = query.strip()
    if len(needle) < 2:
        raise ValueError("Search query must be at least 2 characters long.")
    lowered = needle.casefold()
    matches: list[dict] = []
    scanned_files = 0
    truncated = False

    for current, directory_names, file_names in os.walk(root, followlinks=False):
        directory_names[:] = sorted(
            name
            for name in directory_names
            if name.casefold() not in IGNORED_NAMES
            and not name.casefold().startswith((".env", ".nexus-write-"))
            and not (Path(current) / name).is_symlink()
            and not (os.name == "nt" and is_reparse_point(Path(current) / name))
        )
        for name in sorted(file_names):
            if name.casefold() in IGNORED_NAMES or name.casefold().startswith((".env", ".nexus-write-")):
                continue
            path = Path(current) / name
            if path.is_symlink() or (os.name == "nt" and is_reparse_point(path)) or not path.is_file():
                continue
            if scanned_files >= max_files:
                truncated = True
                break
            scanned_files += 1
            relative = path.relative_to(root).as_posix()
            path_hit = lowered in relative.casefold()
            if path_hit:
                matches.append({
                    "path": relative,
                    "line": 0,
                    "kind": "path",
                    "text": relative,
                })
                if len(matches) >= max_matches:
                    truncated = True
                    break
            try:
                content = secure_read_file(root, _relative_parts(relative), max_file_bytes).decode("utf-8")
            except (OSError, UnicodeDecodeError, WorkspaceFileTooLargeError, ValueError):
                continue
            if "\x00" in content:
                continue
            for line_number, line in enumerate(content.splitlines(), start=1):
                if lowered in line.casefold():
                    matches.append({
                        "path": relative,
                        "line": line_number,
                        "kind": "content",
                        "text": line.strip()[:240],
                    })
                    if len(matches) >= max_matches:
                        truncated = True
                        break
            if truncated:
                break
        if truncated:
            break

    return {
        "project_id": project_id,
        "query": needle,
        "matches": matches,
        "scanned_files": scanned_files,
        "truncated": truncated,
    }


def normalize_workspace_relative_path(relative_path: str) -> str:
    """Validate and normalize a project-relative path for proposals and tools."""
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")
    return "/".join(parts)


def inspect_workspace_file(project_id: str, relative_path: str) -> dict:
    """Inspect a file without following symlinks or leaving the project workspace."""
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")
    candidate = root
    for part in parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise InvalidWorkspacePathError("Symbolic links are not followed by the workspace API.")
        if not candidate.exists():
            return {
                "project_id": project_id,
                "path": "/".join(parts),
                "exists": False,
                "is_file": False,
                "sha256": None,
                "size_bytes": 0,
            }
    if candidate != root and root not in candidate.resolve(strict=True).parents:
        raise InvalidWorkspacePathError("Resolved path is outside the project workspace.")
    if not candidate.is_file():
        return {
            "project_id": project_id,
            "path": "/".join(parts),
            "exists": True,
            "is_file": False,
            "sha256": None,
            "size_bytes": candidate.stat().st_size if candidate.exists() else 0,
        }
    try:
        content_bytes = secure_read_file(root, parts, MAX_TEXT_FILE_BYTES)
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError("File exceeds the safe inspection limit.") from exc
        raise
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry was not found.") from exc
    return {
        "project_id": project_id,
        "path": "/".join(parts),
        "exists": True,
        "is_file": True,
        "sha256": hashlib.sha256(content_bytes).hexdigest(),
        "size_bytes": len(content_bytes),
    }


def project_workspace_root(project_id: str) -> Path:
    """Return the validated absolute root directory of a project's workspace."""
    return _project_root(project_id)


def is_ignored_workspace_name(name: str) -> bool:
    lowered = name.casefold()
    return lowered in IGNORED_NAMES or lowered.startswith((".env", ".nexus-write-"))


IMPORTABLE_SUFFIXES = {
    ".py", ".txt", ".md", ".json", ".js", ".ts", ".css", ".html", ".sh",
    ".sql", ".yaml", ".yml", ".csv", ".xml",
}


def diff_workspace_files(project_id: str, from_path: str, to_path: str) -> dict:
    """Return a unified diff between two workspace text files."""
    source = read_workspace_text_file(project_id, from_path)
    target = read_workspace_text_file(project_id, to_path)
    source_lines = source["content"].splitlines()
    target_lines = target["content"].splitlines()
    diff_lines = list(
        difflib.unified_diff(
            source_lines,
            target_lines,
            fromfile=f"a/{from_path}",
            tofile=f"b/{to_path}",
            lineterm="",
        )
    )
    lines_added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
    lines_removed = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))
    return {
        "project_id": project_id,
        "from_path": from_path.replace("\\", "/"),
        "to_path": to_path.replace("\\", "/"),
        "lines_added": lines_added,
        "lines_removed": lines_removed,
        "diff": diff_lines,
    }



def import_workspace_directory(project_id: str, source_path: str) -> dict:
    """Copy a bounded set of importable text files into the project workspace."""
    source_input = Path(source_path).expanduser()
    if source_input.is_symlink() or not source_input.is_dir():
        raise InvalidWorkspacePathError("Import source must be an existing, non-symlink directory.")
    absolute_source = Path(os.path.abspath(source_input))
    cursor = Path(absolute_source.anchor)
    for component in absolute_source.parts[1:]:
        cursor = cursor / component
        if cursor.is_symlink():
            raise InvalidWorkspacePathError("Import source path cannot contain symbolic links.")
    source = absolute_source.resolve(strict=True)
    root = _project_root(project_id)
    workspace_base = get_workspace_root().expanduser().resolve()
    data_base = get_data_dir().expanduser().resolve()
    if any(
        source == boundary or source in boundary.parents or boundary in source.parents
        for boundary in (workspace_base, data_base)
    ):
        raise InvalidWorkspacePathError("Import source cannot overlap NEXUS data or workspace directories.")
    imported = 0
    skipped: list[str] = []
    total_bytes = 0
    visited_files = 0
    visited_entries = 0
    started_at = time.monotonic()
    for current, directory_names, file_names in os.walk(source, followlinks=False):
        visited_entries += len(directory_names) + len(file_names)
        if visited_entries > MAX_IMPORT_ENTRIES or time.monotonic() - started_at > MAX_IMPORT_SECONDS:
            raise WorkspaceFileTooLargeError("Import exceeded its entry-count or time limit.")
        directory_names[:] = sorted(
            name for name in directory_names
            if name.casefold() not in IGNORED_NAMES
            and not name.casefold().startswith((".env", ".nexus-write-"))
            and not (Path(current) / name).is_symlink()
        )
        for name in sorted(file_names):
            path = Path(current) / name
            if path.is_symlink() or path.suffix.lower() not in IMPORTABLE_SUFFIXES:
                continue
            visited_files += 1
            if visited_files > MAX_IMPORT_FILES:
                raise WorkspaceFileTooLargeError(f"Import exceeds the {MAX_IMPORT_FILES}-file limit.")
            try:
                info = path.stat(follow_symlinks=False)
                if not path.is_file() or info.st_size > MAX_TEXT_FILE_BYTES:
                    skipped.append(path.relative_to(source).as_posix())
                    continue
                if total_bytes + info.st_size > MAX_IMPORT_TOTAL_BYTES:
                    raise WorkspaceFileTooLargeError(f"Import exceeds the {MAX_IMPORT_TOTAL_BYTES}-byte total limit.")
                data = _read_bounded_bytes(path, MAX_TEXT_FILE_BYTES)
                data.decode("utf-8")
                if total_bytes + len(data) > MAX_IMPORT_TOTAL_BYTES:
                    raise WorkspaceFileTooLargeError(f"Import exceeds the {MAX_IMPORT_TOTAL_BYTES}-byte total limit.")
            except WorkspaceFileTooLargeError:
                raise
            except UnicodeDecodeError:
                # Binary or non-UTF-8 files are intentionally ignored, not
                # reported as import conflicts.
                continue
            except OSError:
                skipped.append(path.relative_to(source).as_posix())
                continue
            relative = path.relative_to(source)
            parts = _relative_parts(relative.as_posix())
            if not parts:
                continue
            try:
                with secure_parent_handle(root, parts, create=True) as (fd, filename, parent):
                    if fd is None:
                        target = parent / filename
                        if target.is_symlink() or target.exists():
                            skipped.append("/".join(parts))
                            continue
                        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                    else:
                        try:
                            descriptor = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                        except FileExistsError:
                            skipped.append("/".join(parts))
                            continue
                    with os.fdopen(descriptor, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
            except FileExistsError:
                skipped.append("/".join(parts))
                continue
            except UnsafeFilesystemPath as exc:
                raise InvalidWorkspacePathError(str(exc)) from exc
            imported += 1
            total_bytes += len(data)
    return {"project_id": project_id, "source_path": str(source), "imported": imported,
            "skipped": skipped, "total_bytes": total_bytes}

def preview_workspace_file(project_id: str, file_path: str) -> dict:
    """Read a workspace preview through a no-follow descriptor."""
    root = _project_root(project_id)
    parts = _relative_parts(file_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")
    suffix = Path(parts[-1]).suffix.lower()
    content_type = PREVIEW_TEXT_TYPES.get(suffix) or PREVIEW_IMAGE_TYPES.get(suffix)
    if content_type is None:
        raise UnsupportedTextFileError("This file type cannot be previewed.")
    limit = MAX_TEXT_FILE_BYTES if suffix in PREVIEW_TEXT_TYPES else MAX_PREVIEW_IMAGE_BYTES
    try:
        data = secure_read_file(root, parts, limit)
    except ValueError as exc:
        if str(exc) == "file_too_large":
            raise WorkspaceFileTooLargeError(f"File exceeds the {limit}-byte preview limit.") from exc
        raise
    except UnsafeFilesystemPath as exc:
        raise InvalidWorkspacePathError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry was not found.") from exc
    except OSError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry could not be read.") from exc
    if suffix in PREVIEW_TEXT_TYPES:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UnsupportedTextFileError("Only UTF-8 text files can be previewed.") from exc
    return {"content": data, "content_type": content_type,
            "is_document": content_type in PREVIEW_DOCUMENT_TYPES, "size_bytes": len(data)}
