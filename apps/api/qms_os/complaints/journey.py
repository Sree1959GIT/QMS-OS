"""The complaint journey's two joins (MVP-4 slice 11; ADR 0011 cases M8 and M9; R-135 A, R-136 A, R-128 A, R-151).
Mode ``test``; synthetic people, records and fixture mail only.

The journey runs on the services of the earlier slices, each with its own rules and checks: the mail sync and its
proposals (slices 3 and 4), the complaint and CAPA transitions (slice 6), the message drafts, their review and the
outbox (slice 7). This module only joins them, and decides nothing about access itself:

- ``accept_into_complaint``: the mailbox owner accepts one ``complaint`` proposal **into** a complaint record, in one
  transaction: the proposal's own decision (``mail_proposals.decide``: the owner only, once, final) and the complaint's
  own registration (``service.register``: a signed-in person, evidence they can read), which keeps the mail message as
  its evidence and the proposal as its source. The person writes the summary and the detail; no mail text is copied.
  Nothing else creates a complaint from mail: not the sync, not the rules, not the plain accept route (R-144), not an
  agent.
- ``draft_reply``: a person, or their agent (service only, as R-147), writes the reply to a complaint the person can
  read, as an ordinary message draft (``drafts.service.create``) that answers a mail message the complaint rests on,
  and links it to the complaint. The draft stays a ``draft`` until the person approves its exact digest with a fresh
  step-up (R-147); no transition of the complaint or its CAPA moves it.

A refusal anywhere leaves nothing: the caller rolls back, as with every service here.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..drafts import service as DS
from ..models import AgentProfile, Complaint, ComplaintReply, MessageDraft, User
from ..services import mail_proposals as PR
from ..services.common import RuleViolation
from . import service as CS

NOT_A_COMPLAINT = "only a complaint proposal can be accepted into a complaint"
NOT_ITS_MAIL = "in_reply_to must be the SHA-256 of a mail message this complaint rests on"


def accept_into_complaint(s: Session, owner, *, scope_id, proposal_id, summary, detail) -> Complaint:
    """The mailbox owner accepts one complaint proposal into a new complaint (see the module docstring)."""
    p = PR.decide(s, owner, scope_id, proposal_id, "accept")
    if p.kind != "complaint":
        raise RuleViolation(NOT_A_COMPLAINT)
    message = next(m for q, m, _ in PR.proposals_in_scope(s, owner, scope_id) if q.id == p.id)
    return CS.register(s, owner, summary=summary, detail=detail, mail_proposal_id=p.id,
                       evidence=[{"kind": "mail_message", "ref_id": message.id}])


def draft_reply(s: Session, author, complaint_id, *, recipients, subject, body, attachments,
                in_reply_to) -> MessageDraft:
    """The person, or their agent, drafts the reply to a complaint (see the module docstring)."""
    person: User = s.get_one(User, author.person_id) if isinstance(author, AgentProfile) else author
    c = CS.require(s, person, CS.COMPLAINT.name, complaint_id)
    if in_reply_to not in {e["sha256"] for e in CS.evidence_links(s, c) if e["kind"] == "mail_message"}:
        raise RuleViolation(NOT_ITS_MAIL)
    d = DS.create(s, author, recipients=recipients, subject=subject, body=body, attachments=attachments,
                  in_reply_to=in_reply_to)
    s.add(ComplaintReply(complaint_id=c.id, draft_id=d.id))
    s.flush()
    DS._audit(s, DS._author(s, author), "message_draft.linked", d.id, complaint_id=c.id)
    return d
