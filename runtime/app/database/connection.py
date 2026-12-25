"""SQLite connection and path helpers."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def get_data_dir() -> Path:
    configured = os.getenv("NEXUS_DATA_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".nexus-ide"


def get_database_path() -> Path:
    return get_data_dir() / "nexus.sqlite3"


def get_workspace_root() -> Path:
    configured = os.getenv("NEXUS_WORKSPACE_ROOT")
    return Path(configured).expanduser() if configured else get_data_dir() / "workspaces"


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    database_path = get_database_path()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    """Apply ordered SQL migrations exactly once."""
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
        applied = {
            row["version"]
            for row in connection.execute("SELECT version FROM schema_migrations")
        }

        for migration_file in sorted(migrations_dir.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(migration_file.name.split("_", maxsplit=1)[0])
            if version in applied:
                continue

            sql = migration_file.read_text(encoding="utf-8")
            timestamp = datetime.now(timezone.utc).isoformat()
            script = (
                "BEGIN IMMEDIATE;\n"
                + sql
                + "\nINSERT INTO schema_migrations(version, applied_at) VALUES ("
                + str(version)
                + ", '"
                + timestamp
                + "');\nCOMMIT;"
            )
            try:
                connection.executescript(script)
            except Exception:
                connection.rollback()
                raise
