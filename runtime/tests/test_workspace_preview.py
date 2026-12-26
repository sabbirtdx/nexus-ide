from __future__ import annotations

import os

from fastapi.testclient import TestClient

from .conftest import create_project


def _write(client: TestClient, project_id: str, path: str, content: str) -> None:
    response = client.put(
        f"/api/v1/projects/{project_id}/files/content",
        json={"path": path, "content": content},
    )
    assert response.status_code == 200, response.text


def test_html_preview_serves_sandboxed_document(client: TestClient) -> None:
    project = create_project(client, "Preview Project")
    project_id = project["id"]
    _write(client, project_id, "index.html", "<!doctype html><title>Hi</title><h1>Hi</h1>")

    response = client.get(f"/api/v1/projects/{project_id}/files/preview/index.html")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["x-content-type-options"] == "nosniff"
    # Preview documents are framed by the frontend origin in a sandboxed iframe,
    # so the blanket deny-frame headers must not be applied here.
    assert "x-frame-options" not in response.headers
    assert "cross-origin-resource-policy" not in response.headers
    csp = response.headers["content-security-policy"]
    assert "sandbox" in csp
    assert "default-src 'none'" in csp
    assert "frame-ancestors" in csp
    assert "http://127.0.0.1:5173" in csp
    assert response.text == "<!doctype html><title>Hi</title><h1>Hi</h1>"


def test_non_preview_endpoints_keep_deny_frame_headers(client: TestClient) -> None:
    project = create_project(client, "Headers Project")
    response = client.get(f"/api/v1/projects/{project['id']}/files")
    assert response.status_code == 200, response.text
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"


def test_css_and_image_preview_content_types(client: TestClient) -> None:
    project = create_project(client, "Assets Project")
    project_id = project["id"]
    _write(client, project_id, "style.css", "body { color: red; }")

    css = client.get(f"/api/v1/projects/{project_id}/files/preview/style.css")
    assert css.status_code == 200, css.text
    assert css.headers["content-type"].startswith("text/css")
    assert css.text == "body { color: red; }"
    # Non-document responses do not need the frame CSP.
    assert "content-security-policy" not in css.headers

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    workspace_root = os.environ["NEXUS_WORKSPACE_ROOT"]
    image_path = os.path.join(workspace_root, project_id, "logo.png")
    with open(image_path, "wb") as handle:
        handle.write(png_bytes)

    image = client.get(f"/api/v1/projects/{project_id}/files/preview/logo.png")
    assert image.status_code == 200, image.text
    assert image.headers["content-type"] == "image/png"
    assert image.content == png_bytes


def test_preview_rejects_unsupported_traversal_and_missing(client: TestClient) -> None:
    project = create_project(client, "Guard Project")
    project_id = project["id"]
    _write(client, project_id, "app.exe", "not really an exe")

    unsupported = client.get(f"/api/v1/projects/{project_id}/files/preview/app.exe")
    assert unsupported.status_code == 415

    traversal = client.get(f"/api/v1/projects/{project_id}/files/preview/../../etc/passwd")
    assert traversal.status_code in (400, 404)

    encoded = client.get(f"/api/v1/projects/{project_id}/files/preview/%2e%2e%2fsecret.txt")
    assert encoded.status_code in (400, 404)

    missing = client.get(f"/api/v1/projects/{project_id}/files/preview/nope.html")
    assert missing.status_code == 404
