"""Complaint journey routes (MVP-4 slice 11; ADR 0011 cases M8 and M9; R-135 A, R-136 A, R-151). Mode ``test``;
synthetic only.

- ``POST /api/v1/complaints/from-mail-proposal``: the mailbox owner accepts one complaint proposal, named by its scope
  and id, into a new complaint with the summary and detail they write.
- ``POST /api/v1/complaints/{id}/reply-drafts``: the signed-in person drafts the reply to a complaint they can read; it
  is then one of their message drafts (``draft_routes.py``), where they revise, approve or discard it.

Both need a signed-in person with a fresh step-up, as every complaint write does (R-146); agents and channel principals
are refused before the service is reached (R-48). The rules are those of the services ``complaints/journey.py`` joins.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..complaints import journey as J
from ..complaints import service as CS
from ..drafts import service as DS
from ..models import User
from .deps import DB_SESSION, step_up_user, today

router = APIRouter(prefix="/api/v1/complaints")


class FromMailProposalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_id: StrictInt
    proposal_id: StrictInt
    summary: str = Field(max_length=CS.SUMMARY_LIMIT)
    detail: str = Field(max_length=CS.DETAIL_LIMIT)


class ReplyDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipients: list[str] = Field(max_length=DS.MAX_RECIPIENTS)
    subject: str = Field(max_length=DS.SUBJECT_LIMIT)
    body: str = Field(max_length=DS.BODY_LIMIT)
    attachments: list[str] = Field(default_factory=list, max_length=DS.MAX_ATTACHMENTS)
    in_reply_to: str = Field(max_length=64)


@router.post("/from-mail-proposal")
def complaint_from_mail_proposal(body: FromMailProposalIn, u: User = Depends(step_up_user), s: Session = DB_SESSION,
                                 d: date = Depends(today)):
    c = J.accept_into_complaint(s, u, **body.model_dump())
    return CS.row(s, "complaint", c, d)


@router.post("/{item_id}/reply-drafts")
def draft_complaint_reply(item_id: int, body: ReplyDraftIn, u: User = Depends(step_up_user),
                          s: Session = DB_SESSION):
    return DS.row(s, J.draft_reply(s, u, item_id, **body.model_dump()))
