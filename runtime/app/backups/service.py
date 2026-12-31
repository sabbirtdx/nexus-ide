"""Local backups: creation, verification, encryption, retention, and guarded restore."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.approvals.service import ApprovalError, consume_approval
from app.core.audit import record_audit
from app.core.config import settings
from app.core.settings import get_setting, set_setting
from app.core.utils import json_dumps, json_loads, new_id, redact_text, truncate, utc_now
from app.core.windows_acl import is_reparse_point, secure_directory, secure_file, WindowsACLUnavailable
from app.database.connection import (
    get_connection,
    get_data_dir,
    get_database_path,
    get_workspace_root,
)
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import IGNORED_NAMES

logger = logging.getLogger(__name__)

BACKUP_FORMAT = "nexus-backup-v1"
SETTINGS_KEY = "backups.settings"
DEFAULT_SETTINGS = {"auto_enabled": True, "interval_hours": 24, "retention_count": 5}
ENCRYPTION_MAGIC = b"NEXUSBK1"
PBKDF2_ITERATIONS = 390_000
MAX_SOURCE_BYTES = 200 * 1024 * 1024
MAX_SINGLE_FILE_BYTES = 100 * 1024 * 1024
MAX_FILES = 20_000
MIN_FREE_BYTES = 50 * 1024 * 1024
RESTORE_APPROVAL_KIND = "backup_restore"
DELETE_APPROVAL_KIND = "backup_delete"
DB_ENTRY = "database/nexus.sqlite3"
MANIFEST_ENTRY = "manifest.json"
VAULT_KEY_ENTRY = "vault.key"


class BackupError(Exception):
    """Raised when a backup operation cannot be completed."""


class BackupNotFoundError(BackupError):
    """Raised when a backup record does not exist."""


class BackupVerificationError(BackupError):
    """Raised when a backup fails verification."""


def _backups_dir() -> Path:
    path = get_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(path, 0o700)
    else:
        try:
            secure_directory(path.parent)
            secure_directory(path)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows backup directory ACL could not be secured.") from exc
    return path


def _backup_path(filename: str) -> Path:
    backups_dir = _backups_dir().resolve()
    lexical_candidate = backups_dir / Path(filename).name
    if lexical_candidate.parent != backups_dir:
        raise BackupError("Invalid backup filename.")
    # Check the directory entry before resolve(); resolving first would follow a
    # symlink/junction and hide the fact that the backup path itself is unsafe.
    if is_reparse_point(lexical_candidate):
        raise BackupError("Backup files cannot be symbolic links or reparse points.")
    candidate = lexical_candidate.resolve()
    if candidate.parent != backups_dir:
        raise BackupError("Invalid backup filename.")
    if os.name == "nt" and candidate.exists():
        try:
            secure_file(candidate)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows backup file ACL could not be secured.") from exc
    return candidate


def _row_to_backup(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "filename": row["filename"],
        "size_bytes": row["size_bytes"],
        "sha256": row["sha256"],
        "status": row["status"],
        "encrypted": bool(row["encrypted"]),
        "includes_secrets": bool(row["includes_secrets"]),
        "trigger": row["trigger"],
        "manifest": json_loads(row["manifest_json"], {}),
        "error": row["error"],
        "created_at": row["created_at"],
        "file_exists": _backup_path(row["filename"]).exists(),
    }


def get_backup_settings() -> dict[str, Any]:
    stored = get_setting(SETTINGS_KEY, {}) or {}
    merged = {**DEFAULT_SETTINGS, **{k: stored[k] for k in DEFAULT_SETTINGS if k in stored}}
    merged["auto_enabled"] = bool(merged["auto_enabled"])
    merged["interval_hours"] = int(merged["interval_hours"])
    merged["retention_count"] = int(merged["retention_count"])
    return merged


def update_backup_settings(
    *,
    auto_enabled: bool | None = None,
    interval_hours: int | None = None,
    retention_count: int | None = None,
) -> dict[str, Any]:
    current = get_backup_settings()
    if auto_enabled is not None:
        current["auto_enabled"] = bool(auto_enabled)
    if interval_hours is not None:
        if not 1 <= int(interval_hours) <= 168:
            raise BackupError("interval_hours must be between 1 and 168.")
        current["interval_hours"] = int(interval_hours)
    if retention_count is not None:
        if not 1 <= int(retention_count) <= 50:
            raise BackupError("retention_count must be between 1 and 50.")
        current["retention_count"] = int(retention_count)
    set_setting(SETTINGS_KEY, current)
    with get_connection() as connection:
        record_audit(
            connection,
            "backup.settings",
            "backups",
            f"auto={current['auto_enabled']} interval_hours={current['interval_hours']} retention={current['retention_count']}",
        )
    return current


def list_backups(limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 200))
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT * FROM backups ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_backup(row) for row in rows]


def get_backup(backup_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM backups WHERE id = ?", (backup_id,)).fetchone()
    if row is None:
        raise BackupNotFoundError("Backup not found.")
    return _row_to_backup(row)


def backup_status() -> dict[str, Any]:
    settings_payload = get_backup_settings()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT trigger, status, size_bytes, created_at, filename FROM backups ORDER BY created_at DESC"
        ).fetchall()
    total_bytes = sum(int(row["size_bytes"] or 0) for row in rows)
    ready = [row for row in rows if row["status"] == "ready"]
    last_backup_at = ready[0]["created_at"] if ready else None
    auto_rows = [row for row in ready if row["trigger"] == "auto"]
    last_auto_at = auto_rows[0]["created_at"] if auto_rows else None
    next_auto_at = None
    if settings_payload["auto_enabled"]:
        base = datetime.fromisoformat(last_auto_at) if last_auto_at else datetime.now(timezone.utc)
        next_auto_at = (base + timedelta(hours=settings_payload["interval_hours"])).isoformat()
    disk = shutil.disk_usage(str(get_data_dir()))
    with get_connection() as connection:
        last_error_row = connection.execute(
            "SELECT error, created_at FROM backups WHERE status = 'failed' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return {
        "settings": settings_payload,
        "backup_count": len(rows),
        "ready_count": len(ready),
        "total_bytes": total_bytes,
        "last_backup_at": last_backup_at,
        "last_auto_backup_at": last_auto_at,
        "next_auto_backup_at": next_auto_at,
        "last_failed": {"error": last_error_row["error"], "created_at": last_error_row["created_at"]} if last_error_row else None,
        "disk": {"free_bytes": disk.free, "total_bytes": disk.total},
        "limits": {
            "max_source_bytes": MAX_SOURCE_BYTES,
            "max_single_file_bytes": MAX_SINGLE_FILE_BYTES,
            "max_files": MAX_FILES,
            "min_free_bytes": MIN_FREE_BYTES,
        },
        "restore_requires_approval": True,
        "secrets_policy": "API keys and the vault key are excluded unless include_secrets=true, which requires an encrypted backup passphrase.",
        "blocked_on_device": False,
    }


def _skip_name(name: str, include_secrets: bool) -> bool:
    lowered = name.casefold()
    if lowered in IGNORED_NAMES or lowered.startswith(".nexus-write-"):
        return True
    if not include_secrets and lowered.startswith(".env"):
        return True
    return False


def _collect_workspace_files(include_secrets: bool) -> tuple[list[tuple[Path, str]], int, int]:
    workspace_root = get_workspace_root()
    files: list[tuple[Path, str]] = []
    total_bytes = 0
    if not workspace_root.exists():
        return files, 0, 0
    if is_reparse_point(workspace_root):
        raise BackupError("Workspace root cannot be a symbolic link or reparse point.")
    if os.name == "nt":
        try:
            secure_directory(workspace_root)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows workspace root ACL could not be secured for backup.") from exc
    for project_dir in sorted(workspace_root.iterdir()):
        if not project_dir.is_dir() or is_reparse_point(project_dir):
            continue
        if os.name == "nt":
            try:
                secure_directory(project_dir)
            except WindowsACLUnavailable as exc:
                raise BackupError("A Windows project workspace ACL could not be secured for backup.") from exc
        for current, directory_names, file_names in os.walk(project_dir, followlinks=False):
            current_path = Path(current)
            kept: list[str] = []
            for name in sorted(directory_names):
                child = current_path / name
                if _skip_name(name, include_secrets) or is_reparse_point(child):
                    continue
                if os.name == "nt":
                    try:
                        secure_directory(child)
                    except WindowsACLUnavailable as exc:
                        raise BackupError("A Windows workspace directory ACL could not be secured for backup.") from exc
                kept.append(name)
            directory_names[:] = kept
            for name in sorted(file_names):
                if _skip_name(name, include_secrets):
                    continue
                path = current_path / name
                if is_reparse_point(path) or not path.is_file():
                    continue
                if os.name == "nt":
                    try:
                        secure_file(path)
                    except WindowsACLUnavailable as exc:
                        raise BackupError("A Windows workspace file ACL could not be secured for backup.") from exc
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size > MAX_SINGLE_FILE_BYTES:
                    raise BackupError(
                        f"File '{path.name}' is {size} bytes, above the {MAX_SINGLE_FILE_BYTES}-byte single-file backup limit."
                    )
                if len(files) >= MAX_FILES:
                    raise BackupError(f"The workspace has more than {MAX_FILES} files; backup was aborted.")
                total_bytes += size
                if total_bytes > MAX_SOURCE_BYTES:
                    raise BackupError(
                        f"Workspace backup source exceeds the {MAX_SOURCE_BYTES // (1024 * 1024)} MB limit. "
                        "Reduce workspace contents or wait for a phase with streaming encrypted backups."
                    )
                relative = path.relative_to(workspace_root).as_posix()
                files.append((path, f"workspaces/{relative}"))
    return files, total_bytes, 0


def _snapshot_database(include_secrets: bool) -> bytes:
    source_path = get_database_path()
    with tempfile.NamedTemporaryFile(prefix="nexus-db-snapshot-", suffix=".sqlite3", delete=False) as handle:
        temp_path = Path(handle.name)
    if os.name == "nt":
        try:
            secure_file(temp_path)
        except WindowsACLUnavailable as exc:
            temp_path.unlink(missing_ok=True)
            raise BackupError("The Windows database snapshot ACL could not be secured.") from exc
    else:
        os.chmod(temp_path, 0o600)
    try:
        source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
        destination = sqlite3.connect(str(temp_path))
        try:
            source.backup(destination)
            if not include_secrets:
                destination.execute("DELETE FROM credentials")
            destination.commit()
            check = destination.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise BackupError("The database snapshot failed its integrity check.")
        finally:
            destination.close()
            source.close()
        return temp_path.read_bytes()
    finally:
        try:
            temp_path.unlink()
        except OSError:
            pass


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS)
    return kdf.derive(passphrase.encode("utf-8"))


def _encrypt_payload(payload: bytes, passphrase: str) -> bytes:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, payload, ENCRYPTION_MAGIC)
    return ENCRYPTION_MAGIC + salt + nonce + ciphertext


def _decrypt_payload(payload: bytes, passphrase: str) -> bytes:
    if not payload.startswith(ENCRYPTION_MAGIC):
        raise BackupError("This file is not a NEXUS encrypted backup.")
    header = len(ENCRYPTION_MAGIC)
    if len(payload) < header + 16 + 12 + 16:
        raise BackupError("The encrypted backup is truncated or corrupted.")
    salt = payload[header : header + 16]
    nonce = payload[header + 16 : header + 28]
    ciphertext = payload[header + 28 :]
    key = _derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, ENCRYPTION_MAGIC)
    except InvalidTag as exc:
        raise BackupError("Unable to decrypt the backup. The passphrase may be wrong or the file may be corrupted.") from exc


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": manifest.get("format"),
        "app_version": manifest.get("app_version"),
        "created_at": manifest.get("created_at"),
        "encrypted": manifest.get("encrypted"),
        "includes_secrets": manifest.get("includes_secrets"),
        "vault_key_included": manifest.get("vault_key_included", False),
        "projects": manifest.get("projects", []),
        "workspace_file_count": len(manifest.get("workspace_files", [])),
        "workspace_bytes": sum(int(item.get("size", 0)) for item in manifest.get("workspace_files", [])),
        "database_bytes": int(manifest.get("database", {}).get("size", 0)),
    }


def create_backup(
    *,
    trigger: str = "manual",
    include_secrets: bool = False,
    passphrase: str | None = None,
) -> dict[str, Any]:
    if trigger not in {"manual", "auto", "pre_restore"}:
        raise BackupError("Unsupported backup trigger.")
    if include_secrets and (not passphrase or len(passphrase) < 10):
        raise BackupError(
            "Backups containing secrets must be encrypted. Provide a passphrase of at least 10 characters."
        )
    if passphrase is not None and len(passphrase) < 10:
        raise BackupError("The backup passphrase must be at least 10 characters.")
    if trigger == "auto":
        include_secrets = False
        passphrase = None
    backups_dir = _backups_dir()
    free = shutil.disk_usage(str(backups_dir)).free
    if free < MIN_FREE_BYTES:
        raise BackupError("Not enough free storage to create a local backup (minimum 50 MB required).")

    backup_id = new_id()
    created_at = utc_now()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    extension = ".zip.enc" if passphrase else ".zip"
    filename = f"nexus-backup-{stamp}-{backup_id[:8]}{extension}"
    target = backups_dir / filename
    tmp_target = backups_dir / f".{filename}.tmp"
    encrypted = bool(passphrase)

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO backups (id, filename, size_bytes, sha256, status, encrypted, includes_secrets, trigger, manifest_json, error, created_at)
            VALUES (?, ?, 0, '', 'creating', ?, ?, ?, '{}', '', ?)
            """,
            (backup_id, filename, 1 if encrypted else 0, 1 if include_secrets else 0, trigger, created_at),
        )

    try:
        workspace_files, workspace_bytes, _ = _collect_workspace_files(include_secrets)
        db_bytes = _snapshot_database(include_secrets)
        with get_connection() as connection:
            project_rows = connection.execute("SELECT id, name FROM projects ORDER BY created_at").fetchall()
        projects = [{"id": row["id"], "name": row["name"]} for row in project_rows]
        manifest: dict[str, Any] = {
            "format": BACKUP_FORMAT,
            "backup_id": backup_id,
            "created_at": created_at,
            "app_version": settings.version,
            "encrypted": encrypted,
            "includes_secrets": include_secrets,
            "vault_key_included": False,
            "projects": projects,
            "database": {"entry": DB_ENTRY, "size": len(db_bytes), "sha256": _sha256_hex(db_bytes)},
            "workspace_files": [],
        }

        # Keep the temporary plaintext ZIP inside the already-protected backup
        # directory. SpooledTemporaryFile may spill into a shared OS temp folder.
        with tempfile.NamedTemporaryFile(
            prefix=".nexus-archive-", suffix=".tmp", dir=backups_dir, delete=False
        ) as temp_archive:
            archive_temp_path = Path(temp_archive.name)
        if os.name == "nt":
            try:
                secure_file(archive_temp_path)
            except WindowsACLUnavailable as exc:
                archive_temp_path.unlink(missing_ok=True)
                raise BackupError("The Windows temporary backup archive ACL could not be secured.") from exc
        else:
            os.chmod(archive_temp_path, 0o600)
        try:
            with archive_temp_path.open("w+b") as archive_buffer:
                with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                    archive.writestr(DB_ENTRY, db_bytes)
                    for path, arcname in workspace_files:
                        try:
                            raw = path.read_bytes()
                        except OSError as exc:
                            raise BackupError(f"Could not read workspace file during backup: {exc}") from exc
                        archive.writestr(arcname, raw)
                        manifest["workspace_files"].append(
                            {"path": arcname, "size": len(raw), "sha256": _sha256_hex(raw)}
                        )
                    if include_secrets:
                        vault_key_path = get_data_dir() / "vault.key"
                        if is_reparse_point(vault_key_path):
                            raise BackupError("The vault key cannot be a symbolic link or reparse point.")
                        if vault_key_path.exists():
                            if os.name == "nt":
                                try:
                                    secure_file(vault_key_path)
                                except WindowsACLUnavailable as exc:
                                    raise BackupError("The Windows vault key ACL could not be secured for backup.") from exc
                            archive.writestr(VAULT_KEY_ENTRY, vault_key_path.read_bytes())
                            manifest["vault_key_included"] = True
                    archive.writestr(MANIFEST_ENTRY, json_dumps(manifest))
                archive_buffer.flush()
                os.fsync(archive_buffer.fileno())
                archive_buffer.seek(0)
                archive_bytes = archive_buffer.read()
        finally:
            archive_temp_path.unlink(missing_ok=True)

        final_bytes = _encrypt_payload(archive_bytes, passphrase) if passphrase else archive_bytes
        digest = _sha256_hex(final_bytes)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(tmp_target, flags, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(final_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_target, target)
        if os.name == "nt":
            secure_file(target)
        summary = _manifest_summary(manifest)
        with get_connection() as connection:
            connection.execute(
                """
                UPDATE backups SET size_bytes = ?, sha256 = ?, status = 'ready', manifest_json = ?, error = ''
                WHERE id = ?
                """,
                (len(final_bytes), digest, json_dumps(summary), backup_id),
            )
            record_audit(
                connection,
                "backup.create",
                backup_id,
                f"trigger={trigger} encrypted={encrypted} includes_secrets={include_secrets} files={len(workspace_files)} bytes={len(final_bytes)}",
            )
        if trigger == "auto":
            prune_auto_backups()
        return get_backup(backup_id)
    except Exception as exc:
        try:
            tmp_target.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        message = redact_text(str(exc) or type(exc).__name__)[:800]
        with get_connection() as connection:
            connection.execute(
                "UPDATE backups SET status = 'failed', error = ? WHERE id = ?", (message, backup_id)
            )
            record_audit(connection, "backup.create.failed", backup_id, f"trigger={trigger} error={message}")
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Backup creation failed: {message}") from exc


def prune_auto_backups() -> list[str]:
    settings_payload = get_backup_settings()
    keep = settings_payload["retention_count"]
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, filename FROM backups WHERE trigger = 'auto' AND status = 'ready' ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
    removed: list[str] = []
    for row in rows[keep:]:
        try:
            _backup_path(row["filename"]).unlink(missing_ok=True)
        except (OSError, BackupError):
            continue
        with get_connection() as connection:
            connection.execute("DELETE FROM backups WHERE id = ?", (row["id"],))
            record_audit(connection, "backup.prune", row["id"], "Removed by automatic backup retention policy.")
        removed.append(row["id"])
    return removed


def _verify_protected_file(backup_id: str, passphrase: str | None) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    record = get_backup(backup_id)
    checks: list[dict[str, Any]] = []
    errors: list[str] = []

    def add(name: str, ok: bool, detail: str = "") -> bool:
        checks.append({"name": name, "ok": ok, "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}" if detail else name)
        return ok

    path = _backup_path(record["filename"])
    file_ok = add("archive_exists", path.exists(), str(path.name))
    if not file_ok:
        return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record
    raw = path.read_bytes()
    digest = _sha256_hex(raw)
    checksum_ok = add("sha256", digest == record["sha256"], "Archive checksum matches record." if digest == record["sha256"] else "Archive checksum does not match the stored record; the file may be corrupted or modified.")
    if not checksum_ok:
        return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record

    archive_bytes = raw
    if record["encrypted"]:
        if not passphrase:
            add("decrypt", False, "A passphrase is required to verify this encrypted backup.")
            return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record
        try:
            archive_bytes = _decrypt_payload(raw, passphrase)
            add("decrypt", True, "Archive decrypted with the provided passphrase.")
        except BackupError as exc:
            add("decrypt", False, str(exc))
            return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record

    manifest: dict[str, Any] | None = None
    try:
        import io

        with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            names = set(archive.namelist())
            if not add("zip_structure", MANIFEST_ENTRY in names and DB_ENTRY in names, "Archive opened and required entries exist."):
                return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record
            try:
                manifest = json.loads(archive.read(MANIFEST_ENTRY).decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                add("manifest", False, f"Manifest is not valid JSON: {exc}")
                return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record
            manifest_ok = (
                isinstance(manifest, dict)
                and manifest.get("format") == BACKUP_FORMAT
                and manifest.get("backup_id") == backup_id
                and isinstance(manifest.get("workspace_files"), list)
                and isinstance(manifest.get("database"), dict)
            )
            if not add("manifest", manifest_ok, "Manifest format, backup id, and required keys are valid." if manifest_ok else "Manifest is missing required fields or does not match this backup record."):
                return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record

            db_info = manifest["database"]
            db_raw = archive.read(DB_ENTRY)
            add("database_checksum", len(db_raw) == int(db_info.get("size", -1)) and _sha256_hex(db_raw) == db_info.get("sha256"), "Database snapshot matches the manifest checksum.")

            missing_files = 0
            bad_files = 0
            for item in manifest["workspace_files"]:
                entry = item.get("path", "")
                entry_parts = entry.split("/") if isinstance(entry, str) else []
                if (
                    not isinstance(entry, str)
                    or not entry.startswith("workspaces/")
                    or entry.startswith("/")
                    or "\\" in entry
                    or "\x00" in entry
                    or PureWindowsPath(entry).drive
                    or any(part in {"", ".", ".."} for part in entry_parts)
                ):
                    bad_files += 1
                    continue
                if entry not in names:
                    missing_files += 1
                    continue
                data = archive.read(entry)
                if len(data) != int(item.get("size", -1)) or _sha256_hex(data) != item.get("sha256"):
                    bad_files += 1
            add(
                "workspace_files",
                missing_files == 0 and bad_files == 0,
                f"Verified {len(manifest['workspace_files'])} workspace file(s)." if missing_files == 0 and bad_files == 0 else f"{missing_files} missing and {bad_files} mismatched workspace file(s).",
            )
            if manifest.get("vault_key_included"):
                add("vault_key", VAULT_KEY_ENTRY in names, "Vault key entry is present.")

            with tempfile.NamedTemporaryFile(prefix="nexus-verify-", suffix=".sqlite3", delete=False) as handle:
                verify_db_path = Path(handle.name)
            if os.name == "nt":
                try:
                    secure_file(verify_db_path)
                except WindowsACLUnavailable as exc:
                    verify_db_path.unlink(missing_ok=True)
                    raise BackupError("The Windows backup verification database ACL could not be secured.") from exc
            else:
                os.chmod(verify_db_path, 0o600)
            with verify_db_path.open("wb") as handle:
                handle.write(db_raw)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                conn = sqlite3.connect(str(verify_db_path))
                try:
                    result = conn.execute("PRAGMA integrity_check").fetchone()
                    integrity_ok = bool(result and str(result[0]).lower() == "ok")
                    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                    required = {"projects", "provider_configs", "task_runs", "approvals", "backups", "schema_migrations"}
                    schema_ok = required.issubset(tables)
                finally:
                    conn.close()
                add("database_integrity", integrity_ok, "SQLite integrity_check passed." if integrity_ok else "SQLite integrity_check failed.")
                add("database_schema", schema_ok, "Required NEXUS tables are present." if schema_ok else "Backup database is missing required NEXUS tables.")
            finally:
                verify_db_path.unlink(missing_ok=True)
    except zipfile.BadZipFile as exc:
        add("zip_structure", False, f"Archive is not a valid zip file: {exc}")
        return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record
    except KeyError as exc:
        add("archive_entries", False, f"Archive entry is missing: {exc}")
        return {"backup_id": backup_id, "ok": False, "checks": checks, "errors": errors, "manifest": None}, b"", record

    ok = not errors
    return (
        {
            "backup_id": backup_id,
            "ok": ok,
            "checked_at": utc_now(),
            "checks": checks,
            "errors": errors,
            "manifest": manifest,
        },
        archive_bytes if ok else b"",
        record,
    )


def verify_backup(backup_id: str, passphrase: str | None = None) -> dict[str, Any]:
    result, _, _ = _verify_protected_file(backup_id, passphrase)
    if result.get("manifest") is not None:
        result["manifest"] = _manifest_summary(result["manifest"])
    return result


def _approval_payload(
    backup_id: str, scope: str, project_id: str | None, sha256: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {"backup_id": backup_id, "sha256": sha256, "scope": scope}
    if scope == "project":
        payload["project_id"] = project_id
    return payload


def restore_preview(backup_id: str, passphrase: str | None = None) -> dict[str, Any]:
    verification, _, record = _verify_protected_file(backup_id, passphrase)
    if not verification["ok"]:
        raise BackupVerificationError("Backup failed verification: " + "; ".join(verification["errors"]))
    full_manifest = verification["manifest"] or {}
    manifest = _manifest_summary(full_manifest)
    with get_connection() as connection:
        projects = connection.execute("SELECT COUNT(*) AS count FROM projects").fetchone()["count"]
        memory_entries = connection.execute("SELECT COUNT(*) AS count FROM memory_entries").fetchone()["count"]
        chat_messages = connection.execute("SELECT COUNT(*) AS count FROM chat_messages").fetchone()["count"]
    warnings = [
        "Restoring scope 'all' replaces the entire local database and all workspace folders. A safety backup is created first.",
        "Restoring scope 'project' only replaces that project's workspace files; non-ignored files not present in the backup are removed.",
        "Restore requires a fresh approval with kind 'backup_restore'. Approval payloads never contain the backup passphrase.",
    ]
    if manifest.get("includes_secrets"):
        warnings.append("This backup includes secret material and the vault key. Restoring it replaces API keys and credentials.")
    if not manifest.get("vault_key_included") and record["includes_secrets"]:
        warnings.append("Secrets were flagged as included, but no vault key entry is present in the archive.")
    return {
        "backup": {"id": record["id"], "filename": record["filename"], "created_at": record["created_at"], "encrypted": record["encrypted"], "includes_secrets": record["includes_secrets"]},
        "manifest": manifest,
        "current": {"projects": projects, "memory_entries": memory_entries, "chat_messages": chat_messages},
        "warnings": warnings,
        "requires_approval": True,
        "approval": {
            "kind": RESTORE_APPROVAL_KIND,
            "subject_id": backup_id,
            "payload": _approval_payload(backup_id, "all", None, record["sha256"]),
        },
        "scopes": ["all", "project"],
    }


def _extract_workspace_entries(archive_bytes: bytes, manifest: dict[str, Any]) -> list[tuple[str, bytes]]:
    import io

    allowed = {item["path"] for item in manifest.get("workspace_files", []) if isinstance(item, dict)}
    entries: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
        for name in archive.namelist():
            if name in allowed:
                entries.append((name, archive.read(name)))
    return entries


def _safe_project_destination(project_root: Path, relative_parts: list[str]) -> Path:
    if any(
        part in {"", ".", ".."}
        or part.startswith("/")
        or "\\" in part
        or "\x00" in part
        or ":" in part
        or PureWindowsPath(part).drive
        for part in relative_parts
    ):
        raise BackupError("Backup contains an unsafe workspace path.")
    cursor = project_root
    for part in relative_parts[:-1]:
        cursor = cursor / part
        if is_reparse_point(cursor):
            raise BackupError("Backup restore path contains a symbolic link or reparse point.")
    destination = project_root.joinpath(*relative_parts)
    if is_reparse_point(destination):
        raise BackupError("Backup restore destination cannot be a symbolic link or reparse point.")
    resolved_parent = destination.parent.resolve()
    root_resolved = project_root.resolve()
    if resolved_parent != root_resolved and root_resolved not in resolved_parent.parents:
        raise BackupError("Backup contains a path that escapes the project workspace.")
    return destination


def _secure_workspace_directory_chain(root: Path, target: Path) -> None:
    """Create and protect each directory in a restore path on every platform."""
    relative = target.relative_to(root)
    current = root
    if os.name == "nt":
        try:
            secure_directory(root)
            for part in relative.parts:
                current = current / part
                if is_reparse_point(current):
                    raise BackupError("Restore path contains a Windows reparse point.")
                current.mkdir(exist_ok=True)
                secure_directory(current)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows workspace restore directory ACL could not be secured.") from exc
        return
    for part in relative.parts:
        current = current / part
        if is_reparse_point(current):
            raise BackupError("Restore path contains a symbolic link.")
        current.mkdir(exist_ok=True, mode=0o700)
        os.chmod(current, 0o700)


def _restore_workspaces(entries: list[tuple[str, bytes]], scope: str, project_id: str | None) -> dict[str, Any]:
    workspace_root = get_workspace_root()
    if is_reparse_point(workspace_root):
        raise BackupError("Workspace root cannot be a symbolic link or reparse point.")
    workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(workspace_root, 0o700)
    if os.name == "nt":
        try:
            secure_directory(workspace_root)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows workspace root ACL could not be secured.") from exc
    written = 0
    removed = 0
    if scope == "project":
        assert project_id is not None
        raw_project_root = workspace_root / project_id
        if is_reparse_point(raw_project_root):
            raise BackupError("Project workspace cannot be a symbolic link or reparse point.")
        project_root = raw_project_root.resolve()
        if project_root.parent != workspace_root.resolve():
            raise BackupError("Invalid project workspace path.")
        project_root.mkdir(parents=True, exist_ok=True)
        _secure_workspace_directory_chain(workspace_root, project_root)
        restored_paths: set[str] = set()
        for arcname, data in entries:
            suffix = arcname[len("workspaces/") :]
            parts = suffix.split("/")
            if parts[0] != project_id or len(parts) < 2:
                continue
            relative_parts = parts[1:]
            destination = _safe_project_destination(project_root, relative_parts)
            _secure_workspace_directory_chain(project_root, destination.parent)
            if is_reparse_point(destination):
                raise BackupError("Restore destination cannot be a reparse point.")
            temp_file = destination.parent / f".{destination.name}.nexus-restore-{new_id()[:8]}"
            temp_file.write_bytes(data)
            if os.name != "nt":
                os.chmod(temp_file, 0o600)
            if os.name == "nt":
                try:
                    secure_file(temp_file)
                except WindowsACLUnavailable as exc:
                    raise BackupError("The Windows restored workspace file ACL could not be secured.") from exc
            os.replace(temp_file, destination)
            if os.name == "nt":
                try:
                    secure_file(destination)
                except WindowsACLUnavailable as exc:
                    raise BackupError("The Windows restored workspace file ACL could not be verified.") from exc
            restored_paths.add(destination.relative_to(project_root).as_posix())
            written += 1
        for current, directory_names, file_names in os.walk(project_root, followlinks=False):
            current_path = Path(current)
            directory_names[:] = [
                name for name in directory_names
                if not _skip_name(name, True)
                and not is_reparse_point(current_path / name)
            ]
            for name in file_names:
                if _skip_name(name, True):
                    continue
                path = current_path / name
                if is_reparse_point(path):
                    continue
                relative = path.relative_to(project_root).as_posix()
                if relative not in restored_paths:
                    if os.name == "nt":
                        try:
                            secure_file(path)
                        except WindowsACLUnavailable as exc:
                            raise BackupError("The Windows workspace file ACL could not be secured before cleanup.") from exc
                    path.unlink()
                    removed += 1
        return {"files_written": written, "files_removed": removed, "projects_restored": 1}

    staging = workspace_root.parent / f".{workspace_root.name}-restore-{new_id()[:8]}"
    backup_old = workspace_root.parent / f".{workspace_root.name}-pre-restore-{new_id()[:8]}"
    staging.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(staging, 0o700)
    if os.name == "nt":
        try:
            secure_directory(staging)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows restore staging directory ACL could not be secured.") from exc
    try:
        for arcname, data in entries:
            suffix = arcname[len("workspaces/") :]
            parts = suffix.split("/")
            if len(parts) < 2:
                continue
            destination = _safe_project_destination(staging, parts)
            _secure_workspace_directory_chain(staging, destination.parent)
            if is_reparse_point(destination):
                raise BackupError("Restore destination cannot be a reparse point.")
            destination.write_bytes(data)
            if os.name != "nt":
                os.chmod(destination, 0o600)
            if os.name == "nt":
                try:
                    secure_file(destination)
                except WindowsACLUnavailable as exc:
                    raise BackupError("The Windows restored workspace file ACL could not be verified.") from exc
            written += 1
        old_moved = False
        if workspace_root.exists():
            os.replace(workspace_root, backup_old)
            old_moved = True
        try:
            os.replace(staging, workspace_root)
            if os.name == "nt":
                secure_directory(workspace_root)
        except Exception:
            # If the new tree was already moved into place but its ACL check
            # failed, remove it and put the original workspace back.
            if workspace_root.exists():
                shutil.rmtree(workspace_root, ignore_errors=True)
            if old_moved and backup_old.exists():
                os.replace(backup_old, workspace_root)
            raise
        if old_moved:
            shutil.rmtree(backup_old, ignore_errors=True)
        projects_restored = len({name.split("/")[1] for name, _ in entries if len(name.split("/")) > 2})
        return {"files_written": written, "files_removed": 0, "projects_restored": projects_restored}
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _restore_database(archive_bytes: bytes) -> None:
    import io

    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
        db_bytes = archive.read(DB_ENTRY)
    with tempfile.NamedTemporaryFile(prefix="nexus-restore-", suffix=".sqlite3", delete=False) as handle:
        staged_path = Path(handle.name)
    if os.name == "nt":
        try:
            secure_file(staged_path)
        except WindowsACLUnavailable as exc:
            staged_path.unlink(missing_ok=True)
            raise BackupError("The Windows staged database ACL could not be secured.") from exc
    else:
        os.chmod(staged_path, 0o600)
    with staged_path.open("wb") as handle:
        handle.write(db_bytes)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        source = sqlite3.connect(str(staged_path))
        try:
            check = source.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise BackupError("Refusing to restore: backup database failed integrity_check.")
            with get_connection() as destination:
                source.backup(destination)
        finally:
            source.close()
    finally:
        staged_path.unlink(missing_ok=True)


def _restore_vault_key(archive_bytes: bytes, manifest: dict[str, Any]) -> bool:
    if not manifest.get("vault_key_included"):
        return False
    import io

    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
        key_bytes = archive.read(VAULT_KEY_ENTRY)
    key_path = get_data_dir() / "vault.key"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            secure_directory(key_path.parent)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows vault directory ACL could not be secured before restore.") from exc
    temp_path = key_path.with_name(f".vault-key-restore-{new_id()[:8]}")
    temp_path.write_bytes(key_bytes)
    if os.name == "nt":
        try:
            secure_file(temp_path)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows restored vault key ACL could not be secured.") from exc
    else:
        os.chmod(temp_path, 0o600)
    os.replace(temp_path, key_path)
    if os.name == "nt":
        try:
            secure_file(key_path)
        except WindowsACLUnavailable as exc:
            raise BackupError("The Windows restored vault key ACL could not be verified.") from exc
    return True


def restore_backup(
    backup_id: str,
    approval_id: str,
    *,
    scope: str = "all",
    project_id: str | None = None,
    passphrase: str | None = None,
) -> dict[str, Any]:
    if scope not in {"all", "project"}:
        raise BackupError("scope must be 'all' or 'project'.")
    if scope == "project":
        if not project_id:
            raise BackupError("project_id is required when scope is 'project'.")
        try:
            get_project(project_id)
        except ProjectNotFoundError as exc:
            raise BackupError(str(exc)) from exc
    elif project_id:
        raise BackupError("project_id must be omitted when scope is 'all'.")
    verification, archive_bytes, record = _verify_protected_file(backup_id, passphrase)
    if not verification["ok"] or not archive_bytes:
        raise BackupVerificationError("Backup failed verification: " + "; ".join(verification["errors"]))
    manifest = verification.get("manifest") or {}
    entries = _extract_workspace_entries(archive_bytes, manifest)
    if scope == "project":
        project_entries = [item for item in entries if item[0].startswith(f"workspaces/{project_id}/")]
        if not project_entries:
            raise BackupError("This backup does not contain workspace files for the requested project.")
    payload = _approval_payload(backup_id, scope, project_id, record["sha256"])
    try:
        consume_approval(approval_id, RESTORE_APPROVAL_KIND, backup_id, payload)
    except ApprovalError as exc:
        raise BackupError(str(exc)) from exc

    safety = create_backup(
        trigger="pre_restore",
        include_secrets=bool(passphrase),
        passphrase=passphrase if passphrase else None,
    )
    database_restored = False
    vault_key_restored = False
    try:
        workspace_result = _restore_workspaces(entries, scope, project_id)
        if scope == "all":
            _restore_database(archive_bytes)
            database_restored = True
            vault_key_restored = _restore_vault_key(archive_bytes, manifest)
    except Exception as exc:
        message = redact_text(str(exc) or type(exc).__name__)
        with get_connection() as connection:
            record_audit(connection, "backup.restore.failed", backup_id, f"scope={scope} error={message}")
        raise BackupError(
            f"Restore failed after creating safety backup {safety['id']}: {message}"
        ) from exc

    now = utc_now()
    with get_connection() as connection:
        if database_restored:
            # The backup's own DB snapshot was taken while its row was still
            # marked "creating". Restore its authoritative metadata from the
            # verified pre-restore record so it remains usable after restore.
            connection.execute(
                """
                INSERT INTO backups (id, filename, size_bytes, sha256, status, encrypted, includes_secrets, trigger, manifest_json, error, created_at)
                VALUES (?, ?, ?, ?, 'ready', ?, ?, ?, ?, '', ?)
                ON CONFLICT(id) DO UPDATE SET filename = excluded.filename, size_bytes = excluded.size_bytes,
                    sha256 = excluded.sha256, status = 'ready', encrypted = excluded.encrypted,
                    includes_secrets = excluded.includes_secrets, trigger = excluded.trigger,
                    manifest_json = excluded.manifest_json, error = '', created_at = excluded.created_at
                """,
                (
                    backup_id, record["filename"], record["size_bytes"], record["sha256"],
                    1 if record["encrypted"] else 0, 1 if record["includes_secrets"] else 0,
                    record["trigger"], json_dumps(record["manifest"]), record["created_at"],
                ),
            )
        connection.execute(
            """
            INSERT INTO backups (id, filename, size_bytes, sha256, status, encrypted, includes_secrets, trigger, manifest_json, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pre_restore', ?, '', ?)
            ON CONFLICT(id) DO UPDATE SET filename = excluded.filename, size_bytes = excluded.size_bytes, sha256 = excluded.sha256,
                status = excluded.status, manifest_json = excluded.manifest_json, created_at = excluded.created_at
            """,
            (
                safety["id"],
                safety["filename"],
                safety["size_bytes"],
                safety["sha256"],
                safety["status"],
                1 if safety["encrypted"] else 0,
                1 if safety["includes_secrets"] else 0,
                json_dumps(safety["manifest"]),
                safety["created_at"],
            ),
        )
        record_audit(
            connection,
            "backup.restore",
            backup_id,
            f"scope={scope} project={project_id or '-'} database_restored={database_restored} vault_key_restored={vault_key_restored} safety_backup={safety['id']}",
        )
    return {
        "restored": True,
        "backup_id": backup_id,
        "scope": scope,
        "project_id": project_id,
        "database_restored": database_restored,
        "vault_key_restored": vault_key_restored,
        "safety_backup_id": safety["id"],
        "files_written": workspace_result["files_written"],
        "files_removed": workspace_result["files_removed"],
        "projects_restored": workspace_result["projects_restored"],
        "restored_at": now,
    }


def delete_backup(backup_id: str, approval_id: str | None = None) -> dict[str, Any]:
    record = get_backup(backup_id)
    path = _backup_path(record["filename"])
    payload = {"backup_id": backup_id, "filename": record["filename"]}
    if not approval_id:
        raise BackupError(
            "Deleting a backup requires explicit approval. Create an approval with kind 'backup_delete', "
            "subject_id set to the backup id, and payload {backup_id, filename}."
        )
    try:
        consume_approval(approval_id, DELETE_APPROVAL_KIND, backup_id, payload)
    except ApprovalError as exc:
        raise BackupError(str(exc)) from exc
    file_removed = False
    if path.exists():
        path.unlink()
        file_removed = True
    with get_connection() as connection:
        connection.execute("DELETE FROM backups WHERE id = ?", (backup_id,))
        record_audit(connection, "backup.delete", backup_id, f"file_removed={file_removed}")
    return {"deleted": True, "backup_id": backup_id, "file_removed": file_removed}



def recover_stale_backups() -> int:
    """Mark interrupted backup jobs failed and remove their incomplete archive files."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, filename FROM backups WHERE status = 'creating'"
        ).fetchall()
    if not rows:
        return 0

    try:
        backups_dir = _backups_dir()
    except OSError:
        backups_dir = None
        logger.exception("Could not open the backups directory during startup recovery.")

    now = utc_now()
    recovered = 0
    for row in rows:
        cleanup_errors: list[str] = []
        filename = Path(str(row["filename"])).name
        if backups_dir is not None and filename not in {"", ".", ".."}:
            for candidate in (
                backups_dir / filename,
                backups_dir / f".{filename}.tmp",
            ):
                try:
                    candidate.unlink(missing_ok=True)
                except OSError as exc:
                    cleanup_errors.append(type(exc).__name__)

        message = "Interrupted by a runtime restart before backup finished."
        if cleanup_errors:
            message += " Partial archive cleanup was incomplete."
        with get_connection() as connection:
            cursor = connection.execute(
                "UPDATE backups SET status = 'failed', error = ? WHERE id = ? AND status = 'creating'",
                (message, row["id"]),
            )
            if cursor.rowcount:
                record_audit(
                    connection,
                    "backup.create.recovered",
                    row["id"],
                    f"error={message} cleanup_errors={','.join(cleanup_errors)}",
                )
                recovered += 1
    if recovered:
        logger.info("Recovered %s interrupted backup job(s) from the previous runtime.", recovered)
    return recovered


def maybe_run_auto_backup() -> dict[str, Any] | None:
    if get_setting("system.global_stop", False):
        return None
    settings_payload = get_backup_settings()
    if not settings_payload["auto_enabled"]:
        return None
    with get_connection() as connection:
        last = connection.execute(
            "SELECT created_at FROM backups WHERE trigger = 'auto' AND status = 'ready' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    now = datetime.now(timezone.utc)
    if last is not None:
        last_at = datetime.fromisoformat(last["created_at"])
        if now - last_at < timedelta(hours=settings_payload["interval_hours"]):
            return None
    return create_backup(trigger="auto", include_secrets=False)


async def backup_scheduler_loop(stop_event: asyncio.Event, initial_delay: float = 60.0, interval: float = 300.0) -> None:
    try:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=initial_delay)
            return
        except asyncio.TimeoutError:
            pass
        while not stop_event.is_set():
            try:
                await asyncio.to_thread(maybe_run_auto_backup)
            except Exception:
                logger.exception("Automatic backup attempt failed")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue
    except asyncio.CancelledError:
        return


def backup_display_path(backup_id: str) -> str:
    """Relative path shown in the UI (never exposes absolute host paths in API responses)."""
    record = get_backup(backup_id)
    return f"backups/{record['filename']}"
