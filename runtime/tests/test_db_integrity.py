from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app.database.connection import (
    get_database_path,
    migration_versions,
    verify_database_integrity,
)


def test_runtime_status_reports_database_integrity(client: TestClient) -> None:
    response = client.get("/api/v1/runtime/status")
    assert response.status_code == 200
    integrity = response.json()["integrity"]
    assert integrity is not None
    assert integrity["ok"] is True, integrity
    assert integrity["schema_version"] == migration_versions()[-1]


def test_diagnostics_include_integrity_and_schema_version(client: TestClient) -> None:
    response = client.get("/api/v1/security/diagnostics")
    assert response.status_code == 200
    checks = {check["name"]: check for check in response.json()["checks"]}
    assert checks["database_integrity"]["ok"] is True, checks["database_integrity"]
    assert checks["schema_version"]["ok"] is True, checks["schema_version"]
    assert f"{migration_versions()[-1]}" in checks["schema_version"]["detail"]


def test_verify_database_integrity_on_live_database(client: TestClient) -> None:
    result = verify_database_integrity(quick=True)
    assert result["ok"] is True, result
    full = verify_database_integrity(quick=False)
    assert full["ok"] is True, full


def test_verify_database_integrity_detects_missing_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "empty"))
    result = verify_database_integrity()
    assert result["ok"] is False
    assert "does not exist" in result["detail"]


def test_verify_database_integrity_detects_corruption(monkeypatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "corrupt"
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / "nexus.sqlite3"
    database.write_bytes(b"this is definitely not a sqlite database file" * 4)

    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))
    result = verify_database_integrity(quick=True)
    assert result["ok"] is False
    assert result["detail"]


def test_verify_database_integrity_detects_missing_schema_rows(monkeypatch, tmp_path: Path) -> None:
    data_dir = tmp_path / "no-schema"
    data_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(data_dir / "nexus.sqlite3"))
    connection.execute("CREATE TABLE placeholder (id INTEGER)")
    connection.commit()
    connection.close()

    monkeypatch.setenv("NEXUS_DATA_DIR", str(data_dir))
    result = verify_database_integrity(quick=True)
    assert result["ok"] is False
    assert "schema version" in result["detail"]


def test_database_path_helper_uses_configured_data_dir(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    assert get_database_path() == tmp_path / "data" / "nexus.sqlite3"


def test_concurrent_database_initialization_applies_migrations_once(
    monkeypatch, tmp_path: Path
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.database.connection import initialize_database, migration_versions

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "concurrent-data"))
    barrier = Barrier(2)

    def initialize() -> None:
        barrier.wait(timeout=10)
        initialize_database()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(initialize) for _ in range(2)]
        for future in futures:
            future.result(timeout=30)

    result = verify_database_integrity(quick=False)
    assert result["ok"] is True, result
    assert result["schema_version"] == migration_versions()[-1]
