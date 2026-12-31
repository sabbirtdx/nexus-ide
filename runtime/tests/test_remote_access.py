from __future__ import annotations

import argparse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, token_enforcement_active


def test_config_refuses_non_loopback_without_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("NEXUS_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("NEXUS_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        Settings.from_environment()


def test_config_requires_strong_token_when_remote_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_HOST", "0.0.0.0")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "short")
    with pytest.raises(ValueError, match="16 characters"):
        Settings.from_environment()

    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "a-strong-token-value")
    settings = Settings.from_environment()
    assert settings.host == "0.0.0.0"
    assert settings.allowed_hosts == ("*",)


def test_config_rejects_matching_or_short_read_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "admin-token-value-1")
    monkeypatch.setenv("NEXUS_READ_TOKEN", "admin-token-value-1")
    with pytest.raises(ValueError, match="differ"):
        Settings.from_environment()

    monkeypatch.setenv("NEXUS_READ_TOKEN", "short")
    with pytest.raises(ValueError, match="16 characters"):
        Settings.from_environment()


def test_token_enforcement_follows_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
    monkeypatch.setenv("NEXUS_HOST", "127.0.0.1")
    assert token_enforcement_active() is False
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    assert token_enforcement_active() is True


def _remote_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, peer: str) -> TestClient:
    from app.main import app

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "admin-secret-token-123")
    monkeypatch.setenv("NEXUS_READ_TOKEN", "read-only-token-456")
    return TestClient(app, headers={"host": "127.0.0.1"}, client=(peer, 40000))


def test_remote_peer_requires_admin_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "10.0.0.7") as client:
        denied = client.get("/api/v1/health")
        assert denied.status_code == 401
        assert denied.headers.get("www-authenticate", "").startswith("Bearer")

        wrong = client.get(
            "/api/v1/health", headers={"Authorization": "Bearer not-the-token"}
        )
        assert wrong.status_code == 401

        allowed = client.get(
            "/api/v1/health", headers={"Authorization": "Bearer admin-secret-token-123"}
        )
        assert allowed.status_code == 200

        header_style = client.get(
            "/api/v1/health", headers={"X-Nexus-Token": "admin-secret-token-123"}
        )
        assert header_style.status_code == 200

        # Mutations need the admin token too.
        post_denied = client.post("/api/v1/projects", json={"name": "Nope"})
        assert post_denied.status_code == 401


def test_loopback_peer_is_exempt_when_remote_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "127.0.0.1") as client:
        assert client.get("/api/v1/health").status_code == 200


def test_read_only_token_blocks_mutations(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "10.0.0.7") as client:
        headers = {"Authorization": "Bearer read-only-token-456"}
        assert client.get("/api/v1/health", headers=headers).status_code == 200
        mutation = client.post("/api/v1/projects", json={"name": "Blocked"}, headers=headers)
        assert mutation.status_code == 403
        assert "Read-only" in mutation.json()["detail"]


def test_enforcement_off_without_remote_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.main import app

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("NEXUS_ACCESS_TOKEN", raising=False)
    with TestClient(app, headers={"host": "127.0.0.1"}, client=("10.0.0.7", 40000)) as client:
        assert client.get("/api/v1/health").status_code == 200


def test_cli_start_gates_non_loopback_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("NEXUS_ACCESS_TOKEN", raising=False)

    # Without the opt-in the CLI still refuses.
    code = cli.cmd_start(argparse.Namespace(host="0.0.0.0", port=8765, force=False))
    assert code == 2
    assert "loopback" in capsys.readouterr().err.lower()

    # With the opt-in it proceeds to bind the requested host.
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", "admin-secret-token-123")
    ran: dict[str, str] = {}

    def fake_run(*args, **kwargs):  # type: ignore[no-untyped-def]
        ran["host"] = kwargs.get("host", "")

    monkeypatch.setattr("uvicorn.run", fake_run)
    # This test verifies the CLI's remote-access security gate, not the host
    # operating system's ability to bind wildcard interfaces. Keep the socket
    # capability check covered separately and make this unit test deterministic.
    monkeypatch.setattr(cli, "_port_available", lambda host, port: True)
    code = cli.cmd_start(argparse.Namespace(host="0.0.0.0", port=8765, force=True))
    assert code == 0
    assert ran["host"] == "0.0.0.0"
    captured = capsys.readouterr()
    assert "NEXUS_ACCESS_TOKEN" in captured.err


def test_forwarded_loopback_request_is_not_trusted_when_remote_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "127.0.0.1") as client:
        forwarded = {"X-Forwarded-For": "203.0.113.9"}
        denied = client.get("/api/v1/health", headers=forwarded)
        assert denied.status_code == 401
        read_only = client.post(
            "/api/v1/projects",
            json={"name": "Blocked"},
            headers={**forwarded, "Authorization": "Bearer read-only-token-456"},
        )
        assert read_only.status_code == 403
        allowed = client.get(
            "/api/v1/health",
            headers={**forwarded, "Authorization": "Bearer admin-secret-token-123"},
        )
        assert allowed.status_code == 200


def test_forwarded_loopback_request_fails_closed_when_remote_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.main import app

    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("NEXUS_ACCESS_TOKEN", raising=False)
    with TestClient(app, headers={"host": "127.0.0.1"}, client=("127.0.0.1", 40000)) as client:
        denied = client.get("/api/v1/health", headers={"X-Forwarded-For": "203.0.113.9"})
        assert denied.status_code == 401
        assert "NEXUS_REMOTE_ACCESS=1" in denied.json()["detail"]
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/auth/status").status_code == 200


def test_disable_loopback_bypass_requires_token_even_on_loopback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "127.0.0.1") as client:
        monkeypatch.setenv("NEXUS_DISABLE_LOOPBACK_BYPASS", "1")
        assert client.get("/api/v1/health").status_code == 401
        assert client.get("/api/v1/auth/status").status_code == 200
        allowed = client.get(
            "/api/v1/health", headers={"Authorization": "Bearer admin-secret-token-123"}
        )
        assert allowed.status_code == 200


def test_ipv4_mapped_loopback_peer_is_treated_as_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _remote_client(monkeypatch, tmp_path, "::ffff:127.0.0.1") as client:
        assert client.get("/api/v1/health").status_code == 200
