"""Project-scoped persistent memory and incremental codebase knowledge index."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from app.core.audit import record_audit
from app.core.utils import json_dumps, json_loads, new_id, utc_now
from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.workspace.service import (
    InvalidWorkspacePathError,
    WorkspaceEntryNotFoundError,
    is_ignored_workspace_name,
    list_workspace_entries,
    project_workspace_root,
)

MEMORY_KINDS = ("note", "decision", "task_summary", "agent_report", "architecture", "review", "other")
MAX_MEMORY_TITLE = 200
MAX_MEMORY_CONTENT = 100_000
MAX_INDEX_FILE_BYTES = 262_144
MAX_INDEX_FILES = 1500
CHUNK_LINES = 40
MAX_CHUNKS_PER_FILE = 200
TEXT_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json", ".md", ".txt", ".css", ".html",
    ".vue", ".svelte", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".bash", ".zsh", ".sql",
    ".go", ".rs", ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php",
    ".xml", ".env.example", ".gitignore", ".dockerfile", ".graphql", ".proto", ".csv", ".lua",
} 
TEXT_FILENAMES = {"README", "LICENSE", "Dockerfile", "Makefile", ".gitignore", ".gitattributes", "Procfile"}


class MemoryError_(Exception):
    """Raised for invalid memory operations."""


def _tokenize(query: str) -> list[str]:
    """Split search terms using Unicode letter/mark/number categories."""
    normalized = unicodedata.normalize("NFKC", query).casefold()
    tokens: list[str] = []
    current: list[str] = []

    def flush() -> None:
        if len(current) >= 2:
            token = "".join(current)
            if token not in tokens:
                tokens.append(token)
        current.clear()

    for character in normalized:
        category = unicodedata.category(character)
        if category[0] in {"L", "M", "N"} or category == "Pc" or character in {"\\u200c", "\\u200d"}:
            current.append(character)
        else:
            flush()
        if len(tokens) >= 10:
            break
    if len(tokens) < 10:
        flush()
    return tokens[:10]


def _fts_query(query: str) -> str:
    tokens = _tokenize(query)
    return " OR ".join(f'"{token}"' for token in tokens)


def _like_pattern(token: str) -> str:
    escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _entry_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "kind": row["kind"],
        "title": row["title"],
        "content": row["content"],
        "source": row["source"],
        "tags": json_loads(row["tags_json"], []),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _normalize_kind(kind: str) -> str:
    cleaned = kind.strip().lower()[:40] or "note"
    return cleaned if cleaned in MEMORY_KINDS else "other"


def _normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    cleaned: list[str] = []
    for tag in tags[:20]:
        value = str(tag).strip()[:40]
        if value and value not in cleaned:
            cleaned.append(value)
    return cleaned


def _reindex_memory(connection: sqlite3.Connection, entry_id: str, project_id: str, title: str, content: str, tags: list[str]) -> None:
    connection.execute("DELETE FROM memory_fts WHERE entry_id = ?", (entry_id,))
    connection.execute(
        "INSERT INTO memory_fts (entry_id, project_id, title, content, tags) VALUES (?, ?, ?, ?, ?)",
        (entry_id, project_id, title, content, " ".join(tags)),
    )


def add_memory(
    project_id: str,
    title: str,
    content: str,
    *,
    kind: str = "note",
    tags: list[str] | None = None,
    source: str = "",
) -> dict[str, Any]:
    get_project(project_id)
    clean_title = " ".join(title.split())[:MAX_MEMORY_TITLE]
    clean_content = content.strip()
    if not clean_title:
        raise MemoryError_("Memory title cannot be empty.")
    if not clean_content:
        raise MemoryError_("Memory content cannot be empty.")
    if len(clean_content) > MAX_MEMORY_CONTENT:
        raise MemoryError_(f"Memory content exceeds the {MAX_MEMORY_CONTENT}-character limit.")
    entry_id = new_id()
    now = utc_now()
    tag_list = _normalize_tags(tags)
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO memory_entries (id, project_id, kind, title, content, source, tags_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (entry_id, project_id, _normalize_kind(kind), clean_title, clean_content, source.strip()[:300], json_dumps(tag_list), now, now),
        )
        _reindex_memory(connection, entry_id, project_id, clean_title, clean_content, tag_list)
        record_audit(connection, "memory.add", entry_id, f"project={project_id} kind={kind}")
        row = connection.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    return _entry_from_row(row)


def get_memory(entry_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise MemoryError_("Memory entry not found.")
    try:
        get_project(row["project_id"])
    except ProjectNotFoundError as exc:
        raise MemoryError_("Memory entry not found.") from exc
    return _entry_from_row(row)


def update_memory(
    entry_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    kind: str | None = None,
    tags: list[str] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    current = get_memory(entry_id)
    new_title = current["title"] if title is None else " ".join(title.split())[:MAX_MEMORY_TITLE]
    new_content = current["content"] if content is None else content.strip()
    if not new_title:
        raise MemoryError_("Memory title cannot be empty.")
    if not new_content:
        raise MemoryError_("Memory content cannot be empty.")
    if len(new_content) > MAX_MEMORY_CONTENT:
        raise MemoryError_(f"Memory content exceeds the {MAX_MEMORY_CONTENT}-character limit.")
    new_kind = current["kind"] if kind is None else _normalize_kind(kind)
    new_tags = current["tags"] if tags is None else _normalize_tags(tags)
    new_source = current["source"] if source is None else source.strip()[:300]
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE memory_entries SET kind = ?, title = ?, content = ?, source = ?, tags_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_kind, new_title, new_content, new_source, json_dumps(new_tags), now, entry_id),
        )
        _reindex_memory(connection, entry_id, current["project_id"], new_title, new_content, new_tags)
        record_audit(connection, "memory.update", entry_id, "")
        row = connection.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    return _entry_from_row(row)


def delete_memory(entry_id: str) -> bool:
    with get_connection() as connection:
        row = connection.execute("SELECT project_id FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return False
        try:
            get_project(row["project_id"])
        except ProjectNotFoundError:
            return False
        connection.execute("DELETE FROM memory_fts WHERE entry_id = ?", (entry_id,))
        connection.execute("DELETE FROM memory_entries WHERE id = ?", (entry_id,))
        record_audit(connection, "memory.delete", entry_id, f"project={row['project_id']}")
        return True


def list_memory(project_id: str, kind: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    get_project(project_id)
    limit = max(1, min(limit, 500))
    with get_connection() as connection:
        if kind:
            rows = connection.execute(
                "SELECT * FROM memory_entries WHERE project_id = ? AND kind = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (project_id, _normalize_kind(kind), limit),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM memory_entries WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
    return [_entry_from_row(row) for row in rows]


def search_memory(project_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
    get_project(project_id)
    limit = max(1, min(limit, 100))
    tokens = _tokenize(query)
    if not tokens:
        return []
    results: list[dict[str, Any]] = []
    # SQLite's unicode61 tokenizer does not reliably preserve combining marks
    # in every script. Use exact Unicode-aware LIKE matching for non-ASCII terms.
    if all(token.isascii() for token in tokens):
        fts_query = _fts_query(query)
        try:
            with get_connection() as connection:
                rows = connection.execute(
                    """
                    SELECT m.*, bm25(memory_fts) AS rank
                    FROM memory_fts
                    JOIN memory_entries m ON m.id = memory_fts.entry_id
                    WHERE memory_fts.project_id = ? AND memory_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (project_id, fts_query, limit),
                ).fetchall()
            for row in rows:
                entry = _entry_from_row(row)
                entry["score"] = round(float(row["rank"]), 4)
                results.append(entry)
        except sqlite3.Error:
            results = []
        if results:
            return results
    clauses = " OR ".join(
        "(LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(content) LIKE ? ESCAPE '\\' OR LOWER(tags_json) LIKE ? ESCAPE '\\')"
        for _ in tokens
    )
    params: list[Any] = [project_id]
    for token in tokens:
        pattern = _like_pattern(token)
        params.extend([pattern, pattern, pattern])
    params.append(limit)
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT * FROM memory_entries WHERE project_id = ? AND ({clauses}) ORDER BY updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    for row in rows:
        entry = _entry_from_row(row)
        entry["score"] = 0.0
        results.append(entry)
    return results


