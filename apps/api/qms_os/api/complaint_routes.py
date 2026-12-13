"""Complaint and CAPA routes (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146). Mode ``test``; synthetic only.

- ``POST /api/v1/complaints``: register a complaint with its evidence links.
- ``GET /api/v1/complaints``, ``GET /api/v1/complaints/{id}``, ``GET /api/v1/complaints/{id}/transitions`` and the
  same three under ``/api/v1/capas``: the records the caller may read (``complaints/service.py``), each with its
  version, digest and ``overdue`` flag; a record the caller may not read is the 404 of a missing one, and the lists
  leave it out with no count (R-44).
- ``POST /api/v1/complaints/{id}/{action}`` and ``POST /api/v1/capas/{id}/{action}``, one route per action of
  ``complaints/states.py`` (``check-evidence`` and ``raise-capa`` with a hyphen): the body carries the
  ``expected_version`` and ``digest`` of the record as read, and the action's own fields.

Every write needs a signed-in person with a fresh step-up (``step_up_user``; agents and channel principals are
refused before the service is reached, R-48), and CSRF as every unsafe route. No route deletes, and no route takes a
query.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..complaints import service as CS
from ..complaints import states as ST
from ..models import User
from .deps import DB_SESSION, current_user, step_up_user, today

router = APIRouter(prefix="/api/v1")
PATHS = {"complaint": "complaints", "capa": "capas"}


class EvidenceLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(max_length=24)
    ref_id: int


class ComplaintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(max_length=CS.SUMMARY_LIMIT)
    detail: str = Field(max_length=CS.DETAIL_LIMIT)
    evidence: list[EvidenceLinkIn] = Field(max_length=CS.MAX_EVIDENCE)


class TransitionIn(BaseModel):
    """What every transition carries; the service accepts only the fields of the action (``CS.FIELDS``)."""
    model_config = ConfigDict(extra="forbid")
    expected_version: int
    digest: str = Field(min_length=64, max_length=64)
    owner_id: int | None = None
    proposal: str | None = Field(default=None, max_length=CS.PROPOSAL_LIMIT)
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=CS.NOTE_LIMIT)
    summary: str | None = Field(default=None, max_length=CS.SUMMARY_LIMIT)
    detail: str | None = Field(default=None, max_length=CS.DETAIL_LIMIT)


@router.post("/complaints")
def register_complaint(body: ComplaintIn, u: User = Depends(step_up_user), s: Session = DB_SESSION,
                       d: date = Depends(today)):
    c = CS.register(s, u, summary=body.summary, detail=body.detail,
                    evidence=[e.model_dump() for e in body.evidence])
    return CS.row(s, "complaint", c, d)


def _reads(kind: str) -> None:
    path = PATHS[kind]

    def listed(u: User = Depends(current_user), s: Session = DB_SESSION, d: date = Depends(today)):
        return [CS.row(s, kind, i, d) for i in CS.readable(s, u, kind)]

    def one(item_id: int, u: User = Depends(current_user), s: Session = DB_SESSION, d: date = Depends(today)):
        return CS.row(s, kind, CS.require(s, u, kind, item_id), d)

    def transitions(item_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
        return [CS.transition_row(t) for t in CS.transitions_of(s, kind, CS.require(s, u, kind, item_id))]

    for fn, suffix in ((listed, ""), (one, "/{item_id}"), (transitions, "/{item_id}/transitions")):
        fn.__name__ = f"{kind}_{fn.__name__}"
        router.get(f"/{path}{suffix}")(fn)


def _write(kind: str, action: str) -> None:
    def act(item_id: int, body: TransitionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION,
            d: date = Depends(today)):
        fields = body.model_dump(exclude_none=True, exclude={"expected_version", "digest"})
        item = CS.transition(s, u, kind, item_id, action, expected_version=body.expected_version,
                             digest=body.digest, today=d, fields=fields)
        return CS.row(s, kind, item, d)

    act.__name__ = f"{kind}_{action}"
    router.post(f"/{PATHS[kind]}/{{item_id}}/{action.replace('_', '-')}")(act)


for _kind, _actions in (("complaint", ST.COMPLAINT_ACTIONS), ("capa", ST.CAPA_ACTIONS)):
    _reads(_kind)
    for _action in _actions:
        _write(_kind, _action)
