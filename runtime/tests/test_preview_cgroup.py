from __future__ import annotations

from pathlib import Path

import pytest

from app.terminal.preview_cgroup import (
    PreviewCgroupError,
    PreviewLimits,
    attach_process_to_preview_cgroup,
    configure_preview_cgroup,
    remove_empty_preview_cgroup,
)


def delegated_root(tmp_path: Path) -> Path:
    root = tmp_path / "delegated"
    root.mkdir()
    (root / "cgroup.controllers").write_text("cpu memory pids\n", encoding="ascii")
    (root / "cgroup.subtree_control").write_text("cpu memory pids\n", encoding="ascii")
    (root / "cgroup.procs").write_text("", encoding="ascii")
    return root


def test_configures_and_reads_back_all_preview_limits(tmp_path: Path) -> None:
    root = delegated_root(tmp_path)
    limits = PreviewLimits(cpu_quota_us=25_000, cpu_period_us=100_000,
                           memory_max_bytes=128 * 1024 * 1024, pids_max=32)

    child = configure_preview_cgroup(root, "a" * 32, limits)

    assert child.parent == root
    assert (child / "cpu.max").read_text() == "25000 100000"
    assert (child / "memory.max").read_text() == str(128 * 1024 * 1024)
    assert (child / "pids.max").read_text() == "32"
    # This helper configures an empty cgroup only; it never launches/migrates a process.
    assert (child / "cgroup.procs").exists() is False


def test_refuses_missing_or_disabled_controllers(tmp_path: Path) -> None:
    root = delegated_root(tmp_path)
    (root / "cgroup.subtree_control").write_text("cpu memory\n", encoding="ascii")

    with pytest.raises(PreviewCgroupError, match="not enabled"):
        configure_preview_cgroup(root, "b" * 32)

    assert not (root / f"nexus-preview-{'b' * 32}").exists()


def test_refuses_invalid_identifier_and_unbounded_limits(tmp_path: Path) -> None:
    root = delegated_root(tmp_path)

    with pytest.raises(PreviewCgroupError, match="preview_id"):
        configure_preview_cgroup(root, "../escape")

    with pytest.raises(PreviewCgroupError, match="pids_max"):
        configure_preview_cgroup(root, "c" * 32, PreviewLimits(pids_max=0))


def test_refuses_symlinked_delegation_root(tmp_path: Path) -> None:
    root = delegated_root(tmp_path)
    alias = tmp_path / "delegated-link"
    alias.symlink_to(root, target_is_directory=True)

    with pytest.raises(PreviewCgroupError, match="symlink"):
        configure_preview_cgroup(alias, "d" * 32)


def test_cleanup_only_removes_empty_nexus_preview_cgroup(tmp_path: Path) -> None:
    child = tmp_path / "nexus-preview-eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    child.mkdir()

    remove_empty_preview_cgroup(child)
    assert not child.exists()


def test_cleanup_refuses_nonempty_cgroup(tmp_path: Path) -> None:
    child = tmp_path / "nexus-preview-ffffffffffffffffffffffffffffffff"
    child.mkdir()
    (child / "cgroup.procs").write_text("123\n", encoding="ascii")

    with pytest.raises(PreviewCgroupError, match="not empty"):
        remove_empty_preview_cgroup(child)


def test_attach_requires_configured_preview_cgroup(tmp_path: Path) -> None:
    child = tmp_path / ("nexus-preview-" + "1" * 32)
    child.mkdir()
    for name, value in (("cpu.max", "50000 100000"), ("memory.max", "536870912"),
                        ("pids.max", "64"), ("cgroup.procs", "")):
        (child / name).write_text(value, encoding="ascii")

    attach_process_to_preview_cgroup(child, 4242)

    assert (child / "cgroup.procs").read_text(encoding="ascii") == "4242"


@pytest.mark.parametrize("pid", [0, 1, -1, True, "123"])
def test_attach_rejects_invalid_process_id(tmp_path: Path, pid: object) -> None:
    child = tmp_path / ("nexus-preview-" + "2" * 32)
    child.mkdir()
    for name in ("cpu.max", "memory.max", "pids.max", "cgroup.procs"):
        (child / name).write_text("", encoding="ascii")

    with pytest.raises(PreviewCgroupError, match="process ID"):
        attach_process_to_preview_cgroup(child, pid)  # type: ignore[arg-type]
