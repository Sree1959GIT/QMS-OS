"""The organisation's structure (MVP-4 slice 13b; ADR 0012 (1), OC-2 A; R-154, R-158). The rules are in
``structure/service.py``; the first structure and the topmost position itself are the operator's, on the host.

Every route needs a person with a fresh step-up, reads included (R-41):

- ``GET /api/v1/org/structure`` and ``.../positions/{id}``: an org admin and the holder of the topmost position see
  everything; any other holder sees their own line.
- ``GET .../changes``: every change, for the first two.
- ``POST .../changes`` and ``POST .../holdings/{id}/end``, ``.../powers/{id}/end``: an org admin.
- ``POST .../changes/{id}/approve`` and ``.../reject``: the holder of the topmost position."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..models import User
from ..structure import service as ST
from .deps import DB_SESSION, org_admin, position_holder, structure_reader

router = APIRouter(prefix="/api/v1/org/structure")


class ChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(max_length=32)
    fields: dict[str, Any]                   # checked in the service, by kind


class ApprovalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(max_length=64)
    expected_version: StrictInt              # the version of the structure the approver reviewed


class RejectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(max_length=64)
    reason: str = Field(max_length=ST.REASON_LIMIT)


@router.get("")
def structure(u: User = Depends(structure_reader), s: Session = DB_SESSION):
    return ST.overview(s, u)


@router.get("/positions/{position_id}")
def position(position_id: int, u: User = Depends(structure_reader), s: Session = DB_SESSION):
    return ST.position_detail(s, u, position_id)


@router.get("/changes")
def changes(u: User = Depends(structure_reader), s: Session = DB_SESSION):
    return ST.changes(s, u)


@router.post("/changes")
def propose(body: ChangeIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return ST.change_row(s, ST.propose(s, u, body.kind, body.fields))


@router.post("/changes/{change_id}/approve")
def approve(change_id: int, body: ApprovalIn, u: User = Depends(position_holder), s: Session = DB_SESSION):
    return ST.change_row(s, ST.approve(s, u, change_id, given_digest=body.digest,
                                       expected_version=body.expected_version))


@router.post("/changes/{change_id}/reject")
def reject(change_id: int, body: RejectionIn, u: User = Depends(position_holder), s: Session = DB_SESSION):
    return ST.change_row(s, ST.reject(s, u, change_id, given_digest=body.digest, reason=body.reason))


@router.post("/holdings/{holding_id}/end")
def end_holding(holding_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return ST.position_detail(s, u, ST.end_now(s, u, "holding", holding_id))


@router.post("/powers/{power_id}/end")
def end_power(power_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return ST.position_detail(s, u, ST.end_now(s, u, "power", power_id))
