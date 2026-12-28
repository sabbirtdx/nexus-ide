"""Project workspace file APIs with hash-guarded saves and approved mutations."""

from __future__ import annotations

from uuid import UUID
import ipaddress

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from app.core.config import settings

from app.approvals.service import ApprovalError, consume_approval
from app.projects.service import ProjectNotFoundError
from app.workspace.schemas import (
    WorkspaceDirectoryCreateRequest,
    WorkspaceDirectoryResponse,
    WorkspaceFileContent,
    WorkspaceFileDeleteRequest,
    WorkspaceFileDeleteResponse,
    WorkspaceFileDiffResponse,
    WorkspaceFileRenameRequest,
    WorkspaceFileRenameResponse,
    WorkspaceFileWriteRequest,
    WorkspaceFileWriteResponse,
    WorkspaceImportRequest,
    WorkspaceImportResponse,
    WorkspaceListing,
    WorkspaceSearchResponse,
)
from app.workspace.service import (
    InvalidWorkspacePathError,
    UnsupportedTextFileError,
    WorkspaceConflictError,
    WorkspaceEntryNotFoundError,
    WorkspaceFileTooLargeError,
    create_workspace_directory,
    delete_workspace_entry,
    diff_workspace_files,
    preview_workspace_file,
    import_workspace_directory,
    list_workspace_entries,
    read_workspace_text_file,
    rename_workspace_entry,
    search_workspace_files,
    write_workspace_text_file,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/files", tags=["workspace"])

PREVIEW_CSP = (
    "sandbox allow-same-origin; default-src 'none'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; form-action 'none'; base-uri 'none'; "
    "frame-ancestors 'self' " + " ".join(settings.cors_origins)
)


def _raise_workspace_http(exc: Exception) -> None:
    if isinstance(exc, ProjectNotFoundError):
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    if isinstance(exc, WorkspaceEntryNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, InvalidWorkspacePathError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, WorkspaceFileTooLargeError):
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if isinstance(exc, UnsupportedTextFileError):
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    if isinstance(exc, WorkspaceConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, ApprovalError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    raise exc


@router.get("", response_model=WorkspaceListing)
async def list_project_files(
    project_id: UUID,
    path: str = Query(default="", max_length=500),
) -> dict:
    try:
        return list_workspace_entries(str(project_id), path)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.get("/content", response_model=WorkspaceFileContent)
async def read_project_file(
    project_id: UUID,
    path: str = Query(..., min_length=1, max_length=500),
) -> dict:
    try:
        return read_workspace_text_file(str(project_id), path)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        UnsupportedTextFileError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.put("/content", response_model=WorkspaceFileWriteResponse)
async def write_project_file(
    project_id: UUID,
    payload: WorkspaceFileWriteRequest,
) -> dict:
    try:
        return write_workspace_text_file(
            str(project_id),
            payload.path,
            payload.content,
            payload.expected_sha256,
        )
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        WorkspaceConflictError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.get("/search", response_model=WorkspaceSearchResponse)
async def search_project_files(
    project_id: UUID,
    q: str = Query(..., min_length=2, max_length=120),
) -> dict:
    try:
        return search_workspace_files(str(project_id), q)
    except (ProjectNotFoundError, InvalidWorkspacePathError, ValueError) as exc:
        _raise_workspace_http(exc if not isinstance(exc, ValueError) else InvalidWorkspacePathError(str(exc)))
    raise AssertionError("unreachable")


@router.get("/diff", response_model=WorkspaceFileDiffResponse)
async def diff_project_files(
    project_id: UUID,
    from_path: str = Query(..., min_length=1, max_length=500),
    to_path: str = Query(..., min_length=1, max_length=500),
) -> dict:
    try:
        return diff_workspace_files(str(project_id), from_path, to_path)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        UnsupportedTextFileError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.post("/directory", response_model=WorkspaceDirectoryResponse, status_code=201)
async def create_project_directory(
    project_id: UUID,
    payload: WorkspaceDirectoryCreateRequest,
) -> dict:
    try:
        return create_workspace_directory(str(project_id), payload.path)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceConflictError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.post("/import", response_model=WorkspaceImportResponse)
async def import_project_files(
    project_id: UUID,
    payload: WorkspaceImportRequest,
    request: Request,
) -> dict:
    peer = request.client.host if request.client else ""
    try:
        is_loopback = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise HTTPException(status_code=403, detail="Workspace import is available only to the local runtime client.")
    try:
        return import_workspace_directory(str(project_id), payload.source_path)
    except (
        ProjectNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.get("/preview/{file_path:path}")
async def preview_project_file(project_id: UUID, file_path: str) -> Response:
    try:
        result = preview_workspace_file(str(project_id), file_path)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        UnsupportedTextFileError,
    ) as exc:
        _raise_workspace_http(exc)
    headers = {}
    if result["is_document"]:
        headers["Content-Security-Policy"] = PREVIEW_CSP
    return Response(content=result["content"], media_type=result["content_type"], headers=headers)


@router.post("/delete", response_model=WorkspaceFileDeleteResponse)
async def delete_project_file(
    project_id: UUID,
    payload: WorkspaceFileDeleteRequest,
) -> dict:
    project_key = str(project_id)
    try:
        consume_approval(
            payload.approval_id,
            "file_delete",
            project_key,
            {"path": payload.path, "expected_sha256": payload.expected_sha256.lower()},
        )
        return delete_workspace_entry(project_key, payload.path, payload.expected_sha256)
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        WorkspaceConflictError,
        ApprovalError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")


@router.post("/rename", response_model=WorkspaceFileRenameResponse)
async def rename_project_file(
    project_id: UUID,
    payload: WorkspaceFileRenameRequest,
) -> dict:
    project_key = str(project_id)
    try:
        consume_approval(
            payload.approval_id,
            "file_rename",
            project_key,
            {
                "from_path": payload.from_path,
                "to_path": payload.to_path,
                "expected_sha256": payload.expected_sha256.lower(),
            },
        )
        return rename_workspace_entry(
            project_key, payload.from_path, payload.to_path, payload.expected_sha256
        )
    except (
        ProjectNotFoundError,
        WorkspaceEntryNotFoundError,
        InvalidWorkspacePathError,
        WorkspaceFileTooLargeError,
        WorkspaceConflictError,
        ApprovalError,
    ) as exc:
        _raise_workspace_http(exc)
    raise AssertionError("unreachable")
