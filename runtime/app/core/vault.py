"""Encrypted local credential vault backed by AES-GCM."""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.utils import mask_secret, new_id, utc_now
from app.core.windows_acl import (
    WindowsACLUnavailable,
    is_reparse_point,
    secure_directory,
    secure_file,
)\nfrom app.core.windows_acl import (\n    WindowsACLUnavailable, is_reparse_point, secure_directory, secure_file,\n)
from app.database.connection import get_connection, get_data_dir


class VaultError(Exception):
    """Raised when the credential vault cannot encrypt or decrypt a value."""


def _master_key_path() -> Path:
    return get_data_dir() / "vault.key"


def _read_master_key(path: Path) -> bytes | None:
    """Read a key without following symlinks and reject non-regular files."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if is_reparse_point(path):
        raise VaultError("The local vault key must not be a symbolic link or reparse point.")
    if os.name == "nt" and path.exists():
        try:
            secure_file(path)
        except WindowsACLUnavailable as exc:
            raise VaultError("The Windows vault key ACL could not be secured.") from exc
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise VaultError("The local vault key could not be opened safely.") from exc
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise VaultError("The local vault key must be a regular file.")
        if os.name != "nt":
            # Tighten permissions on pre-existing keys as well as newly-created
            # ones. The data directory is also restricted to its owner.
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            key = handle.read(33)
    except OSError as exc:
        raise VaultError("The local vault key could not be read safely.") from exc
    finally:
        os.close(descriptor)
    if len(key) != 32:
        raise VaultError("The local vault key is corrupted.")
    return key


def _load_master_key(*, create: bool = True) -> bytes | None:
    path = _master_key_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(path.parent, 0o700)
        else:
            secure_directory(path.parent)
    except (OSError, WindowsACLUnavailable) as exc:
        raise VaultError("The local vault directory could not be secured.") from exc

    existing_key = _read_master_key(path)
    if existing_key is not None:
        return existing_key
    if not create:
        return None

    key = os.urandom(32)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        # Another process created the key after our initial read.
        existing_key = _read_master_key(path)
        if existing_key is None:
            raise VaultError("The local vault key disappeared during creation.")
        return existing_key
    except OSError as exc:
        raise VaultError("The local vault key could not be created safely.") from exc

    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=False) as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        raise VaultError("The local vault key could not be written safely.") from exc
    finally:
        os.close(descriptor)
    if os.name == "nt":
        try:
            secure_file(path)
        except WindowsACLUnavailable as exc:
            raise VaultError("The Windows vault key ACL could not be secured.") from exc
    return key


def _aad(kind: str, name: str) -> bytes:
    return f"{kind}:{name}".encode("utf-8")


def vault_available() -> bool:
    """The vault is available when a key exists or the data directory is writable."""
    try:
        _load_master_key(create=False)
        return True
    except VaultError:
        return False


def store_credential(name: str, kind: str, secret: str) -> dict[str, Any]:
    name = name.strip()
    kind = kind.strip()
    if not name or not kind:
        raise VaultError("Credential name and kind are required.")
    if not secret:
        raise VaultError("Credential value cannot be empty.")
    key = _load_master_key()
    assert key is not None
    nonce = os.urandom(12)
    ciphertext = nonce + AESGCM(key).encrypt(nonce, secret.encode("utf-8"), _aad(kind, name))
    now = utc_now()
    encoded = base64.b64encode(ciphertext)
    with get_connection() as connection:
        existing = connection.execute(
            "SELECT id FROM credentials WHERE kind = ? AND name = ?", (kind, name)
        ).fetchone()
        if existing is None:
            credential_id = new_id()
            connection.execute(
                """
                INSERT INTO credentials (id, name, kind, ciphertext, key_hint, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (credential_id, name, kind, encoded, mask_secret(secret), now, now),
            )
        else:
            credential_id = existing["id"]
            connection.execute(
                """
                UPDATE credentials
                SET ciphertext = ?, key_hint = ?, updated_at = ?
                WHERE id = ?
                """,
                (encoded, mask_secret(secret), now, credential_id),
            )
    return {"name": name, "kind": kind, "key_hint": mask_secret(secret), "updated_at": now}


def get_credential(name: str, kind: str) -> str | None:
    key = _load_master_key(create=False)
    if key is None:
        return None
    with get_connection() as connection:
        row = connection.execute(
            "SELECT ciphertext FROM credentials WHERE kind = ? AND name = ?", (kind, name)
        ).fetchone()
    if row is None:
        return None
    try:
        raw = base64.b64decode(row["ciphertext"])
        plaintext = AESGCM(key).decrypt(raw[:12], raw[12:], _aad(kind, name))
    except (InvalidTag, ValueError) as exc:
        raise VaultError("The stored credential could not be decrypted.") from exc
    return plaintext.decode("utf-8")


def has_credential(name: str, kind: str) -> bool:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT 1 FROM credentials WHERE kind = ? AND name = ?", (kind, name)
        ).fetchone()
    return row is not None


def delete_credential(name: str, kind: str) -> bool:
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM credentials WHERE kind = ? AND name = ?", (kind, name)
        )
        return cursor.rowcount > 0


def list_credentials() -> list[dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT name, kind, key_hint, created_at, updated_at
            FROM credentials ORDER BY kind, name
            """
        ).fetchall()
    return [dict(row) for row in rows]


def known_secret_values() -> list[str]:
    """Decrypt all stored secrets for redaction in logs. Never expose these."""
    values: list[str] = []
    key = _load_master_key(create=False)
    if key is None:
        return values
    with get_connection() as connection:
        rows = connection.execute("SELECT name, kind, ciphertext FROM credentials").fetchall()
    for row in rows:
        try:
            raw = base64.b64decode(row["ciphertext"])
            plaintext = AESGCM(key).decrypt(raw[:12], raw[12:], _aad(row["kind"], row["name"]))
            values.append(plaintext.decode("utf-8"))
        except (InvalidTag, ValueError):
            continue
    return values
