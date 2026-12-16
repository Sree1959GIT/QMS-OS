"""Review of hand-edited vault notes (MVP-4 slice 9; ADR 0011 (h); R-133 A, R-149). Mode ``test``; synthetic.

- ``GET /api/v1/vault/proposals`` and ``.../{proposal_id}``: the proposals the caller may read (the vault's person and
  the document's qualified approvers, while they may read the revision; anyone else gets the 404 of a missing one).
- ``POST .../{proposal_id}/approve`` and ``.../reject``: a qualified approver other than the vault's person, with a
  fresh step-up, decides the exact proposal (its ``digest``).

There is no route to export, to read a vault or to write a note: the export is the operator's command
(``python -m qms_os.vault``), and agents are refused here as on every route (R-48).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..models import User
from ..vault import service as V
from .deps import DB_SESSION, current_user, step_up_user

router = APIRouter(prefix="/api/v1/vault/proposals")


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(min_length=64, max_length=64)


@router.get("")
def list_proposals(u: User = Depends(current_user), s: Session = DB_SESSION):
    return [V.proposal_row(p) for p in V.proposals(s, u)]


@router.get("/{proposal_id}")
def get_proposal(proposal_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return V.proposal_row(V.require_proposal(s, u, proposal_id))


@router.post("/{proposal_id}/approve")
def approve_proposal(proposal_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return V.proposal_row(V.approve(s, u, proposal_id, digest=body.digest))


@router.post("/{proposal_id}/reject")
def reject_proposal(proposal_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return V.proposal_row(V.reject(s, u, proposal_id, digest=body.digest))
