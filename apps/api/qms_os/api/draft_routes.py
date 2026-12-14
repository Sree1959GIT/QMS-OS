"""External message draft routes (MVP-4 slice 7; ADR 0011 (k); R-136 A, R-147). Mode ``test``; synthetic only.

- ``POST /api/v1/message-drafts``: the signed-in person writes a draft of a message they would send.
- ``GET /api/v1/message-drafts``, ``GET /api/v1/message-drafts/{id}`` and ``GET /api/v1/message-drafts/{id}/actions``:
  the caller's own drafts, each with its version, its digest and its outbox row once approved; anyone else's draft is
  the 404 of a missing one, and the list leaves it out with no count (R-44).
- ``POST /api/v1/message-drafts/{id}/revise``: the person replaces the message (a signed-in person, as writing it).
- ``POST /api/v1/message-drafts/{id}/approve`` and ``.../discard``: the person, with a fresh step-up
  (``step_up_user``), approves or discards the exact draft they read (its ``digest`` and ``expected_version``).

Agents and channel principals are refused on every route before the service is reached (R-48); an agent writes a draft
only through the service (``drafts/service.py``). No route delivers, deletes or takes a query: delivery is
``drafts/outbox.py``, a service call with the ``simulated`` sender only.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..drafts import service as DS
from ..models import User
from .deps import DB_SESSION, current_user, step_up_user

router = APIRouter(prefix="/api/v1")
PATH = "/message-drafts"


class DraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipients: list[str] = Field(max_length=DS.MAX_RECIPIENTS)
    subject: str = Field(max_length=DS.SUBJECT_LIMIT)
    body: str = Field(max_length=DS.BODY_LIMIT)
    attachments: list[str] = Field(default_factory=list, max_length=DS.MAX_ATTACHMENTS)
    in_reply_to: str | None = Field(default=None, max_length=64)


class ReviseIn(DraftIn):
    expected_version: StrictInt                      # a bool, text or float is not a version
    digest: str = Field(min_length=64, max_length=64)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt                      # a bool, text or float is not a version
    digest: str = Field(min_length=64, max_length=64)


def _message(body: DraftIn) -> dict:
    return {"recipients": body.recipients, "subject": body.subject, "body": body.body,
            "attachments": body.attachments, "in_reply_to": body.in_reply_to}


@router.post(PATH)
def create_draft(body: DraftIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    return DS.row(s, DS.create(s, u, **_message(body)))


@router.get(PATH)
def list_drafts(u: User = Depends(current_user), s: Session = DB_SESSION):
    return [DS.row(s, d) for d in DS.readable(s, u)]


@router.get(PATH + "/{draft_id}")
def get_draft(draft_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return DS.row(s, DS.require(s, u, draft_id))


@router.get(PATH + "/{draft_id}/actions")
def draft_actions(draft_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return [DS.action_row(a) for a in DS.actions_of(s, DS.require(s, u, draft_id))]


@router.post(PATH + "/{draft_id}/revise")
def revise_draft(draft_id: int, body: ReviseIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    d = DS.revise(s, u, draft_id, expected_version=body.expected_version, digest=body.digest, **_message(body))
    return DS.row(s, d)


@router.post(PATH + "/{draft_id}/approve")
def approve_draft(draft_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return DS.row(s, DS.approve(s, u, draft_id, expected_version=body.expected_version, digest=body.digest))


@router.post(PATH + "/{draft_id}/discard")
def discard_draft(draft_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return DS.row(s, DS.discard(s, u, draft_id, expected_version=body.expected_version, digest=body.digest))