def export_project_memory(project_id: str) -> dict[str, Any]:
    get_project(project_id)
    entries = list_memory(project_id, limit=500)
    return {
        "project_id": project_id,
        "exported_at": utc_now(),
        "format": "nexus-memory-v1",
        "entry_count": len(entries),
        "entries": entries,
        "note": "Code index chunks are derived data and are rebuilt by re-indexing rather than exported.",
    }


def delete_project_memory(project_id: str) -> int:
    get_project(project_id)
    with get_connection() as connection:
        connection.execute("DELETE FROM memory_fts WHERE project_id = ?", (project_id,))
        cursor = connection.execute("DELETE FROM memory_entries WHERE project_id = ?", (project_id,))
        record_audit(connection, "memory.delete_project", project_id, f"entries={cursor.rowcount}")
        return cursor.rowcount


def _looks_like_text(path: Path, raw: bytes) -> bool:
    if b"\x00" in raw[:4096]:
        return False
    suffix = path.suffix.casefold()
    name = path.name
    if suffix in TEXT_EXTENSIONS or name in TEXT_FILENAMES or name.startswith("README"):
        return True
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _chunk_file(path: Path, relative_path: str, content: str) -> list[tuple[int, int, str]]:
    lines = content.splitlines()
    if not lines:
        return [(1, 1, "")]
    chunks: list[tuple[int, int, str]] = []
    for start in range(0, len(lines), CHUNK_LINES):
        if len(chunks) >= MAX_CHUNKS_PER_FILE:
            break
        block = lines[start : start + CHUNK_LINES]
        text = "\n".join(block)
        if not text.strip():
            continue
        chunks.append((start + 1, start + len(block), text))
    return chunks


