"""Project memory, semantic-lite search, code index, and export API."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from app.memory.schemas import MemoryCreate, MemoryIndexRequest, MemoryUpdate
from app.memory.service import (
    MemoryError_,
    add_memory,
    clear_code_index,
    delete_memory,
    delete_project_memory,
    export_project_memory,
    get_memory,
    index_project_code,
    index_status,
    list_memory,
    search_code,
    search_memory,
    update_memory,
)
from app.projects.service import ProjectNotFoundError
from app.workspace.service import WorkspaceEntryNotFoundError

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


def _memory_http(exc: Exception) -> HTTPException:
    if isinstance(exc, (ProjectNotFoundError, WorkspaceEntryNotFoundError)) or "not found" in str(exc).lower():
        return HTTPException(status_code=404, detail=str(exc) or "Not found.")
    if isinstance(exc, MemoryError_):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Memory operation failed.")


@router.get("")
async def list_memory_entries(
    project_id: str = Query(..., min_length=1, max_length=80),
    kind: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[dict[str, Any]]:
    try:
        return list_memory(project_id, kind, limit)
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.post("", status_code=201)
async def create_memory_entry(payload: MemoryCreate) -> dict[str, Any]:
    try:
        return add_memory(
            payload.project_id,
            payload.title,
            payload.content,
            kind=payload.kind,
            tags=payload.tags,
            source=payload.source,
        )
    except (ProjectNotFoundError, MemoryError_, WorkspaceEntryNotFoundError) as exc:
        raise _memory_http(exc) from exc


@router.get("/search")
async def search_project_knowledge(
    project_id: str = Query(..., min_length=1, max_length=80),
    q: str = Query(..., min_length=1, max_length=200),
    scope: Literal["memory", "code", "all"] = Query(default="all"),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    try:
        memory_hits = search_memory(project_id, q, limit) if scope in {"memory", "all"} else []
        code_hits = search_code(project_id, q, limit) if scope in {"code", "all"} else []
        return {"project_id": project_id, "query": q, "scope": scope, "memory": memory_hits, "code": code_hits}
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.get("/export")
async def export_memory(project_id: str = Query(..., min_length=1, max_length=80)) -> dict[str, Any]:
    try:
        return export_project_memory(project_id)
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.get("/status")
async def memory_index_status(project_id: str = Query(..., min_length=1, max_length=80)) -> dict[str, Any]:
    try:
        return index_status(project_id)
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.post("/index")
async def build_project_index(payload: MemoryIndexRequest) -> dict[str, Any]:
    try:
        stats = index_project_code(payload.project_id)
        stats["status"] = index_status(payload.project_id)
        return stats
    except (ProjectNotFoundError, WorkspaceEntryNotFoundError) as exc:
        raise _memory_http(exc) from exc


@router.delete("/index")
async def remove_project_index(project_id: str = Query(..., min_length=1, max_length=80)) -> dict[str, Any]:
    try:
        return clear_code_index(project_id)
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.delete("/project/{project_id}")
async def remove_project_memory(
    project_id: str,
    include_index: bool = Query(default=True),
) -> dict[str, Any]:
    try:
        removed = delete_project_memory(project_id)
        index_removed = clear_code_index(project_id) if include_index else None
        return {"project_id": project_id, "removed_entries": removed, "index": index_removed}
    except ProjectNotFoundError as exc:
        raise _memory_http(exc) from exc


@router.get("/{entry_id}")
async def get_memory_entry(entry_id: str) -> dict[str, Any]:
    try:
        return get_memory(entry_id)
    except MemoryError_ as exc:
        raise _memory_http(exc) from exc


@router.patch("/{entry_id}")
async def update_memory_entry(entry_id: str, payload: MemoryUpdate) -> dict[str, Any]:
    try:
        return update_memory(entry_id, **payload.model_dump(exclude_unset=True))
    except MemoryError_ as exc:
        raise _memory_http(exc) from exc


@router.delete("/{entry_id}")
async def delete_memory_entry(entry_id: str) -> dict[str, bool]:
    return {"deleted": delete_memory(entry_id)}
