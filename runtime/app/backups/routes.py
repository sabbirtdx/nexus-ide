"""Local backup, verification, retention, and restore API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.backups.schemas import (
    BackupCreateRequest,
    BackupPassphraseRequest,
    BackupRestoreRequest,
    BackupSettingsUpdate,
)
from app.backups.service import (
    BackupError,
    BackupNotFoundError,
    BackupVerificationError,
    backup_display_path,
    backup_status,
    create_backup,
    delete_backup,
    get_backup,
    get_backup_settings,
    list_backups,
    restore_backup,
    restore_preview,
    update_backup_settings,
    verify_backup,
)

router = APIRouter(prefix="/api/v1/backups", tags=["backups"])


def _backup_http(exc: Exception) -> HTTPException:
    message = str(exc)
    lowered = message.lower()
    if isinstance(exc, BackupNotFoundError):
        return HTTPException(status_code=404, detail=message)
    if "approval" in lowered:
        return HTTPException(status_code=403, detail=message)
    if isinstance(exc, BackupVerificationError):
        return HTTPException(status_code=409, detail=message)
    if "not found" in lowered:
        return HTTPException(status_code=404, detail=message)
    if isinstance(exc, BackupError):
        return HTTPException(status_code=400, detail=message)
    return HTTPException(status_code=500, detail="Backup operation failed.")


@router.get("/status")
def backups_status() -> dict[str, Any]:
    return backup_status()


@router.get("")
def backups_index(limit: int = Query(default=100, ge=1, le=200)) -> dict[str, Any]:
    return {"backups": list_backups(limit), "settings": get_backup_settings(), "status": backup_status()}


@router.post("", status_code=201)
def backups_create(payload: BackupCreateRequest) -> dict[str, Any]:
    try:
        return create_backup(trigger="manual", include_secrets=payload.include_secrets, passphrase=payload.passphrase)
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.get("/settings")
def backups_get_settings() -> dict[str, Any]:
    return get_backup_settings()


@router.put("/settings")
def backups_update_settings(payload: BackupSettingsUpdate) -> dict[str, Any]:
    try:
        return update_backup_settings(
            auto_enabled=payload.auto_enabled,
            interval_hours=payload.interval_hours,
            retention_count=payload.retention_count,
        )
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.get("/{backup_id}")
def backup_detail(backup_id: str) -> dict[str, Any]:
    try:
        backup = get_backup(backup_id)
        backup["relative_path"] = backup_display_path(backup_id)
        return backup
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.post("/{backup_id}/verify")
def backup_verify(backup_id: str, payload: BackupPassphraseRequest) -> dict[str, Any]:
    try:
        return verify_backup(backup_id, payload.passphrase)
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.post("/{backup_id}/restore/preview")
def backup_restore_preview(backup_id: str, payload: BackupPassphraseRequest) -> dict[str, Any]:
    try:
        return restore_preview(backup_id, payload.passphrase)
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.post("/{backup_id}/restore")
def backup_restore(backup_id: str, payload: BackupRestoreRequest) -> dict[str, Any]:
    try:
        return restore_backup(
            backup_id,
            payload.approval_id,
            scope=payload.scope,
            project_id=payload.project_id,
            passphrase=payload.passphrase,
        )
    except BackupError as exc:
        raise _backup_http(exc) from exc


@router.delete("/{backup_id}")
def backup_delete(
    backup_id: str,
    approval_id: str | None = Query(default=None, max_length=80),
) -> dict[str, Any]:
    try:
        return delete_backup(backup_id, approval_id)
    except BackupError as exc:
        raise _backup_http(exc) from exc