def _remove_chunks(connection: sqlite3.Connection, project_id: str, path: str) -> None:
    rows = connection.execute(
        "SELECT id FROM code_chunks WHERE project_id = ? AND path = ?", (project_id, path)
    ).fetchall()
    for row in rows:
        connection.execute("DELETE FROM code_fts WHERE rowid = ?", (row["id"],))
    connection.execute("DELETE FROM code_chunks WHERE project_id = ? AND path = ?", (project_id, path))


def index_project_code(project_id: str) -> dict[str, Any]:
    """Incrementally index changed workspace files without following symlinks or secrets."""
    root = project_workspace_root(project_id)
    stats: dict[str, Any] = {
        "project_id": project_id,
        "scanned": 0,
        "indexed": 0,
        "updated": 0,
        "unchanged": 0,
        "removed": 0,
        "skipped_ignored": 0,
        "skipped_binary": 0,
        "skipped_large": 0,
        "skipped_unsupported": 0,
        "chunks_written": 0,
        "truncated": False,
    }
    with get_connection() as connection:
        existing_rows = connection.execute(
            "SELECT path, sha256 FROM indexed_files WHERE project_id = ?", (project_id,)
        ).fetchall()
        existing = {row["path"]: row["sha256"] for row in existing_rows}

    seen: set[str] = set()
    for current, directory_names, file_names in os.walk(root, followlinks=False):
        kept_dirs = []
        for name in sorted(directory_names):
            if is_ignored_workspace_name(name) or (Path(current) / name).is_symlink():
                stats["skipped_ignored"] += 1
                continue
            kept_dirs.append(name)
        directory_names[:] = kept_dirs
        for name in sorted(file_names):
            if is_ignored_workspace_name(name):
                stats["skipped_ignored"] += 1
                continue
            if stats["scanned"] >= MAX_INDEX_FILES:
                stats["truncated"] = True
                break
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                stats["skipped_unsupported"] += 1
                continue
            stats["scanned"] += 1
            relative = path.relative_to(root).as_posix()
            try:
                size = path.stat().st_size
                if size > MAX_INDEX_FILE_BYTES:
                    stats["skipped_large"] += 1
                    continue
                raw = path.read_bytes()
            except OSError:
                stats["skipped_unsupported"] += 1
                continue
            if not _looks_like_text(path, raw):
                stats["skipped_binary"] += 1
                continue
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                stats["skipped_binary"] += 1
                continue
            digest = hashlib.sha256(raw).hexdigest()
            seen.add(relative)
            if existing.get(relative) == digest:
                stats["unchanged"] += 1
                continue
            chunks = _chunk_file(path, relative, content)
            modified_at = utc_now()
            with get_connection() as connection:
                _remove_chunks(connection, project_id, relative)
                for start_line, end_line, text in chunks:
                    cursor = connection.execute(
                        "INSERT INTO code_chunks (project_id, path, start_line, end_line, content) VALUES (?, ?, ?, ?, ?)",
                        (project_id, relative, start_line, end_line, text),
                    )
                    connection.execute(
                        "INSERT INTO code_fts (rowid, chunk_id, project_id, path, content) VALUES (?, ?, ?, ?, ?)",
                        (cursor.lastrowid, cursor.lastrowid, project_id, relative, text),
                    )
                connection.execute(
                    """
                    INSERT INTO indexed_files (project_id, path, sha256, size_bytes, modified_at, indexed_at, chunks)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, path) DO UPDATE SET
                        sha256 = excluded.sha256,
                        size_bytes = excluded.size_bytes,
                        modified_at = excluded.modified_at,
                        indexed_at = excluded.indexed_at,
                        chunks = excluded.chunks
                    """,
                    (project_id, relative, digest, size, modified_at, modified_at, len(chunks)),
                )
            stats["chunks_written"] += len(chunks)
            if relative in existing:
                stats["updated"] += 1
            else:
                stats["indexed"] += 1
        if stats["truncated"]:
            break

    removed = [path for path in existing if path not in seen]
    if removed:
        with get_connection() as connection:
            for relative in removed:
                _remove_chunks(connection, project_id, relative)
                connection.execute(
                    "DELETE FROM indexed_files WHERE project_id = ? AND path = ?", (project_id, relative)
                )
            stats["removed"] = len(removed)
    with get_connection() as connection:
        record_audit(
            connection,
            "memory.index",
            project_id,
            f"indexed={stats['indexed']} updated={stats['updated']} removed={stats['removed']} unchanged={stats['unchanged']} chunks={stats['chunks_written']}",
        )
    return stats


