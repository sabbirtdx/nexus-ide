"""Single-port production hosting of the built frontend bundle."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>NEXUS IDE</title></head>"
        '<body><div id="root"></div><script type="module" src="/assets/index-abc123.js"></script></body></html>',
        encoding="utf-8",
    )
    (dist / "assets" / "index-abc123.js").write_text("console.log('nexus')", encoding="utf-8")
    (dist / "assets" / "index-abc123.css").write_text("body{color:#fff}", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    (dist / ".env").write_text("SECRET=do-not-serve", encoding="utf-8")
    return dist


def test_root_returns_json_pointer_without_a_built_bundle(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("NEXUS_FRONTEND_DIST", str(tmp_path / "missing-dist"))
    response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "NEXUS IDE Local Runtime"
    assert body["health"] == "/api/v1/health"
    assert client.get("/projects").status_code == 404


def test_serves_index_assets_and_spa_fallback(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    dist = _make_dist(tmp_path)
    monkeypatch.setenv("NEXUS_FRONTEND_DIST", str(dist))

    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert "NEXUS IDE" in index.text
    csp = index.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "frame-ancestors" in csp  # inherits X-Frame-Options: DENY path for docs
    assert "frame-ancestors 'none'" in csp
    assert index.headers["x-content-type-options"] == "nosniff"
    assert index.headers["cache-control"] == "no-cache"

    # Client-side routes get the SPA shell so refresh/deep links keep working.
    deep = client.get("/projects/123/settings")
    assert deep.status_code == 200
    assert "NEXUS IDE" in deep.text
    assert deep.headers["content-security-policy"] == csp

    asset = client.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert "javascript" in asset.headers["content-type"]
    assert asset.text == "console.log('nexus')"
    assert "immutable" in asset.headers["cache-control"]

    css = client.get("/assets/index-abc123.css")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]

    icon = client.get("/favicon.svg")
    assert icon.status_code == 200 and "svg" in icon.headers["content-type"]

    head = client.head("/")
    assert head.status_code == 200 and "text/html" in head.headers["content-type"]


def test_missing_assets_are_json_404_not_the_spa_shell(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    dist = _make_dist(tmp_path)
    monkeypatch.setenv("NEXUS_FRONTEND_DIST", str(dist))

    for path in ("/assets/missing-xyz.js", "/assets/nope.css"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json() == {"detail": "Not Found"}


def test_rejects_traversal_dotfiles_and_unknown_api_paths(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    dist = _make_dist(tmp_path)
    (tmp_path / "secret.txt").write_text("top-secret", encoding="utf-8")
    monkeypatch.setenv("NEXUS_FRONTEND_DIST", str(dist))

    assert client.get("/.env").status_code == 404
    assert client.get("/assets/.env").status_code == 404
    assert "top-secret" not in client.get("/..%2Fsecret.txt").text
    assert client.get("/..%2Fsecret.txt").status_code == 404
    unknown_api = client.get("/api/v1/does-not-exist")
    assert unknown_api.status_code == 404
    assert unknown_api.json() == {"detail": "Not Found"}
    # API and generated docs are never answered by the SPA catch-all.
    for path in ("/api/v1/health", "/api/v1/capabilities"):
        response = client.get(path)
        assert response.status_code == 200 and "application/json" in response.headers["content-type"]
    assert client.get("/openapi.json").status_code == 200
    assert "application/json" in client.get("/openapi.json").headers["content-type"]
    assert client.get("/docs").status_code == 200
    assert "text/html" in client.get("/docs").headers["content-type"]


def test_capability_matrix_declares_web_ui_hosting(client: TestClient) -> None:
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    matrix = {item["id"]: item for item in response.json()["capabilities"]}
    assert matrix["web_ui_hosting"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert "single-port" not in " ".join(response.json()["not_implemented"])


def test_remote_mode_keeps_api_token_guarded_but_serves_static_shell(
    tmp_path: Path, monkeypatch
) -> None:
    from app.main import app

    dist = _make_dist(tmp_path)
    monkeypatch.setenv("NEXUS_FRONTEND_DIST", str(dist))
    monkeypatch.setenv("NEXUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEXUS_WORKSPACE_ROOT", str(tmp_path / "workspaces"))
    monkeypatch.setenv("NEXUS_RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setenv("NEXUS_REMOTE_ACCESS", "1")

    admin = "a" * 24
    read_only = "r" * 24
    monkeypatch.setenv("NEXUS_ACCESS_TOKEN", admin)
    monkeypatch.setenv("NEXUS_READ_TOKEN", read_only)

    with TestClient(app, headers={"host": "127.0.0.1"}, client=("203.0.113.9", 4444)) as remote:
        # A browser on a remote device can load the shell and assets without a header...
        shell = remote.get("/")
        assert shell.status_code == 200 and "NEXUS IDE" in shell.text
        asset = remote.get("/assets/index-abc123.js")
        assert asset.status_code == 200
        # ...but API data still requires the bearer token.
        assert remote.get("/api/v1/projects").status_code == 401
        ok = remote.get("/api/v1/projects", headers={"Authorization": f"Bearer {admin}"})
        assert ok.status_code == 200
        assert remote.get("/docs").status_code == 401
    monkeypatch.delenv("NEXUS_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("NEXUS_READ_TOKEN", raising=False)
    monkeypatch.delenv("NEXUS_REMOTE_ACCESS", raising=False)
