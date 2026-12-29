"""User accounts, sessions, and authentication service."""

from __future__ import annotations

import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.auth.principal import ROLES
from app.auth.security import (
    burn_password_check,
    hash_password,
    hash_session_token,
    new_session_token,
    verify_password,
)
from app.core.audit import record_audit
from app.database.connection import get_connection

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,32}$")
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256
DEFAULT_SESSION_TTL_HOURS = 12
MAX_SESSION_TTL_HOURS = 168


class AuthError(Exception):
    """Base account/session error carrying the HTTP status to return."""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def session_ttl_hours() -> int:
    raw = os.getenv("NEXUS_SESSION_TTL_HOURS", "").strip()
    if not raw:
        return DEFAULT_SESSION_TTL_HOURS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SESSION_TTL_HOURS
    return min(MAX_SESSION_TTL_HOURS, max(1, value))


def _user_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "disabled": bool(row["disabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validate_username(username: str) -> str:
    normalized = username.strip().lower()
    if not USERNAME_RE.match(normalized):
        raise AuthError(
            "Username must be 3-33 characters: lowercase letters, digits, '.', '_' or '-', "
            "starting with a letter or digit."
        )
    return normalized


def _validate_password(password: str) -> str:
    if not isinstance(password, str) or not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise AuthError(f"Password must be {MIN_PASSWORD_LENGTH}-{MAX_PASSWORD_LENGTH} characters.")
    return password


def _validate_role(role: str) -> str:
    if role not in ROLES:
        raise AuthError(f"Role must be one of: {', '.join(ROLES)}.")
    return role


def count_users() -> int:
    with get_connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS total FROM users").fetchone()
        return int(row["total"]) if row else 0


def accounts_enabled() -> bool:
    """Accounts are active once the first user exists."""
    return count_users() > 0


def _enabled_admin_count(connection: sqlite3.Connection, *, exclude_user_id: str | None = None) -> int:
    if exclude_user_id:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role = 'admin' AND disabled = 0 AND id != ?",
            (exclude_user_id,),
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role = 'admin' AND disabled = 0"
        ).fetchone()
    return int(row["total"]) if row else 0


def list_users() -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute("SELECT * FROM users ORDER BY created_at, username").fetchall()
        return [_user_from_row(row) for row in rows]


def get_user(user_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("User not found.", status_code=404)
        return _user_from_row(row)


def create_user(
    username: str,
    password: str,
    role: str = "editor",
    display_name: str = "",
    *,
    actor: str = "local-user",
) -> dict[str, Any]:
    normalized = _validate_username(username)
    _validate_password(password)
    _validate_role(role)
    display = display_name.strip()[:80]
    now = _iso(_utc_now())
    user_id = str(uuid.uuid4())
    password_hash = hash_password(password)
    try:
        with get_connection() as connection:
            connection.execute(
                """
                INSERT INTO users (id, username, display_name, password_hash, role, disabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (user_id, normalized, display, password_hash, role, now, now),
            )
            record_audit(connection, "auth.user_create", user_id, f"username={normalized} role={role}", actor=actor)
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise RuntimeError("Created user could not be read back.")
            return _user_from_row(row)
    except sqlite3.IntegrityError as exc:
        raise AuthError("Username already exists.", status_code=409) from exc


def update_user(
    user_id: str,
    *,
    display_name: str | None = None,
    role: str | None = None,
    password: str | None = None,
    disabled: bool | None = None,
    actor: str = "local-user",
) -> dict[str, Any]:
    changes: list[str] = []
    params: list[Any] = []
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("User not found.", status_code=404)
        current_role = row["role"]
        current_disabled = bool(row["disabled"])

        if display_name is not None:
            changes.append("display_name = ?")
            params.append(display_name.strip()[:80])
        if role is not None:
            _validate_role(role)
            changes.append("role = ?")
            params.append(role)
        if password is not None:
            _validate_password(password)
            changes.append("password_hash = ?")
            params.append(hash_password(password))
        if disabled is not None:
            changes.append("disabled = ?")
            params.append(1 if disabled else 0)

        loses_admin = current_role == "admin" and not current_disabled and (
            (role is not None and role != "admin") or (disabled is True)
        )
        if loses_admin and _enabled_admin_count(connection, exclude_user_id=user_id) == 0:
            raise AuthError("At least one enabled admin account is required.", status_code=409)

        if changes:
            changes.append("updated_at = ?")
            params.append(_iso(_utc_now()))
            params.append(user_id)
            connection.execute(f"UPDATE users SET {', '.join(changes)} WHERE id = ?", params)
            record_audit(
                connection,
                "auth.user_update",
                user_id,
                ", ".join(sorted(changes)),
                actor=actor,
            )
            if password is not None or disabled is True:
                connection.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (_iso(_utc_now()), user_id),
                )
        updated = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        assert updated is not None
        return _user_from_row(updated)


def delete_user(user_id: str, *, actor_user_id: str | None = None, actor: str = "local-user") -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("User not found.", status_code=404)
        if actor_user_id is not None and actor_user_id == user_id:
            raise AuthError("You cannot delete the account you are signed in with.", status_code=409)
        if row["role"] == "admin" and not bool(row["disabled"]):
            if _enabled_admin_count(connection, exclude_user_id=user_id) == 0:
                raise AuthError("At least one enabled admin account is required.", status_code=409)
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        record_audit(connection, "auth.user_delete", user_id, f"username={row['username']}", actor=actor)
        return {"deleted": True, "id": user_id}


def revoke_user_sessions(user_id: str, *, actor: str = "local-user") -> int:
    with get_connection() as connection:
        row = connection.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise AuthError("User not found.", status_code=404)
        now = _iso(_utc_now())
        cursor = connection.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now, user_id),
        )
        record_audit(connection, "auth.sessions_revoked", user_id, f"count={cursor.rowcount}", actor=actor)
        return cursor.rowcount


def create_session(user_id: str) -> dict[str, Any]:
    token = new_session_token()
    now = _utc_now()
    expires = now + timedelta(hours=session_ttl_hours())
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None or bool(row["disabled"]):
            raise AuthError("User is not available.", status_code=401)
        # Opportunistic cleanup of long-expired/revoked rows.
        connection.execute(
            "DELETE FROM user_sessions WHERE expires_at < ? OR revoked_at IS NOT NULL",
            (_iso(now - timedelta(days=1)),),
        )
        connection.execute(
            """
            INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at, last_seen_at, revoked_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (hash_session_token(token), user_id, _iso(now), _iso(expires), _iso(now)),
        )
        return {
            "token": token,
            "token_type": "bearer",
            "expires_at": _iso(expires),
            "user": _user_from_row(row),
        }


def authenticate(username: str, password: str, *, actor: str | None = None) -> dict[str, Any]:
    normalized = username.strip().lower()
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM users WHERE username = ?", (normalized,)).fetchone()
    if row is None:
        burn_password_check(password)
        with get_connection() as connection:
            record_audit(connection, "auth.login_failed", normalized[:64] or "unknown", "unknown username", actor=normalized[:64] or "anonymous")
        raise AuthError("Invalid username or password.", status_code=401)
    if not verify_password(password, row["password_hash"]) or bool(row["disabled"]):
        with get_connection() as connection:
            record_audit(connection, "auth.login_failed", normalized, "invalid credentials", actor=normalized)
        raise AuthError("Invalid username or password.", status_code=401)
    session = create_session(row["id"])
    with get_connection() as connection:
        record_audit(connection, "auth.login", row["id"], f"username={normalized} role={row['role']}", actor=actor or normalized)
    return session


def resolve_session(token: str) -> dict[str, Any] | None:
    """Return the active, enabled user for a session token, else None."""
    if not token or len(token) > 200:
        return None
    token_hash = hash_session_token(token)
    now = _utc_now()
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT s.token_hash, s.expires_at, s.revoked_at, s.last_seen_at, u.*
            FROM user_sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or row["revoked_at"] is not None or bool(row["disabled"]):
            return None
        try:
            expires = datetime.fromisoformat(row["expires_at"])
        except ValueError:
            return None
        if expires <= now:
            return None
        try:
            last_seen = datetime.fromisoformat(row["last_seen_at"]) if row["last_seen_at"] else None
        except ValueError:
            last_seen = None
        # Session activity is informational. Avoid turning every authenticated
        # API request into a SQLite write; refresh it at most once per minute.
        if last_seen is None or now - last_seen >= timedelta(seconds=60):
            connection.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE token_hash = ?",
                (_iso(now), token_hash),
            )
        return _user_from_row(row)


def revoke_session(token: str) -> bool:
    if not token:
        return False
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (_iso(_utc_now()), hash_session_token(token)),
        )
        return cursor.rowcount > 0
