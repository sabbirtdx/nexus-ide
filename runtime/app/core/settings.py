"""Persistent local key/value settings stored in app_settings."""

from __future__ import annotations

from typing import Any

from app.core.utils import json_dumps, json_loads, utc_now
from app.database.connection import get_connection


def get_setting(key: str, default: Any = None) -> Any:
    with get_connection() as connection:
        row = connection.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    return json_loads(row["value_json"], default)


def set_setting(key: str, value: Any) -> Any:
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, json_dumps(value), now),
        )
    return value


def delete_setting(key: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute("DELETE FROM app_settings WHERE key = ?", (key,))
    return cursor.rowcount > 0
