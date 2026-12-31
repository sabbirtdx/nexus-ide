from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.database.connection import get_connection, verify_database_integrity


pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX symlink policy tests run on Linux/macOS.")


def test_database_connection_rejects_database_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = tmp_path / "outside.sqlite3"
    target.write_bytes(b"not a database")
    (data_dir / "nexus.sqlite3").symlink_to(target)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with pytest.raises(RuntimeError, match="must not be a symbolic link"):
        with get_connection():
            pass


def test_database_connection_rejects_sidecar_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "nexus.sqlite3"
    database.touch()
    outside = tmp_path / "outside-wal"
    outside.write_bytes(b"outside")
    Path(str(database) + "-wal").symlink_to(outside)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with pytest.raises(RuntimeError, match="sidecar paths"):
        with get_connection():
            pass


def test_database_connection_rejects_symlinked_data_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_data = tmp_path / "real-data"
    real_data.mkdir()
    redirected_data = tmp_path / "redirected-data"
    redirected_data.symlink_to(real_data, target_is_directory=True)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(redirected_data))

    with pytest.raises(RuntimeError, match="data directory"):
        with get_connection():
            pass


def test_integrity_check_reports_redirected_database_as_not_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    target = tmp_path / "outside.sqlite3"
    target.write_bytes(b"not a database")
    (data_dir / "nexus.sqlite3").symlink_to(target)
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    result = verify_database_integrity()

    assert result["ok"] is False
    assert "symbolic link" in result["detail"]


def test_database_permissions_are_restricted_on_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))

    with get_connection() as connection:
        connection.execute("CREATE TABLE security_probe (id INTEGER PRIMARY KEY)")

    assert data_dir.stat().st_mode & 0o777 == 0o700
    assert (data_dir / "nexus.sqlite3").stat().st_mode & 0o777 == 0o600
