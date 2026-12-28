from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import create_project


def test_memory_crud_search_and_kind_normalization(client: TestClient) -> None:
    project = create_project(client)

    created = client.post(
        "/api/v1/memory",
        json={
            "project_id": project["id"],
            "title": "  Decision: use SQLite  ",
            "content": "We will use SQLite with FTS5 for local search.",
            "kind": "decision",
            "tags": ["storage", "search"],
            "source": "test",
        },
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    assert entry["title"] == "Decision: use SQLite"
    assert entry["kind"] == "decision"
    assert entry["tags"] == ["storage", "search"]

    listed = client.get("/api/v1/memory", params={"project_id": project["id"]})
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    fetched = client.get(f"/api/v1/memory/{entry['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["content"].startswith("We will use SQLite")

    updated = client.patch(
        f"/api/v1/memory/{entry['id']}",
        json={"title": "SQLite decision", "content": "Updated decision content."},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "SQLite decision"
    assert updated.json()["content"] == "Updated decision content."

    search = client.get(
        "/api/v1/memory/search",
        params={"project_id": project["id"], "q": "SQLite", "scope": "memory"},
    )
    assert search.status_code == 200
    assert search.json()["memory"]
    assert search.json()["code"] == []

    unknown_kind = client.post(
        "/api/v1/memory",
        json={
            "project_id": project["id"],
            "title": "Odd kind",
            "content": "Kind outside the catalog.",
            "kind": "secret_kind",
        },
    )
    assert unknown_kind.status_code == 201
    assert unknown_kind.json()["kind"] == "other"

    exported = client.get("/api/v1/memory/export", params={"project_id": project["id"]})
    assert exported.status_code == 200
    body = exported.json()
    assert body["format"] == "nexus-memory-v1"
    assert body["entry_count"] == 2

    deleted = client.delete(f"/api/v1/memory/{entry['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    missing = client.get(f"/api/v1/memory/{entry['id']}")
    assert missing.status_code == 404

    removed = client.delete(f"/api/v1/memory/project/{project['id']}")
    assert removed.status_code == 200
    assert removed.json()["removed_entries"] == 1


def test_memory_requires_existing_project(client: TestClient) -> None:
    response = client.post(
        "/api/v1/memory",
        json={
            "project_id": "00000000-0000-4000-8000-000000000000",
            "title": "Orphan",
            "content": "No project.",
        },
    )
    assert response.status_code == 404

    blank_title = client.post(
        "/api/v1/memory",
        json={"project_id": "00000000-0000-4000-8000-000000000000", "title": "  ", "content": "x"},
    )
    assert blank_title.status_code in {400, 404, 422}


def test_code_index_status_search_reindex_and_clear(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client)
    root = tmp_path / "workspaces" / project["id"]
    (root / "src").mkdir(parents=True)
    target = root / "src" / "math_utils.py"
    original = "def calculate_total(values):\n    return sum(values)\n"
    target.write_text(original, encoding="utf-8")

    indexed = client.post("/api/v1/memory/index", json={"project_id": project["id"]})
    assert indexed.status_code == 200, indexed.text
    stats = indexed.json()
    assert stats["indexed"] >= 1
    assert stats["chunks_written"] >= 1

    status = client.get("/api/v1/memory/status", params={"project_id": project["id"]})
    assert status.status_code == 200
    assert status.json()["indexed_files"] >= 1
    assert status.json()["chunks"] >= 1

    code_search = client.get(
        "/api/v1/memory/search",
        params={"project_id": project["id"], "q": "calculate_total", "scope": "code"},
    )
    assert code_search.status_code == 200
    hits = code_search.json()["code"]
    assert hits
    assert hits[0]["path"] == "src/math_utils.py"

    original_hash = hashlib.sha256(original.encode("utf-8")).hexdigest()
    updated_content = "def calculate_total(values):\n    return sum(values) * 1\n"
    saved = client.put(
        f"/api/v1/projects/{project['id']}/files/content",
        json={
            "path": "src/math_utils.py",
            "content": updated_content,
            "expected_sha256": original_hash,
        },
    )
    assert saved.status_code == 200

    reindexed = client.post("/api/v1/memory/index", json={"project_id": project["id"]})
    assert reindexed.status_code == 200
    assert reindexed.json()["updated"] >= 1

    cleared = client.delete("/api/v1/memory/index", params={"project_id": project["id"]})
    assert cleared.status_code == 200
    assert cleared.json()["removed_files"] == 1
    assert cleared.json()["removed_chunks"] >= 1

    empty_search = client.get(
        "/api/v1/memory/search",
        params={"project_id": project["id"], "q": "calculate_total", "scope": "code"},
    )
    assert empty_search.status_code == 200
    assert empty_search.json()["code"] == []


def test_memory_search_supports_bengali_unicode_terms(client: TestClient) -> None:
    project = create_project(client, "Bangla Memory Project")
    created = client.post(
        "/api/v1/memory",
        json={
            "project_id": project["id"],
            "title": "বাংলা প্রকল্পের সিদ্ধান্ত",
            "content": "এই প্রকল্পে বাংলা ভাষার নোট ও সিদ্ধান্ত সংরক্ষণ করা হবে।",
            "kind": "decision",
            "tags": ["বাংলা", "সিদ্ধান্ত"],
        },
    )
    assert created.status_code == 201, created.text

    search = client.get(
        "/api/v1/memory/search",
        params={"project_id": project["id"], "q": "বাংলা ভাষা", "scope": "memory"},
    )
    assert search.status_code == 200, search.text
    assert any(item["id"] == created.json()["id"] for item in search.json()["memory"])


def test_code_index_search_supports_bengali_unicode_terms(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, "Bangla Code Search")
    root = tmp_path / "workspaces" / project["id"]
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.md").write_text(
        "# বাংলা ভাষার নোট\nএই প্রকল্পে বাংলা ডকুমেন্টেশন রাখা হবে।\n",
        encoding="utf-8",
    )

    indexed = client.post("/api/v1/memory/index", json={"project_id": project["id"]})
    assert indexed.status_code == 200, indexed.text

    search = client.get(
        "/api/v1/memory/search",
        params={"project_id": project["id"], "q": "বাংলা ভাষা", "scope": "code"},
    )
    assert search.status_code == 200, search.text
    assert any(item["path"] == "notes.md" for item in search.json()["code"])