def index_status(project_id: str) -> dict[str, Any]:
    get_project(project_id)
    with get_connection() as connection:
        files = connection.execute(
            "SELECT COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes, COALESCE(SUM(chunks), 0) AS chunks, MAX(indexed_at) AS last_indexed_at FROM indexed_files WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        memory_count = connection.execute(
            "SELECT COUNT(*) AS count FROM memory_entries WHERE project_id = ?", (project_id,)
        ).fetchone()
    return {
        "project_id": project_id,
        "indexed_files": int(files["files"] or 0),
        "indexed_bytes": int(files["bytes"] or 0),
        "chunks": int(files["chunks"] or 0),
        "last_indexed_at": files["last_indexed_at"],
        "memory_entries": int(memory_count["count"] or 0),
    }


def search_code(project_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
    get_project(project_id)
    limit = max(1, min(limit, 100))
    tokens = _tokenize(query)
    if not tokens:
        return []

    rows = []
    if all(token.isascii() for token in tokens):
        try:
            with get_connection() as connection:
                rows = connection.execute(
                    """
                    SELECT c.path, c.start_line, c.end_line, c.content, bm25(code_fts) AS rank
                    FROM code_fts
                    JOIN code_chunks c ON c.id = code_fts.rowid
                    WHERE code_fts.project_id = ? AND code_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (project_id, _fts_query(query), limit),
                ).fetchall()
        except sqlite3.Error:
            rows = []
        if rows:
            return [
                {
                    "path": row["path"],
                    "start_line": row["start_line"],
                    "end_line": row["end_line"],
                    "content": row["content"][:1200],
                    "score": round(float(row["rank"]), 4),
                }
                for row in rows
            ]

    # Use Unicode-aware substring matching when FTS tokenization is unsuitable
    # (including Bengali combining marks), and as a resilient FTS fallback.
    clauses = " OR ".join(
        "(LOWER(path) LIKE ? ESCAPE '\\\\' OR LOWER(content) LIKE ? ESCAPE '\\\\')"
        for _ in tokens
    )
    params: list[Any] = [project_id]
    for token in tokens:
        pattern = _like_pattern(token)
        params.extend([pattern, pattern])
    params.append(limit)
    with get_connection() as connection:
        fallback_rows = connection.execute(
            f"""
            SELECT path, start_line, end_line, content
            FROM code_chunks
            WHERE project_id = ? AND ({clauses})
            ORDER BY path, start_line
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [
        {
            "path": row["path"],
            "start_line": row["start_line"],
            "end_line": row["end_line"],
            "content": row["content"][:1200],
            "score": 0.0,
        }
        for row in fallback_rows
    ]


def clear_code_index(project_id: str) -> dict[str, int]:
    get_project(project_id)
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id FROM code_chunks WHERE project_id = ?", (project_id,)
        ).fetchall()
        for row in rows:
            connection.execute("DELETE FROM code_fts WHERE rowid = ?", (row["id"],))
        chunks = connection.execute("DELETE FROM code_chunks WHERE project_id = ?", (project_id,)).rowcount
        files = connection.execute("DELETE FROM indexed_files WHERE project_id = ?", (project_id,)).rowcount
        record_audit(connection, "memory.index.clear", project_id, f"chunks={chunks} files={files}")
    return {"removed_chunks": chunks, "removed_files": files}
