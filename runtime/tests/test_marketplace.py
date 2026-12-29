from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import approve


def _write_catalog(root: Path) -> None:
    (root / "demo-plugin").mkdir(parents=True)
    (root / "demo-plugin" / "plugin.json").write_text(
        json.dumps(
            {
                "id": "demo-plugin",
                "name": "Demo Plugin",
                "version": "1.2.3",
                "author": "tests",
                "description": "A demo plugin with an MCP declaration.",
                "permissions": [{"tool_name": "workspace.read", "permission": "allow"}],
                "mcp": {"name": "demo", "transport": "stdio", "command": "python3", "args": ["server.py"]},
            }
        ),
        encoding="utf-8",
    )
    (root / "demo-plugin" / "server.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "perm-plugin.json").write_text(
        json.dumps(
            {
                "id": "perm-plugin",
                "name": "Perm Plugin",
                "version": "0.1.0",
                "description": "Permission-only plugin.",
                "permissions": [{"tool_name": "memory.search", "permission": "allow"}],
            }
        ),
        encoding="utf-8",
    )
    (root / "bad-id.json").write_text(
        json.dumps({"id": "Bad ID!", "name": "Bad", "version": "1.0.0"}),
        encoding="utf-8",
    )
    (root / "unknown-tool.json").write_text(
        json.dumps(
            {
                "id": "unknown-tool",
                "name": "X",
                "version": "1.0.0",
                "permissions": [{"tool_name": "no.such.tool", "permission": "allow"}],
            }
        ),
        encoding="utf-8",
    )


