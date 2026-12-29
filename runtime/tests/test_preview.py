from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.preview.service import PreviewError, _detect_framework
from app.terminal.service import build_preview_bwrap_command, detect_preview_sandbox

from .conftest import blocked_sandbox, create_project


def test_preview_framework_detection_uses_loopback_arguments() -> None:
    framework, args, _ = _detect_framework("vite --clearScreen false")
    assert framework == "vite"
    assert args == ["--host", "127.0.0.1", "--port", "--strictPort"]

    framework, args, _ = _detect_framework("next dev")
    assert framework == "next"
    assert args == ["--hostname", "127.0.0.1", "--port"]


@pytest.mark.parametrize(
    "script",
    [
        "",
        "echo hello",
        "vite --host 0.0.0.0",
        "next dev --hostname=0.0.0.0",
        "ng serve --host 0.0.0.0",
    ],
)
def test_preview_rejects_unsupported_or_non_loopback_script(script: str) -> None:
    with pytest.raises(PreviewError):
        _detect_framework(script)


def test_preview_bwrap_profile_shares_network_only_in_explicit_profile(tmp_path: Path) -> None:
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    args = build_preview_bwrap_command(
        str(project_root),
        ["/runtime/bin/npm", "run", "dev"],
        environment={"HOST": "127.0.0.1", "PORT": "43100"},
        bwrap_path="/usr/bin/bwrap",
    )
    assert "--unshare-all" in args
    assert "--share-net" in args
    assert args.index("--share-net") < args.index("--cap-drop")
    assert args[-3:] == ["/runtime/bin/npm", "run", "dev"]
    assert ["--setenv", "HOST", "127.0.0.1"] == args[
        args.index("--setenv", args.index("--setenv") + 1) : args.index("--setenv", args.index("--setenv") + 1) + 3
    ] or "127.0.0.1" in args


def test_preview_bwrap_rejects_invalid_command_and_environment(tmp_path: Path) -> None:
    project_root = tmp_path / "workspace"
    project_root.mkdir()
    with pytest.raises(Exception):
        build_preview_bwrap_command(str(project_root), ["npm", "run", "dev\x00bad"])
    with pytest.raises(Exception):
        build_preview_bwrap_command(str(project_root), ["npm"], environment={"BAD KEY": "value"})


def test_preview_plan_is_blocked_without_bubblewrap(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = create_project(client)
    monkeypatch.setattr("app.preview.service.detect_preview_sandbox", blocked_sandbox)
    response = client.get(f"/api/v1/preview/projects/{project['id']}/plan")
    assert response.status_code == 409
    assert "bubblewrap" in response.json()["detail"].lower()
    assert "host-shell" not in response.json()["detail"].lower()


def test_preview_server_list_is_empty_for_new_project(client: TestClient) -> None:
    project = create_project(client)
    response = client.get(f"/api/v1/preview/projects/{project['id']}/servers")
    assert response.status_code == 200
    assert response.json() == {"project_id": project["id"], "servers": []}


def test_preview_sandbox_probe_fails_closed_when_tool_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.terminal.service.shutil.which", lambda _name: None)
    result = detect_preview_sandbox(force=True)
    assert result["available"] is False
    assert result["network"] == "blocked"
    assert "no host-shell fallback" in result["reason"].lower()
