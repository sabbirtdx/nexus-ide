"""Strict helpers for a future preview cgroup-v2 launcher.

This module never discovers or changes the host cgroup root automatically.
Callers must supply an explicitly delegated directory. Process launch and
migration are intentionally not implemented here.
"""
from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path


class PreviewCgroupError(RuntimeError):
    """Raised when a delegated cgroup cannot be safely configured."""


@dataclass(frozen=True, slots=True)
class PreviewLimits:
    cpu_quota_us: int = 50_000
    cpu_period_us: int = 100_000
    memory_max_bytes: int = 512 * 1024 * 1024
    pids_max: int = 64

    def validate(self) -> None:
        if not (1_000 <= self.cpu_quota_us <= 10_000_000):
            raise PreviewCgroupError("cpu_quota_us is outside the permitted range.")
        if not (1_000 <= self.cpu_period_us <= 1_000_000):
            raise PreviewCgroupError("cpu_period_us is outside the permitted range.")
        if not (16 * 1024 * 1024 <= self.memory_max_bytes <= 8 * 1024**3):
            raise PreviewCgroupError("memory_max_bytes is outside the permitted range.")
        if not (1 <= self.pids_max <= 4096):
            raise PreviewCgroupError("pids_max is outside the permitted range.")


def configure_preview_cgroup(
    delegated_root: str | os.PathLike[str],
    preview_id: str,
    limits: PreviewLimits | None = None,
) -> Path:
    """Create and configure one child cgroup under an explicitly delegated root.

    This function does not attach or launch a process. The delegated root must
    already have cpu, memory and pids enabled for child cgroups. On any setup
    failure, the partially-created empty child is removed where possible.
    """
    if not re.fullmatch(r"[a-f0-9]{32}", preview_id):
        raise PreviewCgroupError("preview_id must be a 32-character lowercase hex identifier.")

    raw_root = Path(delegated_root)
    try:
        root_stat = raw_root.lstat()
    except OSError as exc:
        raise PreviewCgroupError("Delegated cgroup directory is unavailable.") from exc
    if stat.S_ISLNK(root_stat.st_mode) or not stat.S_ISDIR(root_stat.st_mode):
        raise PreviewCgroupError("Delegated cgroup root must be a real directory, not a symlink.")

    root = raw_root.resolve(strict=True)
    if root == Path("/") or root == Path("/sys/fs/cgroup"):
        raise PreviewCgroupError("The host cgroup root cannot be used as a delegated directory.")

    def read_words(name: str) -> set[str]:
        try:
            return set((root / name).read_text(encoding="ascii").split())
        except OSError as exc:
            raise PreviewCgroupError(f"Cannot read delegated {name}.") from exc

    required = {"cpu", "memory", "pids"}
    if not required.issubset(read_words("cgroup.controllers")):
        raise PreviewCgroupError("Delegated cgroup is missing required controllers.")
    if not required.issubset(read_words("cgroup.subtree_control")):
        raise PreviewCgroupError("Required controllers are not enabled for child cgroups.")
    if not (root / "cgroup.procs").exists():
        raise PreviewCgroupError("Delegated cgroup is missing cgroup.procs.")

    selected = limits or PreviewLimits()
    selected.validate()
    child = root / f"nexus-preview-{preview_id}"
    try:
        child.mkdir(mode=0o700)
    except OSError as exc:
        raise PreviewCgroupError("Could not create preview cgroup in delegated directory.") from exc

    try:
        (child / "cpu.max").write_text(
            f"{selected.cpu_quota_us} {selected.cpu_period_us}", encoding="ascii"
        )
        (child / "memory.max").write_text(str(selected.memory_max_bytes), encoding="ascii")
        (child / "pids.max").write_text(str(selected.pids_max), encoding="ascii")
        # Read back every limit. A successful write alone is not sufficient.
        expected = {
            "cpu.max": f"{selected.cpu_quota_us} {selected.cpu_period_us}",
            "memory.max": str(selected.memory_max_bytes),
            "pids.max": str(selected.pids_max),
        }
        for filename, value in expected.items():
            if (child / filename).read_text(encoding="ascii").strip() != value:
                raise PreviewCgroupError(f"Kernel did not retain the requested {filename} limit.")
    except Exception as exc:
        # Real cgroupfs control files cannot be unlinked; rmdir succeeds only
        # after the kernel has removed the empty cgroup's virtual files.
        try:
            child.rmdir()
        except OSError:
            pass
        if isinstance(exc, PreviewCgroupError):
            raise
        raise PreviewCgroupError("Failed to configure preview resource limits.") from exc

    return child



def attach_process_to_preview_cgroup(
    cgroup_path: str | os.PathLike[str],
    pid: int,
) -> None:
    """Move one already-started process into a verified NEXUS preview cgroup.

    The caller must start the process in a stopped state (or use an equivalent
    exec gate) and call this before allowing untrusted project code to run.
    This helper never signals, starts, or kills the process.
    """
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 1:
        raise PreviewCgroupError("A valid non-init process ID is required.")
    path = Path(cgroup_path)
    try:
        info = path.lstat()
    except OSError as exc:
        raise PreviewCgroupError("Preview cgroup does not exist.") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise PreviewCgroupError("Preview cgroup path must be a real directory.")
    if not re.fullmatch(r"nexus-preview-[a-f0-9]{32}", path.name):
        raise PreviewCgroupError("Refusing to attach a process to an unknown cgroup.")
    if not (path / "cpu.max").is_file() or not (path / "memory.max").is_file() or not (path / "pids.max").is_file():
        raise PreviewCgroupError("Preview resource limits are not configured.")
    try:
        (path / "cgroup.procs").write_text(str(pid), encoding="ascii")
        members = (path / "cgroup.procs").read_text(encoding="ascii").split()
    except OSError as exc:
        raise PreviewCgroupError("Could not attach process to preview cgroup.") from exc
    if str(pid) not in members:
        raise PreviewCgroupError("Kernel did not confirm process membership.")

def remove_empty_preview_cgroup(cgroup_path: str | os.PathLike[str]) -> None:
    """Remove an empty preview cgroup; never kills or migrates processes."""
    path = Path(cgroup_path)
    try:
        info = path.lstat()
    except OSError as exc:
        raise PreviewCgroupError("Preview cgroup does not exist.") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise PreviewCgroupError("Preview cgroup path must be a real directory.")
    if not path.name.startswith("nexus-preview-"):
        raise PreviewCgroupError("Refusing to remove a cgroup not created for NEXUS preview.")
    try:
        path.rmdir()
    except OSError as exc:
        raise PreviewCgroupError("Preview cgroup is not empty or cannot be removed.") from exc
