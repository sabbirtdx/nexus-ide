"""Disposable workspace copies and text-only change extraction for OpenCode ACP."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path

from app.database.connection import get_data_dir
from app.workspace.service import (
    InvalidWorkspacePathError,
    WorkspaceFileTooLargeError,
    inspect_workspace_file,
    is_ignored_workspace_name,
    project_workspace_root,
)

MAX_COPY_FILES = 2_000
MAX_COPY_TOTAL_BYTES = 50 * 1024 * 1024
MAX_COPY_FILE_BYTES = 1_048_576
MAX_CHANGED_FILES = 100
MAX_DIFF_FILES = 5_000
MAX_PROPOSAL_FILE_BYTES = 1_048_576
MAX_PROPOSAL_TOTAL_BYTES = 2_000_000
MAX_PROPOSAL_FILES = 20

EXCLUDED_NAMES = frozenset({"opencode.json", "opencode.jsonc", ".opencode"})
EXCLUDED_DIR_NAMES = EXCLUDED_NAMES | frozenset(
    {".git", ".ssh", ".aws", ".nexus", "node_modules", ".venv", "__pycache__", "dist", "build"}
)


class OpenCodeWorkspaceError(Exception):
    """Raised when a project cannot be safely prepared for an OpenCode session."""


@dataclass
class PreparedWorkspace:
    session_id: str
    session_dir: Path
    workspace_dir: Path
    base_hashes: dict[str, str] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)


def _is_excluded_name(name: str) -> bool:
    return name.casefold() in EXCLUDED_NAMES or is_ignored_workspace_name(name)


def _is_excluded_dir(name: str) -> bool:
    return name.casefold() in EXCLUDED_DIR_NAMES or is_ignored_workspace_name(name)


def _read_regular_bounded(path: Path, *, max_bytes: int, nofollow: bool = True) -> bytes | None:
    """Read a regular file with O_NOFOLLOW and a hard size bound; None if too large/special."""
    flags = os.O_RDONLY
    if nofollow and hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if info.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65_536, max_bytes - total + 1))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                return None
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def _write_private(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("Could not write isolated workspace file.")
            view = view[written:]
        if os.name != "nt":
            os.chmod(path, 0o600)
    finally:
        os.close(fd)


def sessions_root() -> Path:
    root = get_data_dir() / "opencode-sessions"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(root, 0o700)
    return root


def diagnostics_root() -> Path:
    root = get_data_dir() / "opencode-diagnostics"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(root, 0o700)
    return root


def prepare_workspace(project_id: str, session_id: str) -> PreparedWorkspace:
    """Copy regular project files into a fresh private directory, excluding secrets/deps."""
    source = project_workspace_root(project_id)
    if not source.is_dir():
        raise OpenCodeWorkspaceError("Project workspace directory does not exist.")
    root = sessions_root()
    session_dir = root / session_id
    workspace_dir = session_dir / "workspace"
    try:
        session_dir.mkdir(mode=0o700)
        workspace_dir.mkdir(mode=0o700)
        if os.name != "nt":
            os.chmod(session_dir, 0o700)
            os.chmod(workspace_dir, 0o700)
    except OSError as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise OpenCodeWorkspaceError(f"Could not create an isolated workspace copy: {exc}") from exc

    prepared = PreparedWorkspace(
        session_id=session_id, session_dir=session_dir, workspace_dir=workspace_dir
    )
    count = 0
    total = 0
    try:
        for current, dirnames, filenames in os.walk(source, topdown=True, followlinks=False):
            current_path = Path(current)
            kept_dirs: list[str] = []
            for name in sorted(dirnames):
                candidate = current_path / name
                if _is_excluded_dir(name) or candidate.is_symlink():
                    continue
                kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for name in sorted(filenames):
                if _is_excluded_name(name):
                    continue
                source_file = current_path / name
                if source_file.is_symlink():
                    continue
                relative = source_file.relative_to(source).as_posix()
                data = _read_regular_bounded(source_file, max_bytes=MAX_COPY_FILE_BYTES)
                if data is None:
                    if not source_file.is_symlink():
                        prepared.skipped.append(
                            {"path": relative, "reason": "file_too_large_or_unreadable"}
                        )
                    continue
                count += 1
                total += len(data)
                if count > MAX_COPY_FILES:
                    raise OpenCodeWorkspaceError(
                        f"Project has more than {MAX_COPY_FILES} copyable files for an OpenCode session."
                    )
                if total > MAX_COPY_TOTAL_BYTES:
                    raise OpenCodeWorkspaceError(
                        f"Project exceeds the {MAX_COPY_TOTAL_BYTES // (1024 * 1024)} MB isolated-copy limit."
                    )
                destination = workspace_dir / relative
                destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if os.name != "nt":
                    os.chmod(destination.parent, 0o700)
                _write_private(destination, data)
                prepared.base_hashes[relative] = hashlib.sha256(data).hexdigest()
    except OpenCodeWorkspaceError:
        cleanup_session_dir(session_dir)
        raise
    except OSError as exc:
        cleanup_session_dir(session_dir)
        raise OpenCodeWorkspaceError(f"Could not copy the project workspace: {exc}") from exc
    return prepared


def cleanup_session_dir(session_dir: Path) -> None:
    """Remove a disposable session copy without touching the project workspace."""
    with contextlib.suppress(OSError):
        root = sessions_root().resolve()
        resolved = session_dir.resolve()
        if resolved == root or root not in resolved.parents:
            return
        if session_dir.is_symlink():
            return
        shutil.rmtree(session_dir, ignore_errors=True)


def cleanup_all_session_dirs() -> int:
    """Remove leftover session copies from crashed previous runtime processes."""
    root = sessions_root()
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if entry.is_symlink() or not entry.is_dir():
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    diag = diagnostics_root()
    with contextlib.suppress(OSError):
        for entry in list(diag.iterdir()):
            if entry.is_symlink() or not entry.is_dir():
                continue
            shutil.rmtree(entry, ignore_errors=True)
    return removed


def collect_changes(
    prepared: PreparedWorkspace,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Collect changed/new/deleted regular text files from the disposable copy."""
    workspace = prepared.workspace_dir
    present: set[str] = set()
    changes: list[dict[str, str]] = []
    skipped = list(prepared.skipped)
    scanned = 0
    capped = False
    for current, dirnames, filenames in os.walk(workspace, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_dirs: list[str] = []
        for name in sorted(dirnames):
            candidate = current_path / name
            if _is_excluded_dir(name) or candidate.is_symlink():
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            if _is_excluded_name(name):
                continue
            file_path = current_path / name
            if file_path.is_symlink():
                continue
            relative = file_path.relative_to(workspace).as_posix()
            present.add(relative)
            scanned += 1
            if scanned > MAX_DIFF_FILES:
                raise OpenCodeWorkspaceError(
                    f"OpenCode created more than {MAX_DIFF_FILES} files; refusing to build a proposal."
                )
            data = _read_regular_bounded(file_path, max_bytes=MAX_COPY_FILE_BYTES, nofollow=True)
            if data is None:
                if len(changes) < MAX_CHANGED_FILES:
                    skipped.append(
                        {"path": relative, "reason": "file_too_large_binary_or_unreadable"}
                    )
                continue
            digest = hashlib.sha256(data).hexdigest()
            if prepared.base_hashes.get(relative) == digest:
                continue
            if len(data) > MAX_PROPOSAL_FILE_BYTES:
                skipped.append({"path": relative, "reason": "exceeds_proposal_file_limit"})
                continue
            if b"\x00" in data:
                skipped.append({"path": relative, "reason": "binary_file"})
                continue
            try:
                content = data.decode("utf-8")
            except UnicodeDecodeError:
                skipped.append({"path": relative, "reason": "non_utf8_file"})
                continue
            if len(changes) >= MAX_CHANGED_FILES:
                capped = True
                continue
            changes.append(
                {
                    "path": relative,
                    "action": "write",
                    "content": content,
                    "rationale": "Changed by OpenCode in the disposable session workspace copy.",
                }
            )

    for relative in sorted(set(prepared.base_hashes) - present):
        if len(changes) >= MAX_CHANGED_FILES:
            capped = True
            continue
        changes.append(
            {
                "path": relative,
                "action": "delete",
                "content": "",
                "rationale": "Deleted by OpenCode in the disposable session workspace copy.",
            }
        )
    if capped:
        skipped.append({"path": "*", "reason": "changed_file_limit_reached"})
    changes.sort(key=lambda item: item["path"])
    return changes, skipped[: MAX_CHANGED_FILES * 2 + len(prepared.skipped)]


def verify_unchanged(
    project_id: str, prepared: PreparedWorkspace, changes: list[dict[str, str]]
) -> list[dict[str, str]]:
    """Ensure original project files still match the start snapshot before proposing."""
    conflicts: list[dict[str, str]] = []
    for change in changes:
        relative = change["path"]
        expected = prepared.base_hashes.get(relative)
        try:
            info = inspect_workspace_file(project_id, relative)
        except (InvalidWorkspacePathError, WorkspaceFileTooLargeError) as exc:
            conflicts.append({"path": relative, "reason": str(exc)})
            continue
        if info["exists"] and not info["is_file"]:
            conflicts.append({"path": relative, "reason": "Project path is no longer a regular file."})
            continue
        current = info["sha256"] if info["is_file"] else None
        if (expected or None) != (current or None):
            conflicts.append(
                {
                    "path": relative,
                    "reason": "Project file changed while the OpenCode session was running.",
                }
            )
    return conflicts


def batch_changes(changes: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """Split changes into batches accepted by the existing proposal limits."""
    batches: list[list[dict[str, str]]] = []
    current: list[dict[str, str]] = []
    current_bytes = 0
    for change in changes:
        size = len(change.get("content", "").encode("utf-8"))
        if size > MAX_PROPOSAL_TOTAL_BYTES:
            continue
        if current and (
            len(current) >= MAX_PROPOSAL_FILES or current_bytes + size > MAX_PROPOSAL_TOTAL_BYTES
        ):
            batches.append(current)
            current = []
            current_bytes = 0
        current.append(change)
        current_bytes += size
    if current:
        batches.append(current)
    return batches
