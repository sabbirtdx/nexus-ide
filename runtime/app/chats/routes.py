"""Chat, streaming response, and cancellation API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.chats.schemas import ChatCreate, ChatTitleUpdate, MessageCreate
from app.chats.service import (
    ChatInputError,
    ChatNotFoundError,
    ChatProviderError,
    cancel_chat_streams,
    create_chat,
    delete_chat,
    get_chat,
    list_chats,
    provider_error_status,
    send_message,
    stream_message,
    update_chat_title,
)
from app.projects.service import ProjectNotFoundError

router = APIRouter(prefix="/api/v1/chats", tags=["chats"])


@router.get("")
async def list_chat_records(
    project_id: str | None = Query(default=None, max_length=80),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict[str, Any]]:
    return list_chats(project_id, q, limit)


@router.post("", status_code=201)
async def create_chat_record(payload: ChatCreate) -> dict[str, Any]:
    try:
        return create_chat(payload.project_id, payload.title)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ChatInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{chat_id}")
async def get_chat_record(chat_id: str) -> dict[str, Any]:
    try:
        return get_chat(chat_id)
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc


@router.patch("/{chat_id}")
async def update_chat_record(chat_id: str, payload: ChatTitleUpdate) -> dict[str, Any]:
    try:
        return update_chat_title(chat_id, payload.title)
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc
    except ChatInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{chat_id}")
async def delete_chat_record(chat_id: str) -> dict[str, bool]:
    return {"deleted": delete_chat(chat_id)}


@router.post("/{chat_id}/messages")
async def send_chat_message(chat_id: str, payload: MessageCreate) -> dict[str, Any]:
    try:
        return await send_message(
            chat_id, payload.content, provider_id=payload.provider_id, model=payload.model, mode=payload.mode, approval_id=payload.approval_id
        )
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc
    except ChatInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ChatProviderError as exc:
        raise HTTPException(
            status_code=provider_error_status(exc.provider_error),
            detail=exc.provider_error.message,
        ) from exc


@router.post("/{chat_id}/messages/stream")
async def stream_chat_message(chat_id: str, payload: MessageCreate) -> StreamingResponse:
    try:
        get_chat(chat_id)
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc
    if not payload.content.strip():
        raise HTTPException(status_code=400, detail="Message content cannot be empty.")
    generator = stream_message(
        chat_id, payload.content, provider_id=payload.provider_id, model=payload.model, mode=payload.mode, approval_id=payload.approval_id
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{chat_id}/cancel")
async def cancel_chat_generation(chat_id: str) -> dict[str, Any]:
    try:
        get_chat(chat_id)
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Chat not found.") from exc
    cancelled = cancel_chat_streams(chat_id)
    return {"cancelled": cancelled}
