"""Proposal review, preview, rejection, and approved apply API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.proposals.schemas import ProposalApplyRequest
from app.proposals.service import (
    ProposalError,
    ProposalNotFoundError,
    apply_proposal,
    get_proposal,
    list_proposals,
    preview_proposal,
    reject_proposal,
)

router = APIRouter(prefix="/api/v1/proposals", tags=["proposals"])


@router.get("")
async def list_proposal_records(
    project_id: str | None = Query(default=None, max_length=80),
    status: str | None = Query(default=None, max_length=40),
    run_id: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    return list_proposals(project_id, status, run_id, limit)


@router.get("/{proposal_id}")
async def get_proposal_record(proposal_id: str) -> dict[str, Any]:
    try:
        return get_proposal(proposal_id)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Proposal not found.") from exc


@router.get("/{proposal_id}/preview")
async def preview_proposal_changes(proposal_id: str) -> dict[str, Any]:
    try:
        return preview_proposal(proposal_id)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Proposal not found.") from exc
    except ProposalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{proposal_id}/reject")
async def reject_proposal_record(proposal_id: str) -> dict[str, Any]:
    try:
        return reject_proposal(proposal_id)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Proposal not found.") from exc
    except ProposalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{proposal_id}/apply")
async def apply_proposal_record(proposal_id: str, payload: ProposalApplyRequest) -> dict[str, Any]:
    try:
        return apply_proposal(proposal_id, payload.approval_id)
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Proposal not found.") from exc
    except ProposalError as exc:
        message = str(exc)
        status_code = 403 if "approval" in message.lower() else 409
        raise HTTPException(status_code=status_code, detail=message) from exc
