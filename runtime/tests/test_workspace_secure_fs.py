from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.workspace.secure_fs import (
    FileConflict,
    UnsafeFilesystemPath,
    atomic_write,
    delete_file,
    read_file,
    rename_file,
)


def test_descriptor_operations_read_write_and_conflict(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    created, digest = atomic_write(root, ["src", "main.py"], b"print('one')\n", None, create_parents=True)
    assert created is True
    assert digest == hashlib.sha256(b"print('one')\n").hexdigest()
    assert read_file(root, ["src", "main.py"], 100) == b"print('one')\n"

    with pytest.raises(FileNotFoundError):
        atomic_write(root, ["missing", "file.txt"], b"x", None)

    with pytest.raises(FileConflict):
        atomic_write(root, ["src", "main.py"], b"print('two')\n", "0" * 64)

    created, next_digest = atomic_write(root, ["src", "main.py"], b"print('two')\n", digest)
    assert created is False
    assert next_digest == hashlib.sha256(b"print('two')\n").hexdigest()
    assert read_file(root, ["src", "main.py"], 100) == b"print('two')\n"


def test_descriptor_operations_reject_symlinked_parent_and_file(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        (root / "linked-dir").symlink_to(outside, target_is_directory=True)
        (root / "linked-file.txt").symlink_to(outside / "secret.txt")
    except OSError:
        pytest.skip("Symlinks are not available in this environment.")

    with pytest.raises((UnsafeFilesystemPath, OSError)):
        read_file(root, ["linked-dir", "secret.txt"], 100)
    with pytest.raises((UnsafeFilesystemPath, OSError)):
        read_file(root, ["linked-file.txt"], 100)


def test_delete_is_bounded_and_hash_guarded(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "file.txt").write_bytes(b"current")
    with pytest.raises(FileConflict):
        delete_file(root, ["file.txt"], "0" * 64)
    assert (root / "file.txt").exists()
    digest = delete_file(root, ["file.txt"], hashlib.sha256(b"current").hexdigest())
    assert digest == hashlib.sha256(b"current").hexdigest()
    assert not (root / "file.txt").exists()

    (root / "large.txt").write_bytes(b"x" * (1_048_577))
    with pytest.raises(ValueError, match="file_too_large"):
        delete_file(root, ["large.txt"], "0" * 64)
    assert (root / "large.txt").exists()


def test_rename_never_overwrites_existing_destination(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "source.txt").write_text("source", encoding="utf-8")
    (root / "destination.txt").write_text("destination", encoding="utf-8")
    with pytest.raises(FileConflict):
        rename_file(root, ["source.txt"], ["destination.txt"], hashlib.sha256(b"source").hexdigest())
    assert (root / "source.txt").read_text(encoding="utf-8") == "source"
    assert (root / "destination.txt").read_text(encoding="utf-8") == "destination"


def test_concurrent_writes_with_same_version_allow_only_one_winner(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    root = tmp_path / "workspace"
    root.mkdir()
    initial = b"version zero"
    (root / "shared.txt").write_bytes(initial)
    expected = hashlib.sha256(initial).hexdigest()

    def update(value: bytes):
        try:
            return atomic_write(root, ["shared.txt"], value, expected)
        except FileConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, [b"version one", b"version two"]))

    assert sum(result == "conflict" for result in results) == 1
    assert sum(isinstance(result, tuple) for result in results) == 1
    assert (root / "shared.txt").read_bytes() in {b"version one", b"version two"}


def test_rename_uses_native_linkat_when_os_link_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    if os.name == "nt":
        pytest.skip("POSIX descriptor operations are not used on Windows.")
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "source.txt").write_text("source", encoding="utf-8")
    monkeypatch.delattr(os, "link", raising=False)

    digest = rename_file(root, ["source.txt"], ["renamed.txt"], hashlib.sha256(b"source").hexdigest())

    assert digest == hashlib.sha256(b"source").hexdigest()
    assert not (root / "source.txt").exists()
    assert (root / "renamed.txt").read_text(encoding="utf-8") == "source"


def test_rename_linkat_fallback_still_rejects_existing_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    if os.name == "nt":
        pytest.skip("POSIX descriptor operations are not used on Windows.")
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "source.txt").write_text("source", encoding="utf-8")
    (root / "destination.txt").write_text("keep", encoding="utf-8")
    monkeypatch.delattr(os, "link", raising=False)

    with pytest.raises(FileConflict):
        rename_file(root, ["source.txt"], ["destination.txt"], hashlib.sha256(b"source").hexdigest())

    assert (root / "source.txt").read_text(encoding="utf-8") == "source"
    assert (root / "destination.txt").read_text(encoding="utf-8") == "keep"
