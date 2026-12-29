"""Approval request and decision API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.approvals.schemas import ApprovalCreate, ApprovalDecision
from app.approvals.service import (
    APPROVAL_KINDS,
    ApprovalError,
    create_approval,
    decide_approval,
    get_approval,
    list_approvals,
)

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])


@router.get("/kinds")
async def approval_kinds() -> dict[str, str]:
    return APPROVAL_KINDS


@router.get("")
async def list_approval_records(
    status: str | None = Query(default=None, pattern=r"^(pending|approved|denied|consumed)$"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return list_approvals(status, limit)


@router.post("", status_code=201)
async def create_approval_request(payload: ApprovalCreate) -> dict[str, Any]:
    try:
        return create_approval(payload.kind, payload.subject_id, payload.payload, payload.reason)
    except ApprovalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{approval_id}")
async def get_approval_record(approval_id: str) -> dict[str, Any]:
    approval = get_approval(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    return approval


@router.post("/{approval_id}/decision")
async def decide_approval_request(approval_id: str, payload: ApprovalDecision) -> dict[str, Any]:
    try:
        return decide_approval(approval_id, payload.approved, payload.note)
    except ApprovalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
