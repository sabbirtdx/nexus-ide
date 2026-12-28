"""SQLite connection and path helpers."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def get_data_dir() -> Path:
    configured = os.getenv("NEXUS_DATA_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".nexus-ide"


def get_database_path() -> Path:
    return get_data_dir() / "nexus.sqlite3"


def get_workspace_root() -> Path:
    configured = os.getenv("NEXUS_WORKSPACE_ROOT")
    return Path(configured).expanduser() if configured else get_data_dir() / "workspaces"


def _lstat_if_present(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _validate_local_data_paths(*, create_data_dir: bool) -> tuple[Path, Path]:
    """Reject symlinked or non-regular local database paths before SQLite opens them."""
    data_dir = get_data_dir()
    if create_data_dir:
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    directory_info = _lstat_if_present(data_dir)
    if directory_info is None:
        raise FileNotFoundError(f"NEXUS data directory does not exist: {data_dir}")
    if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode):
        raise PermissionError(f"Refusing unsafe NEXUS data directory path: {data_dir}")

    database_path = data_dir / "nexus.sqlite3"
    for path in (
        database_path,
        data_dir / "nexus.sqlite3-journal",
        data_dir / "nexus.sqlite3-wal",
        data_dir / "nexus.sqlite3-shm",
    ):
        info = _lstat_if_present(path)
        if info is None:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise PermissionError(f"Refusing symlinked NEXUS database file: {path}")
        if not stat.S_ISREG(info.st_mode):
            raise PermissionError(f"Refusing non-regular NEXUS database file: {path}")

    return data_dir, database_path


def local_data_permissions_status(
    data_dir: Path | None = None,
    database_path: Path | None = None,
    *,
    platform_name: str | None = None,
) -> tuple[bool, str]:
    """Return a fail-closed permission diagnostic for the database and SQLite sidecars."""
    data_dir = data_dir or get_data_dir()
    database_path = database_path or get_database_path()
    platform_name = platform_name or os.name

    if platform_name == "nt":
        return (
            False,
            "Windows ACL permissions are not independently verified by this runtime. "
            "Review the data directory and database ACLs with Windows security tools; "
            "this check will not report PASS based only on the current profile location.",
        )

    try:
        directory_info = data_dir.lstat()
        if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode):
            return False, "Data directory is a symlink or is not a directory."
        directory_mode = stat.S_IMODE(directory_info.st_mode)
        if directory_mode & 0o077:
            return False, f"Data directory mode is {directory_mode:04o}; expected owner-only 0700."

        checked = [database_path]
        checked.extend(
            data_dir / f"nexus.sqlite3{suffix}"
            for suffix in ("-journal", "-wal", "-shm")
        )
        file_modes: list[str] = []
        for path in checked:
            info = _lstat_if_present(path)
            if info is None:
                if path == database_path:
                    return False, "Database file does not exist; private permissions cannot be verified."
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                return False, f"Database or SQLite sidecar is not a regular, non-symlink file: {path.name}."
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o077:
                return False, f"{path.name} mode is {mode:04o}; expected owner-only 0600."
            file_modes.append(f"{path.name}={mode:04o}")

        return True, f"Data directory mode {directory_mode:04o}; " + ", ".join(file_modes) + "; owner-only permissions verified."
    except OSError as exc:
        return False, f"Could not verify private data permissions: {type(exc).__name__}: {exc}"


def _prepare_local_data_paths() -> tuple[Path, Path]:
    data_dir, database_path = _validate_local_data_paths(create_data_dir=True)
    if os.name != "nt":
        os.chmod(data_dir, 0o700)
        for path in (
            database_path,
            data_dir / "nexus.sqlite3-journal",
            data_dir / "nexus.sqlite3-wal",
            data_dir / "nexus.sqlite3-shm",
        ):
            info = _lstat_if_present(path)
            if info is not None:
                # The validation above rejects links and special files before chmod.
                os.chmod(path, 0o600)
    return data_dir, database_path


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    # The local database contains account/session metadata, project state, chat
    # history, and encrypted credentials. Keep it private on POSIX hosts.
    data_dir, database_path = _prepare_local_data_paths()
    connection = sqlite3.connect(database_path, timeout=10)
    try:
        if os.name != "nt":
            os.chmod(database_path, 0o600)
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = data_dir / f"nexus.sqlite3{suffix}"
                if _lstat_if_present(sidecar) is not None:
                    os.chmod(sidecar, 0o600)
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
    try:
        data_dir, database_path = _validate_local_data_paths(create_data_dir=False)
        if _lstat_if_present(database_path) is None:
            return {"ok": False, "detail": "Database file does not exist.", "schema_version": 0}
    except (OSError, PermissionError) as exc:
        return {"ok": False, "detail": f"Unsafe database path: {type(exc).__name__}: {exc}", "schema_version": 0}

    connection: sqlite3.Connection | None = None
    try:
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
    except sqlite3.Error as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}", "schema_version": 0}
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
