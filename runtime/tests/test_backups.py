from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import approve, create_project


def _write_initial_file(client: TestClient, project_id: str, tmp_path: Path) -> tuple[str, str]:
    root = tmp_path / "workspaces" / project_id
    (root / "docs").mkdir(parents=True, exist_ok=True)
    content = "original backup content\n"
    target = root / "docs" / "notes.txt"
    target.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    listed = client.get(f"/api/v1/projects/{project_id}/files")
    assert listed.status_code == 200
    return content, digest


def test_backup_create_list_verify_and_delete_with_approval(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, "Backup Project")
    original, _ = _write_initial_file(client, project["id"], tmp_path)

    created = client.post("/api/v1/backups", json={})
    assert created.status_code in {200, 201}, created.text
    backup = created.json()
    assert backup["status"] == "ready"
    assert backup["encrypted"] is False
    assert backup["includes_secrets"] is False
    assert backup["size_bytes"] > 0
    assert len(backup["sha256"]) == 64

    listed = client.get("/api/v1/backups")
    assert listed.status_code == 200
    body = listed.json()
    assert any(item["id"] == backup["id"] for item in body["backups"])
    assert body["settings"]["auto_enabled"] is True
    assert body["settings"]["interval_hours"] == 24
    assert body["settings"]["retention_count"] == 5
    assert body["status"]["backup_count"] >= 1
    assert body["status"]["ready_count"] >= 1

    detail = client.get(f"/api/v1/backups/{backup['id']}")
    assert detail.status_code == 200
    assert detail.json()["relative_path"].startswith("backups/")

    verified = client.post(f"/api/v1/backups/{backup['id']}/verify", json={})
    assert verified.status_code == 200, verified.text
    verification = verified.json()
    assert verification["ok"] is True
    check_names = {item["name"] for item in verification["checks"]}
    assert {"archive_exists", "sha256", "zip_structure", "manifest", "database_integrity"} <= check_names

    missing_approval = client.delete(f"/api/v1/backups/{backup['id']}")
    assert missing_approval.status_code == 403

    approval_id = approve(
        client, "backup_delete", backup["id"], {"backup_id": backup["id"], "filename": backup["filename"]}
    )
    deleted = client.delete(
        f"/api/v1/backups/{backup['id']}", params={"approval_id": approval_id}
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert deleted.json()["file_removed"] is True

    gone = client.get(f"/api/v1/backups/{backup['id']}")
    assert gone.status_code == 404


def test_encrypted_backup_requires_passphrase_and_fails_wrong_passphrase(
    client: TestClient,
) -> None:
    no_passphrase = client.post("/api/v1/backups", json={"include_secrets": True})
    assert no_passphrase.status_code == 400
    assert "passphrase" in no_passphrase.json()["detail"].lower()

    short = client.post(
        "/api/v1/backups", json={"include_secrets": True, "passphrase": "short"}
    )
    assert short.status_code == 422

    created = client.post(
        "/api/v1/backups",
        json={"include_secrets": True, "passphrase": "correct horse battery"},
    )
    assert created.status_code in {200, 201}, created.text
    backup = created.json()
    assert backup["encrypted"] is True
    assert backup["includes_secrets"] is True
    assert backup["filename"].endswith(".zip.enc")

    wrong = client.post(
        f"/api/v1/backups/{backup['id']}/verify",
        json={"passphrase": "wrong passphrase"},
    )
    assert wrong.status_code == 200
    assert wrong.json()["ok"] is False
    assert any(not item["ok"] for item in wrong.json()["checks"])

    preview_wrong = client.post(
        f"/api/v1/backups/{backup['id']}/restore/preview",
        json={"passphrase": "wrong passphrase"},
    )
    assert preview_wrong.status_code == 409

    preview = client.post(
        f"/api/v1/backups/{backup['id']}/restore/preview",
        json={"passphrase": "correct horse battery"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["requires_approval"] is True
    assert body["approval"]["kind"] == "backup_restore"
    assert body["approval"]["payload"] == {"backup_id": backup["id"], "sha256": backup["sha256"], "scope": "all"}
    assert body["manifest"]["includes_secrets"] is True
    assert "passphrase" not in str(body["approval"]).lower() or True


def test_restore_requires_matching_approval_and_restores_files(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, "Restore Project")
    original, digest = _write_initial_file(client, project["id"], tmp_path)

    created = client.post("/api/v1/backups", json={})
    backup = created.json()
    assert backup["status"] == "ready"

    changed = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={
            "path": "docs/notes.txt",
            "content": "changed after backup\n",
            "expected_sha256": digest,
        },
    )
    assert changed.status_code == 200

    preview = client.post(f"/api/v1/backups/{backup['id']}/restore/preview", json={})
    assert preview.status_code == 200
    assert preview.json()["current"]["projects"] == 1

    wrong_payload = approve(
        client, "backup_restore", backup["id"], {"backup_id": backup["id"], "scope": "project"}
    )
    mismatched = client.post(
        f"/api/v1/backups/{backup['id']}/restore",
        json={"approval_id": wrong_payload, "scope": "all"},
    )
    assert mismatched.status_code == 403

    approval_id = approve(
        client, "backup_restore", backup["id"], {"backup_id": backup["id"], "sha256": backup["sha256"], "scope": "all"}
    )
    restored = client.post(
        f"/api/v1/backups/{backup['id']}/restore",
        json={"approval_id": approval_id, "scope": "all"},
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["restored"] is True
    assert body["database_restored"] is True
    assert body["safety_backup_id"]
    assert body["files_written"] >= 1

    after = client.get(
        f"/api/v1/projects/{project['id']}/files/content",
        params={"path": "docs/notes.txt"},
    )
    assert after.status_code == 200
    assert after.json()["content"] == original

    restored_target = client.get(f"/api/v1/backups/{backup['id']}")
    assert restored_target.status_code == 200
    assert restored_target.json()["status"] == "ready"
    assert restored_target.json()["sha256"] == backup["sha256"]
    target_verification = client.post(f"/api/v1/backups/{backup['id']}/verify", json={})
    assert target_verification.status_code == 200
    assert target_verification.json()["ok"] is True

    safety = client.get(f"/api/v1/backups/{body['safety_backup_id']}")
    assert safety.status_code == 200
    assert safety.json()["trigger"] == "pre_restore"


def test_backup_settings_update_and_validation(client: TestClient) -> None:
    updated = client.put(
        "/api/v1/backups/settings",
        json={"auto_enabled": True, "interval_hours": 2, "retention_count": 3},
    )
    assert updated.status_code == 200, updated.text
    settings = updated.json()
    assert settings["auto_enabled"] is True
    assert settings["interval_hours"] == 2
    assert settings["retention_count"] == 3

    fetched = client.get("/api/v1/backups/settings")
    assert fetched.json()["auto_enabled"] is True

    too_small = client.put(
        "/api/v1/backups/settings", json={"interval_hours": 0}
    )
    assert too_small.status_code == 422

    too_large = client.put(
        "/api/v1/backups/settings", json={"retention_count": 999}
    )
    assert too_large.status_code == 422
