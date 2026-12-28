"""Accounts, bearer sessions, RBAC rules, and project ownership isolation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.auth.security import hash_session_token
from app.database.connection import get_connection

ADMIN_TOKEN = "admin-secret-token-123"
READ_TOKEN = "read-only-token-456"
REMOTE_PEER = "10.0.0.7"
PASSWORD = "correct-horse-battery"


def _env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("NEXUS_READ_TOKEN", READ_TOKEN)


def _local_client() -> TestClient:
    from app.main import app

    return TestClient(app, headers={"host": "127.0.0.1"}, client=("127.0.0.1", 40100))


def _remote_cm():
    from app.main import app

    return TestClient(app, headers={"host": "127.0.0.1"}, client=(REMOTE_PEER, 40100))


def _create_user(local: TestClient, username: str, role: str, display_name: str = "") -> dict:
    response = local.post(
        "/api/v1/auth/users",
        json={"username": username, "password": PASSWORD, "role": role, "display_name": display_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login(remote: TestClient, username: str) -> dict:
    response = remote.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["token"] and len(body["token"]) >= 32
    return body


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_local_admin_manages_accounts_without_exposing_hashes(
    monkeypatch, tmp_path: Path
) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        status = local.get("/api/v1/auth/status")
        assert status.status_code == 200
        assert status.json()["accounts_enabled"] is False
        assert status.json()["user_count"] == 0

        created = _create_user(local, "Alice", "admin", "Alice Admin")
        assert created["username"] == "alice"
        assert created["role"] == "admin"
        assert "password" not in created and "password_hash" not in created

        listed = local.get("/api/v1/auth/users")
        assert listed.status_code == 200
        assert [user["username"] for user in listed.json()] == ["alice"]
        assert "scrypt$" not in listed.text

        duplicate = local.post(
            "/api/v1/auth/users",
            json={"username": "alice", "password": PASSWORD, "role": "viewer"},
        )
        assert duplicate.status_code == 409
        weak = local.post(
            "/api/v1/auth/users",
            json={"username": "bob", "password": "short", "role": "viewer"},
        )
        assert weak.status_code == 422
        bad_name = local.post(
            "/api/v1/auth/users",
            json={"username": "Not Valid!", "password": PASSWORD, "role": "viewer"},
        )
        assert bad_name.status_code == 400

        status = local.get("/api/v1/auth/status").json()
        assert status["accounts_enabled"] is True and status["user_count"] == 1

        with get_connection() as connection:
            actions = {
                row["action"]
                for row in connection.execute("SELECT action FROM audit_logs").fetchall()
            }
        assert "auth.user_create" in actions
        # Never log the clear-text password.
        with get_connection() as connection:
            details = " ".join(
                str(row["detail"]) for row in connection.execute("SELECT detail FROM audit_logs").fetchall()
            )
        assert PASSWORD not in details
        # Remote peer still cannot reach the API without a credential.
        assert remote.get("/api/v1/auth/users").status_code == 401
        assert remote.post("/api/v1/auth/login", json={"username": "alice", "password": PASSWORD}).status_code == 200
    assert remote is not None


def test_login_status_and_me_on_remote_peer(monkeypatch, tmp_path: Path) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        _create_user(local, "editor1", "editor", "Editor One")

        status = remote.get("/api/v1/auth/status")
        assert status.status_code == 200
        assert status.json()["accounts_enabled"] is True
        assert status.json()["roles"] == ["admin", "editor", "viewer"]
        assert status.json()["session_ttl_hours"] == 12

        unknown = remote.post("/api/v1/auth/login", json={"username": "ghost", "password": PASSWORD})
        wrong = remote.post("/api/v1/auth/login", json={"username": "editor1", "password": "wrong-password-1"})
        assert unknown.status_code == 401 and wrong.status_code == 401
        assert unknown.json()["detail"] == "Invalid username or password."
        assert wrong.json()["detail"] == "Invalid username or password."

        session = _login(remote, "editor1")
        me = remote.get("/api/v1/auth/me", headers=_auth(session["token"]))
        assert me.status_code == 200
        assert me.json() == {
            "kind": "user",
            "role": "editor",
            "user_id": session["user"]["id"],
            "username": "editor1",
            "can_write": True,
        }
        assert local.get("/api/v1/auth/me").json()["kind"] == "local"
        assert local.get("/api/v1/auth/me").json()["role"] == "admin"


def test_role_rules_for_viewer_editor_and_admin_sessions(monkeypatch, tmp_path: Path) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        _create_user(local, "admin1", "admin")
        _create_user(local, "editor1", "editor")
        _create_user(local, "viewer1", "viewer")

        viewer = _auth(_login(remote, "viewer1")["token"])
        editor = _auth(_login(remote, "editor1")["token"])
        admin = _auth(_login(remote, "admin1")["token"])

        assert remote.get("/api/v1/projects", headers=viewer).status_code == 200
        blocked = remote.post("/api/v1/projects", json={"name": "Nope"}, headers=viewer)
        assert blocked.status_code == 403 and "Read-only" in blocked.json()["detail"]
        assert remote.get("/api/v1/auth/users", headers=viewer).status_code == 403
        assert remote.post("/api/v1/auth/users", json={"username": "x1x", "password": PASSWORD, "role": "viewer"}, headers=viewer).status_code == 403
        assert remote.get("/api/v1/auth/me", headers=viewer).json()["can_write"] is False

        # Editor can create projects and change workspace files...
        project = remote.post("/api/v1/projects", json={"name": "Editor Project"}, headers=editor)
        assert project.status_code == 201
        # ...but not manage users, providers, backups, GitHub credentials, or emergency stop.
        assert remote.get("/api/v1/auth/users", headers=editor).status_code == 403
        assert remote.post("/api/v1/auth/users", json={"username": "x2x", "password": PASSWORD, "role": "viewer"}, headers=editor).status_code == 403
        provider_block = remote.put("/api/v1/providers/openai_compatible", json={"enabled": False}, headers=editor)
        assert provider_block.status_code == 403
        backup_block = remote.post("/api/v1/backups", json={}, headers=editor)
        assert backup_block.status_code == 403
        stop_block = remote.post("/api/v1/security/stop-all", headers=editor)
        assert stop_block.status_code == 403
        disconnect_block = remote.delete("/api/v1/connections/github", headers=editor)
        assert disconnect_block.status_code == 403
        assert remote.get("/api/v1/providers", headers=editor).status_code == 200

        # Admin can manage users and backups.
        created = remote.post(
            "/api/v1/auth/users",
            json={"username": "extra1", "password": PASSWORD, "role": "viewer"},
            headers=admin,
        )
        assert created.status_code == 201
        assert remote.get("/api/v1/auth/users", headers=admin).status_code == 200
        assert remote.post("/api/v1/backups", json={}, headers=admin).status_code in {200, 201}

        # Service tokens keep their existing behavior.
        assert remote.get("/api/v1/projects", headers=_auth(ADMIN_TOKEN)).status_code == 200
        assert remote.post(
            "/api/v1/auth/users",
            json={"username": "svc1", "password": PASSWORD, "role": "viewer"},
            headers=_auth(ADMIN_TOKEN),
        ).status_code == 201
        assert remote.get("/api/v1/projects", headers=_auth(READ_TOKEN)).status_code == 200
        assert remote.post("/api/v1/projects", json={"name": "Nope"}, headers=_auth(READ_TOKEN)).status_code == 403
        assert remote.get("/api/v1/auth/users", headers=_auth(READ_TOKEN)).status_code == 403


def test_project_ownership_isolation_and_admin_visibility(monkeypatch, tmp_path: Path) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        admin_user = _create_user(local, "admin1", "admin")
        editor_a = _create_user(local, "editor_a", "editor")
        editor_b = _create_user(local, "editor_b", "editor")
        _ = admin_user
        token_a = _auth(_login(remote, "editor_a")["token"])
        token_b = _auth(_login(remote, "editor_b")["token"])
        token_admin = _auth(_login(remote, "admin1")["token"])

        created = remote.post("/api/v1/projects", json={"name": "A Private Project"}, headers=token_a)
        assert created.status_code == 201
        project_id = created.json()["id"]
        assert created.json()["owner_id"] == editor_a["id"]

        # Owner sees and can write the project workspace.
        assert [p["id"] for p in remote.get("/api/v1/projects", headers=token_a).json()] == [project_id]
        assert remote.get(f"/api/v1/projects/{project_id}", headers=token_a).status_code == 200
        files = remote.get(f"/api/v1/projects/{project_id}/files", headers=token_a)
        assert files.status_code == 200
        write = remote.put(
            f"/api/v1/projects/{project_id}/files/content",
            json={"path": "note.txt", "content": "hello from alice", "expected_sha256": None},
            headers=token_a,
        )
        assert write.status_code in {200, 201}, write.text

        # Other editors cannot see the project or touch its workspace (404, no existence leak).
        assert remote.get("/api/v1/projects", headers=token_b).json() == []
        assert remote.get(f"/api/v1/projects/{project_id}", headers=token_b).status_code == 404
        assert remote.get(f"/api/v1/projects/{project_id}/files", headers=token_b).status_code == 404
        assert remote.get(
            f"/api/v1/projects/{project_id}/files/content?path=note.txt", headers=token_b
        ).status_code == 404
        assert remote.put(
            f"/api/v1/projects/{project_id}/files/content",
            json={"path": "note.txt", "content": "hijack", "expected_sha256": None},
            headers=token_b,
        ).status_code == 404

        # Admin sessions and the loopback operator see everything.
        assert [p["id"] for p in remote.get("/api/v1/projects", headers=token_admin).json()] == [project_id]
        assert remote.get(f"/api/v1/projects/{project_id}/files", headers=token_admin).status_code == 200
        assert [p["id"] for p in local.get("/api/v1/projects").json()] == [project_id]

        # A file created by the loopback operator (legacy, unowned) is admin-only.
        legacy = local.post("/api/v1/projects", json={"name": "Local Legacy"})
        assert legacy.status_code == 201 and legacy.json()["owner_id"] is None
        legacy_id = legacy.json()["id"]
        assert remote.get(f"/api/v1/projects/{legacy_id}", headers=token_a).status_code == 404
        assert remote.get(f"/api/v1/projects/{legacy_id}", headers=token_admin).status_code == 200

        # Editor B can still create their own project.
        own_b = remote.post("/api/v1/projects", json={"name": "B Project"}, headers=token_b)
        assert own_b.status_code == 201 and own_b.json()["owner_id"] == editor_b["id"]
        assert [p["id"] for p in remote.get("/api/v1/projects", headers=token_b).json()] == [own_b.json()["id"]]


def test_session_revocation_disable_and_expiry(monkeypatch, tmp_path: Path) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        admin = _create_user(local, "admin1", "admin")
        editor = _create_user(local, "editor1", "editor")
        _ = admin

        session = _login(remote, "editor1")
        token = session["token"]
        assert remote.get("/api/v1/auth/me", headers=_auth(token)).status_code == 200

        logout = remote.post("/api/v1/auth/logout", headers=_auth(token))
        assert logout.status_code == 200 and logout.json() == {"revoked": True}
        assert remote.get("/api/v1/auth/me", headers=_auth(token)).status_code == 401

        # Disabling revokes live sessions and blocks new logins.
        second = _login(remote, "editor1")["token"]
        patched = local.patch(f"/api/v1/auth/users/{editor['id']}", json={"disabled": True})
        assert patched.status_code == 200 and patched.json()["disabled"] is True
        assert remote.get("/api/v1/auth/me", headers=_auth(second)).status_code == 401
        assert remote.post("/api/v1/auth/login", json={"username": "editor1", "password": PASSWORD}).status_code == 401
        assert local.patch(f"/api/v1/auth/users/{editor['id']}", json={"disabled": False}).status_code == 200

        # Admin can revoke all sessions for a user.
        third = _login(remote, "editor1")["token"]
        revoked = local.post(f"/api/v1/auth/users/{editor['id']}/revoke-sessions")
        assert revoked.status_code == 200 and revoked.json()["revoked"] >= 1
        assert remote.get("/api/v1/auth/me", headers=_auth(third)).status_code == 401

        # Expired sessions are rejected.
        fourth = _login(remote, "editor1")["token"]
        with get_connection() as connection:
            connection.execute(
                "UPDATE user_sessions SET expires_at = '2000-01-01T00:00:00+00:00'"
            )
        assert remote.get("/api/v1/auth/me", headers=_auth(fourth)).status_code == 401

        # Password change revokes sessions too.
        fifth = _login(remote, "editor1")["token"]
        changed = local.patch(f"/api/v1/auth/users/{editor['id']}", json={"password": "another-strong-pass"})
        assert changed.status_code == 200
        assert remote.get("/api/v1/auth/me", headers=_auth(fifth)).status_code == 401
        assert remote.post("/api/v1/auth/login", json={"username": "editor1", "password": "another-strong-pass"}).status_code == 200


def test_last_admin_protection_and_delete_rules(monkeypatch, tmp_path: Path) -> None:
    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        admin = _create_user(local, "admin1", "admin")
        admin_token = _auth(_login(remote, "admin1")["token"])

        demote = local.patch(f"/api/v1/auth/users/{admin['id']}", json={"role": "editor"})
        assert demote.status_code == 409
        disable = local.patch(f"/api/v1/auth/users/{admin['id']}", json={"disabled": True})
        assert disable.status_code == 409
        delete_last = local.delete(f"/api/v1/auth/users/{admin['id']}")
        assert delete_last.status_code == 409
        self_delete = remote.delete(f"/api/v1/auth/users/{admin['id']}", headers=admin_token)
        assert self_delete.status_code == 409

        second = _create_user(local, "admin2", "admin")
        ok_delete = local.delete(f"/api/v1/auth/users/{admin['id']}")
        assert ok_delete.status_code == 200 and ok_delete.json() == {"deleted": True, "id": admin["id"]}
        assert remote.get("/api/v1/auth/me", headers=admin_token).status_code == 401

        # Remaining admin cannot be demoted either.
        assert local.patch(f"/api/v1/auth/users/{second['id']}", json={"role": "viewer"}).status_code == 409
        assert local.delete(f"/api/v1/auth/users/{second['id']}").status_code == 409

        # Unknown user ids are honest 404s.
        assert local.delete("/api/v1/auth/users/does-not-exist").status_code == 404
        assert local.patch("/api/v1/auth/users/does-not-exist", json={"disabled": True}).status_code == 404
        assert local.post("/api/v1/auth/users/does-not-exist/revoke-sessions").status_code == 404


def test_session_last_seen_writes_are_throttled(monkeypatch, tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from app.auth.service import resolve_session

    _env(monkeypatch, tmp_path)
    with _remote_cm() as remote:
        local = _local_client()
        _create_user(local, "admin1", "admin")
        _create_user(local, "editor1", "editor")
        token = _login(remote, "editor1")["token"]
        fixed_now = datetime.now(timezone.utc)

        monkeypatch.setattr("app.auth.service._utc_now", lambda: fixed_now)
        recent = (fixed_now - timedelta(seconds=30)).isoformat()
        with get_connection() as connection:
            connection.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE token_hash = ?",
                (recent, hash_session_token(token)),
            )

        assert resolve_session(token) is not None
        with get_connection() as connection:
            value = connection.execute(
                "SELECT last_seen_at FROM user_sessions WHERE token_hash = ?",
                (hash_session_token(token),),
            ).fetchone()["last_seen_at"]
        assert value == recent

        stale = (fixed_now - timedelta(seconds=61)).isoformat()
        with get_connection() as connection:
            connection.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE token_hash = ?",
                (stale, hash_session_token(token)),
            )

        assert resolve_session(token) is not None
        with get_connection() as connection:
            value = connection.execute(
                "SELECT last_seen_at FROM user_sessions WHERE token_hash = ?",
                (hash_session_token(token),),
            ).fetchone()["last_seen_at"]
        assert value == fixed_now.isoformat()
