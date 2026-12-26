"""Proposal apply request schema."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProposalApplyRequest(BaseModel):
    approval_id: str = Field(min_length=1, max_length=80)