def _use_catalog(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "catalog"
    root.mkdir()
    _write_catalog(root)
    monkeypatch.setenv("NEXUS_PLUGIN_DIR", str(root))
    return root


def _install(client: TestClient, plugin_id: str, version: str) -> dict:
    catalog = client.get("/api/v1/marketplace").json()["catalog"]
    item = next(entry for entry in catalog if entry["id"] == plugin_id)
    assert item["version"] == version
    approval_id = approve(
        client,
        "plugin_install",
        plugin_id,
        item["approval_payload"],
    )
    response = client.post(
        f"/api/v1/marketplace/plugins/{plugin_id}/install",
        json={"approval_id": approval_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_catalog_lists_valid_and_invalid_manifests(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    body = client.get("/api/v1/marketplace").json()
    ids = [item["id"] for item in body["catalog"]]
    assert ids == ["demo-plugin", "perm-plugin"]
    assert body["installed_count"] == 0
    issue_sources = {issue["source"] for issue in body["issues"]}
    assert issue_sources == {"bad-id.json", "unknown-tool.json"}
    assert "Local catalog only" in body["trust_note"]
    demo = next(item for item in body["catalog"] if item["id"] == "demo-plugin")
    assert demo["mcp"]["transport"] == "stdio"
    assert demo["status"] == "available"


def test_install_requires_matching_approved_request(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    response = client.post(
        "/api/v1/marketplace/plugins/demo-plugin/install",
        json={"approval_id": None},
    )
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "plugin_install" in detail
    assert '"plugin_id":"demo-plugin"' in detail.replace(" ", "")

    wrong_payload = approve(client, "plugin_install", "demo-plugin", {"plugin_id": "demo-plugin", "version": "9.9.9"})
    response = client.post(
        "/api/v1/marketplace/plugins/demo-plugin/install",
        json={"approval_id": wrong_payload},
    )
    assert response.status_code == 403


def test_install_enable_disable_uninstall_lifecycle(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    record = _install(client, "demo-plugin", "1.2.3")
    assert record["status"] == "installed"
    assert record["mcp_server_id"]

    server = client.get(f"/api/v1/mcp/servers/{record['mcp_server_id']}").json()
    assert server["enabled"] is False
    assert server["command"] == "python3"
    assert Path(server["args"][0]).is_absolute()

    duplicate = client.post(
        "/api/v1/marketplace/plugins/demo-plugin/install",
        json={"approval_id": None},
    )
    assert duplicate.status_code == 409

    enabled = client.post("/api/v1/marketplace/plugins/demo-plugin/enable").json()
    assert enabled["status"] == "installed"
    server = client.get(f"/api/v1/mcp/servers/{record['mcp_server_id']}").json()
    assert server["enabled"] is True

    disabled = client.post("/api/v1/marketplace/plugins/demo-plugin/disable").json()
    assert disabled["status"] == "disabled"
    server = client.get(f"/api/v1/mcp/servers/{record['mcp_server_id']}").json()
    assert server["enabled"] is False

    removed = client.delete("/api/v1/marketplace/plugins/demo-plugin").json()
    assert removed["uninstalled"] is True
    assert removed["mcp_server_preserved"] is True
    assert client.get("/api/v1/marketplace/plugins/demo-plugin").status_code == 404
    server = client.get(f"/api/v1/mcp/servers/{record['mcp_server_id']}").json()
    assert server["enabled"] is False


def test_permission_grants_are_scoped_and_revocable(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    _install(client, "perm-plugin", "0.1.0")

    report = client.get("/api/v1/marketplace/plugins/perm-plugin/permissions").json()
    assert report["requested"][0]["tool_name"] == "memory.search"
    assert report["requested"][0]["grants"] == []

    granted = client.post(
        "/api/v1/marketplace/plugins/perm-plugin/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "backend",
            "tool_name": "memory.search",
            "permission": "allow",
        },
    )
    assert granted.status_code == 201, granted.text
    assert granted.json()["scope"] == {"plugin": "perm-plugin"}

    report = client.get("/api/v1/marketplace/plugins/perm-plugin/permissions").json()
    assert report["requested"][0]["grants"] == [
        {"subject_type": "agent_role", "subject_id": "backend", "permission": "allow"}
    ]
    assert len(report["grants"]) == 1

    permission_id = report["grants"][0]["id"]
    revoked = client.delete(f"/api/v1/marketplace/plugins/perm-plugin/permissions/{permission_id}")
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
    again = client.delete(f"/api/v1/marketplace/plugins/perm-plugin/permissions/{permission_id}")
    assert again.status_code == 200
    assert again.json()["revoked"] is False

    foreign = client.post(
        "/api/v1/tools/permissions",
        json={
            "subject_type": "agent_role",
            "subject_id": "backend",
            "tool_name": "workspace.search",
            "permission": "allow",
            "scope": {},
        },
    )
    assert foreign.status_code == 201
    crossed = client.delete(
        f"/api/v1/marketplace/plugins/perm-plugin/permissions/{foreign.json()['id']}"
    )
    assert crossed.status_code == 400


def test_permission_grant_validation(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    _install(client, "perm-plugin", "0.1.0")
    unknown_tool = client.post(
        "/api/v1/marketplace/plugins/perm-plugin/permissions",
        json={"subject_type": "agent_role", "subject_id": "backend", "tool_name": "no.such.tool", "permission": "allow"},
    )
    assert unknown_tool.status_code == 400
    unknown_role = client.post(
        "/api/v1/marketplace/plugins/perm-plugin/permissions",
        json={"subject_type": "agent_role", "subject_id": "nobody", "tool_name": "memory.search", "permission": "allow"},
    )
    assert unknown_role.status_code == 400
    missing = client.post(
        "/api/v1/marketplace/plugins/nope/permissions",
        json={"subject_type": "agent_role", "subject_id": "backend", "tool_name": "memory.search", "permission": "allow"},
    )
    assert missing.status_code == 404


def test_unknown_and_invalid_plugins_are_not_installable(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    _use_catalog(tmp_path, monkeypatch)
    assert client.get("/api/v1/marketplace/plugins/no-such-plugin").status_code == 404
    assert client.post("/api/v1/marketplace/plugins/no-such-plugin/install", json={"approval_id": None}).status_code == 404
    assert client.post("/api/v1/marketplace/plugins/bad-id/install", json={"approval_id": None}).status_code == 404
    assert client.post("/api/v1/marketplace/plugins/unknown-tool/install", json={"approval_id": None}).status_code == 404
    assert client.delete("/api/v1/marketplace/plugins/no-such-plugin").status_code == 404
    assert client.post("/api/v1/marketplace/plugins/no-such-plugin/enable").status_code == 404


def test_shipped_repo_catalog_is_valid(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("NEXUS_PLUGIN_DIR", raising=False)
    body = client.get("/api/v1/marketplace").json()
    ids = [item["id"] for item in body["catalog"]]
    assert "hello-mcp" in ids
    assert "code-reviewer" in ids
    assert body["issues"] == []
    hello = next(item for item in body["catalog"] if item["id"] == "hello-mcp")
    assert hello["mcp"]["transport"] == "stdio"
    reviewer = next(item for item in body["catalog"] if item["id"] == "code-reviewer")
    assert reviewer["mcp"] is None
    assert {p["tool_name"] for p in reviewer["permissions"]} == {"workspace.read", "workspace.search", "memory.search"}


def test_install_approval_is_invalidated_when_manifest_changes_without_version_bump(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    root = _use_catalog(tmp_path, monkeypatch)
    item = next(
        entry for entry in client.get("/api/v1/marketplace").json()["catalog"]
        if entry["id"] == "demo-plugin"
    )
    approval_id = approve(
        client, "plugin_install", "demo-plugin", item["approval_payload"]
    )

    manifest_path = root / "demo-plugin" / "plugin.json"
    changed = json.loads(manifest_path.read_text(encoding="utf-8"))
    changed["mcp"]["command"] = "different-command"
    manifest_path.write_text(json.dumps(changed), encoding="utf-8")

    response = client.post(
        "/api/v1/marketplace/plugins/demo-plugin/install",
        json={"approval_id": approval_id},
    )
    assert response.status_code == 403
    assert "payload no longer matches" in response.json()["detail"].lower()
    assert client.get("/api/v1/marketplace/plugins/demo-plugin").status_code == 404
