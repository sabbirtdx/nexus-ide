from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from app.database.connection import (
    get_connection,
    local_data_permissions_status,
)


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink and mode semantics")
def test_connection_rejects_symlinked_data_directory(monkeypatch, tmp_path: Path) -> None:
    real_dir = tmp_path / "real-data"
    real_dir.mkdir()
    linked_dir = tmp_path / "linked-data"
    linked_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(linked_dir))

    with pytest.raises(PermissionError, match="unsafe NEXUS data directory"):
        with get_connection():
            pass

    assert not (real_dir / "nexus.sqlite3").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink and mode semantics")
def test_connection_rejects_symlinked_database_without_touching_target(
    monkeypatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = tmp_path / "outside.sqlite3"
    target.write_bytes(b"do not modify")
    (data_dir / "nexus.sqlite3").symlink_to(target)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with pytest.raises(PermissionError, match="symlinked NEXUS database"):
        with get_connection():
            pass

    assert target.read_bytes() == b"do not modify"


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink and mode semantics")
def test_connection_rejects_symlinked_sqlite_sidecar(monkeypatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = tmp_path / "outside-wal"
    target.write_bytes(b"")
    (data_dir / "nexus.sqlite3-wal").symlink_to(target)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with pytest.raises(PermissionError, match="symlinked NEXUS database"):
        with get_connection():
            pass


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_connection_enforces_private_directory_and_database_modes(
    monkeypatch, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o777)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with get_connection():
        pass

    database = data_dir / "nexus.sqlite3"
    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_permissions_diagnostic_checks_existing_sqlite_sidecars(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    database = data_dir / "nexus.sqlite3"
    database.touch(mode=0o600)
    sidecar = data_dir / "nexus.sqlite3-wal"
    sidecar.touch(mode=0o600)
    sidecar.chmod(0o644)

    ok, detail = local_data_permissions_status(data_dir, database)

    assert ok is False
    assert "nexus.sqlite3-wal mode is 0644" in detail


def test_windows_permissions_diagnostic_fails_closed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "nexus.sqlite3"
    database.touch()

    ok, detail = local_data_permissions_status(
        data_dir,
        database,
        platform_name="nt",
    )

    assert ok is False
    assert "ACL permissions are not independently verified" in detail
