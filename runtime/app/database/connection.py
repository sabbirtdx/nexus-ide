"""SQLite connection and path helpers."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.core.windows_acl import (
    WindowsACLUnavailable,
    is_reparse_point,
    secure_directory,
    secure_file,
)


def get_data_dir() -> Path:
    configured = os.getenv("NEXUS_DATA_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".nexus-ide"


def get_database_path() -> Path:
    return get_data_dir() / "nexus.sqlite3"


def get_workspace_root() -> Path:
    configured = os.getenv("NEXUS_WORKSPACE_ROOT")
    return Path(configured).expanduser() if configured else get_data_dir() / "workspaces"


def _validate_database_paths(data_dir: Path, database_path: Path) -> None:
    """Reject redirected or non-regular database paths before SQLite opens them."""
    try:
        if data_dir.is_symlink():
            raise RuntimeError("The NEXUS data directory must not be a symbolic link.")
        if database_path.is_symlink():
            raise RuntimeError("The NEXUS SQLite database must not be a symbolic link.")
        for candidate in (
            database_path,
            Path(str(database_path) + "-wal"),
            Path(str(database_path) + "-shm"),
            Path(str(database_path) + "-journal"),
        ):
            if candidate.is_symlink():
                raise RuntimeError("SQLite database and sidecar paths must not be symbolic links.")
            if candidate.exists() and not stat.S_ISREG(candidate.lstat().st_mode):
                raise RuntimeError("SQLite database and sidecar paths must be regular files.")
    except OSError as exc:
        raise RuntimeError("The NEXUS local database path could not be validated safely.") from exc


def _secure_windows_database_files(data_dir: Path, database_path: Path) -> None:
    """Protect the database and any pre-existing SQLite journal/WAL sidecars."""
    if os.name != "nt":
        return
    try:
        secure_directory(data_dir)
        for candidate in (
            database_path,
            Path(str(database_path) + "-wal"),
            Path(str(database_path) + "-shm"),
            Path(str(database_path) + "-journal"),
        ):
            if is_reparse_point(candidate):
                raise WindowsACLUnavailable("SQLite database paths must not be reparse points.")
            if candidate.exists():
                secure_file(candidate)
    except WindowsACLUnavailable as exc:
        raise RuntimeError("The Windows local database directory, file, or sidecar ACL could not be secured.") from exc


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    # The local database contains account/session metadata, project state, chat
    # history, and encrypted credentials. Keep it private on POSIX hosts.
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    database_path = data_dir / "nexus.sqlite3"
    _validate_database_paths(data_dir, database_path)
    if os.name != "nt":
        os.chmod(data_dir, 0o700)
    else:
        # Protect the parent and any pre-existing SQLite sidecars before SQLite
        # can open them; new sidecars inherit the protected directory DACL.
        _secure_windows_database_files(data_dir, database_path)
    connection = sqlite3.connect(database_path, timeout=10)
    try:
        if os.name != "nt":
            os.chmod(database_path, 0o600)
        else:
            try:
                secure_file(database_path)
            except WindowsACLUnavailable as exc:
                connection.close()
                raise RuntimeError("The Windows local database file ACL could not be secured.") from exc
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
    except Exception:
        connection.close()
        raise
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def migration_versions() -> list[int]:
    migrations_dir = Path(__file__).parent / "migrations"
    return sorted(int(path.name.split("_", maxsplit=1)[0]) for path in migrations_dir.glob("[0-9][0-9][0-9]_*.sql"))


def verify_database_integrity(*, quick: bool = True) -> dict[str, Any]:
    """Check SQLite integrity and applied schema version on a read-only connection.

    quick=True runs PRAGMA quick_check (fast, catches most corruption; used at
    startup); quick=False runs the full PRAGMA integrity_check. Never writes.
    """
    database_path = get_database_path()
    if not database_path.exists():
        return {"ok": False, "detail": "Database file does not exist.", "schema_version": 0}
    connection: sqlite3.Connection | None = None
    try:
        _validate_database_paths(database_path.parent, database_path)
        if os.name == "nt":
            _secure_windows_database_files(database_path.parent, database_path)
        else:
            os.chmod(database_path.parent, 0o700)
            os.chmod(database_path, 0o600)
        connection = sqlite3.connect(str(database_path), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        pragma = "quick_check" if quick else "integrity_check"
        row = connection.execute(f"PRAGMA {pragma}").fetchone()
        detail = str(row[0]) if row else "unknown"
        try:
            version_row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
            ).fetchone()
            schema_version = int(version_row["version"]) if version_row else 0
        except sqlite3.Error:
            schema_version = 0
    except (sqlite3.Error, RuntimeError, OSError) as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"[:500], "schema_version": 0}
    finally:
        if connection is not None:
            connection.close()
    versions = migration_versions()
    latest = versions[-1] if versions else 0
    ok = detail.lower() == "ok" and schema_version == latest
    if detail.lower() == "ok" and schema_version != latest:
        detail = f"integrity ok but schema version {schema_version} is behind latest migration {latest}"
    return {"ok": ok, "detail": detail[:500], "schema_version": schema_version}


def _execute_migration_sql(connection: sqlite3.Connection, sql: str) -> None:
    """Execute a SQL script statement-by-statement inside the caller's transaction."""
    statement = ""
    for character in sql:
        statement += character
        if character == ";" and sqlite3.complete_statement(statement):
            if statement.strip():
                connection.execute(statement)
            statement = ""
    if statement.strip():
        raise sqlite3.OperationalError("Migration contains an incomplete SQL statement.")


def initialize_database() -> None:
    """Apply ordered SQL migrations exactly once, serialized across runtime processes."""
    migrations_dir = Path(__file__).parent / "migrations"
    with get_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )
        connection.commit()

        for migration_file in sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(migration_file.name.split("_", maxsplit=1)[0])
            # Acquire the SQLite write reservation before checking the applied
            # set. A second runtime waits here, then sees the first runtime's
            # committed version instead of replaying an ALTER TABLE migration.
            connection.execute("BEGIN IMMEDIATE")
            try:
                applied = connection.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?",
                    (version,),
                ).fetchone()
                if applied is not None:
                    connection.commit()
                    continue

                sql = migration_file.read_text(encoding="utf-8")
                _execute_migration_sql(connection, sql)
                timestamp = datetime.now(timezone.utc).isoformat()
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, timestamp),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
