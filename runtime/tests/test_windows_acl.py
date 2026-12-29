from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.database.connection import get_connection, get_database_path

from app.core.windows_acl import (
    WindowsACLUnavailable,
    is_reparse_point,
    secure_directory,
    secure_file,
)


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DACL tests run on Windows CI.")


def test_vault_directory_and_key_file_receive_verified_protected_dacls(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "nexus-vault"
    data_dir.mkdir()
    secure_directory(data_dir)

    key_path = data_dir / "vault.key"
    key_path.write_bytes(os.urandom(32))
    secure_file(key_path)

    # Re-applying the policy must be safe and idempotent.
    secure_directory(data_dir)
    secure_file(key_path)


def test_windows_vault_rejects_reparse_point_directory(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "junction-link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a Windows directory symlink requires additional privileges.")

    assert is_reparse_point(link)
    with pytest.raises(WindowsACLUnavailable, match="reparse point"):
        secure_directory(link)


def test_windows_vault_rejects_reparse_point_key_file(tmp_path: Path) -> None:
    target = tmp_path / "real-key"
    target.write_bytes(os.urandom(32))
    link = tmp_path / "vault.key"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating a Windows file symlink requires additional privileges.")

    assert is_reparse_point(link)
    with pytest.raises(WindowsACLUnavailable, match="reparse point"):
        secure_file(link)



def test_windows_sqlite_database_receives_verified_protected_dacl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "nexus-data"))
    with get_connection() as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS acl_probe (id INTEGER PRIMARY KEY)")
    database_path = get_database_path()
    assert database_path.is_file()
    # Existing databases are secured before opening and verified after connect.
    with get_connection() as connection:
        connection.execute("SELECT COUNT(*) FROM acl_probe").fetchone()
    secure_file(database_path)



def test_windows_workspace_directory_and_file_acl_are_enforced_on_reads_and_writes(tmp_path: Path) -> None:
    from app.workspace.secure_fs import atomic_write, read_file

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    secure_directory(workspace)

    created, digest = atomic_write(workspace, ["src", "main.py"], b"print('secure')\\n", None, create_parents=True)
    assert created is True
    target = workspace / "src" / "main.py"
    assert target.is_file()
    # Reads re-apply and verify the ACL on each existing path component/file.
    assert read_file(workspace, ["src", "main.py"], 100) == b"print('secure')\\n"
    # Rewriting the file keeps the verified protected ACL.
    _, next_digest = atomic_write(workspace, ["src", "main.py"], b"print('updated')\\n", digest)
    assert next_digest
    secure_file(target)


def test_windows_workspace_rejects_reparse_point_in_nested_directory(tmp_path: Path) -> None:
    from app.workspace.secure_fs import read_file

    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    link = workspace / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating a Windows directory symlink requires additional privileges.")

    with pytest.raises((WindowsACLUnavailable, OSError)):
        read_file(workspace, ["linked", "secret.txt"], 100)



def test_windows_backup_directory_and_archive_receive_protected_dacls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.backups.service import _backup_path, _backups_dir

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "nexus-data"))
    backups_dir = _backups_dir()
    archive = backups_dir / "test-backup.zip"
    archive.write_bytes(b"test archive")
    resolved = _backup_path(archive.name)
    assert resolved == archive
    secure_file(resolved)
    secure_directory(backups_dir)


def test_windows_backup_path_rejects_reparse_point(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.backups.service import BackupError, _backup_path, _backups_dir

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "nexus-data"))
    backups_dir = _backups_dir()
    target = tmp_path / "real-backup.zip"
    target.write_bytes(b"backup")
    link = backups_dir / "linked-backup.zip"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating a Windows file symlink requires additional privileges.")
    with pytest.raises(BackupError, match="reparse points"):
        _backup_path(link.name)



def test_windows_sqlite_existing_journal_and_wal_sidecars_are_secured(tmp_path: Path) -> None:
    from app.database.connection import _secure_windows_database_files

    data_dir = tmp_path / "nexus-data"
    data_dir.mkdir()
    database_path = data_dir / "nexus.sqlite3"
    database_path.write_bytes(b"sqlite placeholder")
    sidecars = [
        Path(str(database_path) + "-wal"),
        Path(str(database_path) + "-shm"),
        Path(str(database_path) + "-journal"),
    ]
    for sidecar in sidecars:
        sidecar.write_bytes(b"sidecar placeholder")

    _secure_windows_database_files(data_dir, database_path)
    for path in [database_path, *sidecars]:
        secure_file(path)



def test_windows_backup_create_and_verify_keep_archive_and_temp_databases_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.backups.service import _backup_path, create_backup, verify_backup
    from app.database.connection import initialize_database

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "nexus-data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    initialize_database()

    backup = create_backup(trigger="manual")
    archive_path = _backup_path(backup["filename"])
    assert archive_path.is_file()
    secure_file(archive_path)

    verification = verify_backup(backup["id"])
    assert verification["ok"] is True
