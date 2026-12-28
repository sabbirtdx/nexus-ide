"""Safe project-scoped workspace listing, preview, and atomic file writes."""

from __future__ import annotations

import difflib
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
        content_bytes = _read_bounded_bytes(target, MAX_TEXT_FILE_BYTES)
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


def write_workspace_text_file(
    project_id: str,
    relative_path: str,
    content: str,
    expected_sha256: str | None,
    *,
    create_parents: bool = False,
) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative file path is required.")

    filename = parts[-1]
    parent = _ensure_parent_directory(root, parts[:-1], create=create_parents)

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
        current_hash = hashlib.sha256(_read_bounded_bytes(target, MAX_TEXT_FILE_BYTES)).hexdigest()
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


def create_workspace_directory(project_id: str, relative_path: str) -> dict:
    root = _project_root(project_id)
    parts = _relative_parts(relative_path)
    if not parts:
        raise InvalidWorkspacePathError("A relative directory path is required.")
    parent = _ensure_parent_directory(root, parts[:-1], create=True)
    target = parent / parts[-1]
    if target.is_symlink():
        raise InvalidWorkspacePathError("Symbolic links are not allowed in the workspace.")
    if target.exists():
        if target.is_dir():
            raise WorkspaceConflictError("A directory with that name already exists.")
        raise WorkspaceConflictError("A file with that name already exists.")
    target.mkdir(mode=0o700)
    return {
        "project_id": project_id,
        "path": "/".join(parts),
        "kind": "directory",
    }


def delete_workspace_entry(
    project_id: str,
    relative_path: str,
    expected_sha256: str | None,
) -> dict:
    root = _project_root(project_id)
    target = _resolve_relative(root, relative_path)
    if not target.is_file():
        raise InvalidWorkspacePathError("Only regular files can be deleted through this endpoint.")
    content_bytes = target.read_bytes()
    current_hash = hashlib.sha256(content_bytes).hexdigest()
    if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
        raise WorkspaceConflictError(
            "File changed or was not loaded before deletion. Reload it before deleting."
        )
    target.unlink()
    return {
        "project_id": project_id,
        "path": relative_path.replace("\\", "/"),
        "sha256": current_hash,
        "deleted": True,
    }


def rename_workspace_entry(
    project_id: str,
    from_path: str,
    to_path: str,
    expected_sha256: str | None,
) -> dict:
    root = _project_root(project_id)
    source = _resolve_relative(root, from_path)
    if not source.is_file():
        raise InvalidWorkspacePathError("Only regular files can be renamed through this endpoint.")

    destination_parts = _relative_parts(to_path)
    if not destination_parts:
        raise InvalidWorkspacePathError("A destination path is required.")
    destination_parent = _ensure_parent_directory(root, destination_parts[:-1], create=False)
    destination = destination_parent / destination_parts[-1]
    if destination.is_symlink():
        raise InvalidWorkspacePathError("Symbolic links are not allowed in the workspace.")
    if destination.exists():
        raise WorkspaceConflictError("Destination already exists. Choose another name.")
    if destination == source:
        raise WorkspaceConflictError("Source and destination are the same file.")

    content_bytes = source.read_bytes()
    current_hash = hashlib.sha256(content_bytes).hexdigest()
    if expected_sha256 is None or not hmac.compare_digest(expected_sha256.lower(), current_hash):
        raise WorkspaceConflictError(
            "File changed or was not loaded before renaming. Reload it before renaming."
        )
    os.rename(source, destination)
    return {
        "project_id": project_id,
        "from_path": from_path.replace("\\", "/"),
        "path": destination.relative_to(root).as_posix(),
        "sha256": current_hash,
        "renamed": True,
    }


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
        )
        for name in sorted(file_names):
            if name.casefold() in IGNORED_NAMES or name.casefold().startswith((".env", ".nexus-write-")):
                continue
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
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
                if path.stat().st_size > max_file_bytes:
                    continue
                content = _read_bounded_bytes(path, max_file_bytes).decode("utf-8")
            except (OSError, UnicodeDecodeError, WorkspaceFileTooLargeError):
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
    content_bytes = _read_bounded_bytes(candidate, MAX_TEXT_FILE_BYTES)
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
    """Copy importable text files from a local directory into the project workspace."""
    source = Path(source_path).expanduser()
    if source.is_symlink() or not source.is_dir():
        raise InvalidWorkspacePathError("Import source must be an existing, non-symlink directory.")

    root = _project_root(project_id)
    imported = 0
    skipped: list[str] = []

    for current, directory_names, file_names in os.walk(source, followlinks=False):
        directory_names[:] = sorted(
            name for name in directory_names if not name.casefold() in IGNORED_NAMES
        )
        for name in sorted(file_names):
            path = Path(current) / name
            if path.is_symlink() or path.suffix.lower() not in IMPORTABLE_SUFFIXES:
                continue
            if path.stat().st_size > MAX_TEXT_FILE_BYTES:
                continue
            try:
                data = _read_bounded_bytes(path, MAX_TEXT_FILE_BYTES)
                data.decode("utf-8")
            except (OSError, UnicodeDecodeError, WorkspaceFileTooLargeError):
                continue
            relative = path.relative_to(source)
            parts = _relative_parts(relative.as_posix())
            if not parts:
                continue
            parent = _ensure_parent_directory(root, parts[:-1], create=True)
            target = parent / parts[-1]
            if target.is_symlink() or target.exists():
                skipped.append("/".join(parts))
                continue
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            try:
                descriptor = os.open(target, flags, 0o600)
            except FileExistsError:
                skipped.append("/".join(parts))
                continue
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            imported += 1

    return {
        "project_id": project_id,
        "source_path": str(source),
        "imported": imported,
        "skipped": skipped,
    }


PREVIEW_TEXT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}
PREVIEW_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".bmp": "image/bmp",
}
PREVIEW_DOCUMENT_TYPES = {
    "text/html; charset=utf-8",
    "image/svg+xml; charset=utf-8",
    "application/xml; charset=utf-8",
}
MAX_PREVIEW_IMAGE_BYTES = 2_097_152


def preview_workspace_file(project_id: str, file_path: str) -> dict:
    """Read a workspace file for browser preview with a strict content type."""
    root = _project_root(project_id)
    target = _resolve_relative(root, file_path)
    if not target.is_file():
        raise WorkspaceEntryNotFoundError("Requested workspace entry is not a file.")

    suffix = target.suffix.lower()
    content_type = PREVIEW_TEXT_TYPES.get(suffix) or PREVIEW_IMAGE_TYPES.get(suffix)
    if content_type is None:
        raise UnsupportedTextFileError(
            "Only web text files (HTML, CSS, JS, SVG, JSON, XML, Markdown) and common images can be previewed."
        )

    limit = MAX_TEXT_FILE_BYTES if suffix in PREVIEW_TEXT_TYPES else MAX_PREVIEW_IMAGE_BYTES
    size_bytes = target.stat().st_size
    if size_bytes > limit:
        raise WorkspaceFileTooLargeError(f"File exceeds the {limit}-byte preview limit.")

    try:
        data = _read_bounded_bytes(target, limit)
    except OSError as exc:
        raise WorkspaceEntryNotFoundError("Workspace entry could not be read.") from exc

    if suffix in PREVIEW_TEXT_TYPES:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UnsupportedTextFileError("Only UTF-8 text files can be previewed.") from exc

    return {
        "content": data,
        "content_type": content_type,
        "is_document": content_type in PREVIEW_DOCUMENT_TYPES,
        "size_bytes": size_bytes,
    }
