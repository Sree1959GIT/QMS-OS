"""Proposals drawn from mail (MVP-4 slice 4; ADR 0011 (d), cases M4 to M6; R-129 A, R-144). Mode ``test``.

The rules ``mail-facts/1`` (``qms_os/mail/facts.py``, deterministic, no model) propose an owner, a due date, a
commitment or a complaint indicator from the new (unquoted) text of a stored mail original, each citing the original
and a character span of its parsed text. A proposal is a record and nothing more:
- **Derived once, in the sync.** ``derive`` runs in the mail sync's page transaction (``services/mail_sync.py``) for
  every message revision the page stores, so the proposals commit with their message or not at all. One set per
  (mailbox, original, rules): a message delivered twice, a replayed cursor, a full listing after an expired cursor, a
  second revision with the same bytes or a restarted server finds the set already there and adds nothing, and a
  unique constraint stands behind the check (the exit's "one set of proposals", ADR 0011).
- **Read through the scope.** Only a reader of the message reads its proposals: the owner of an active scope
  covering the message's mailbox and folder, or an agent of the owner within its ceiling (service only, R-48); the
  rule is ``services.mailbox.covered``, and every other read is the same 404 as a missing proposal, with no
  kind, value or quote.
- **Decided by the owner, once.** Only the mailbox owner, a signed-in human, accepts or discards a proposal (an
  agent never does); the decision is final, recorded with who and when, audited (``mail.proposal.accepted`` or
  ``mail.proposal.discarded``, with the kind only), and nothing is deleted (D-14). A second decision is refused.
- **Nothing more.** Accepting a proposal changes the proposal's status and nothing else: no grant, scope, approval,
  revision, skill, workflow, draft, notification, agent or route. Mail text never reaches anything that grants,
  approves, releases, signs, sends or routes (R-108, R-129); this module imports nothing that could (test).
"""
from __future__ import annotations

from sqlalchemy import ColumnElement, select, true, update
from sqlalchemy.orm import Session

from ..mail import facts as FX
from ..mail.parser import ParsedMail
from ..models import EvidenceObject, MailboxMessage, MailProposal, User
from ..timeutil import utcnow
from . import mailbox as MB
from .common import NotFound, RuleViolation, log

NOT_FOUND = "proposal not found"
STATUSES = ("proposed", "accepted", "discarded")
DECISIONS = {"accept": "accepted", "discard": "discarded"}
VALUE_MAX = 300                        # the column's width; a longer value is not proposed (never cut)


def derive(s: Session, mailbox_ref: str, parsed: ParsedMail, batch_id: int) -> int:
    """Write the proposals of one stored original filed in ``mailbox_ref``, once; returns how many were written (0
    when the set already exists). Called by the mail sync inside its page transaction only."""
    sha = parsed.original_sha256
    if s.scalar(select(MailProposal.id).where(MailProposal.mailbox_ref == mailbox_ref, MailProposal.sha256 == sha,
                                              MailProposal.rules == FX.RULES).limit(1)) is not None:
        return 0
    written = 0
    for f in FX.extract(parsed):
        if len(f.value) > VALUE_MAX:
            continue
        s.add(MailProposal(mailbox_ref=mailbox_ref, sha256=sha, batch_id=batch_id, rules=FX.RULES,
                           parser=parsed.parser, kind=f.kind, span_start=f.start, span_end=f.end, value=f.value,
                           status="proposed", created_at=utcnow()))
        written += 1
    s.flush()
    return written


def row(p: MailProposal) -> dict:
    """A proposal without its quote: kind, value, span, rules and decision. What a decision route returns."""
    return {"id": p.id, "sha256": p.sha256, "rules": p.rules, "parser": p.parser, "kind": p.kind,
            "span": [p.span_start, p.span_end], "value": p.value, "status": p.status,
            "decided_by_id": p.decided_by_id, "decided_at": p.decided_at, "created_at": p.created_at}


Found = tuple[MailProposal, MailboxMessage, EvidenceObject]


def _found(s: Session, reader: MB.Reader, scope_id, narrow: ColumnElement[bool], limit: int) -> list[Found]:
    """The newest proposals that ``narrow`` leaves of those the reader may read through this scope, each once, with
    its message. A message filed in several covered folders is shown in the one it was filed in last."""
    scope = MB.readable_scope(s, reader, scope_id)
    covered = MB.covered(s, reader, scope_id)
    found = list(s.scalars(
        select(MailProposal)
        .where(MailProposal.mailbox_ref == scope.mailbox_ref, narrow,
               MailProposal.sha256.in_(covered.with_only_columns(MailboxMessage.sha256)))
        .order_by(MailProposal.id.desc()).limit(limit)))
    filed = {m.sha256: (m, obj) for m, obj in s.execute(
        covered.where(MailboxMessage.sha256.in_({p.sha256 for p in found})).order_by(MailboxMessage.id))}
    return [(p, *filed[p.sha256]) for p in found]


def proposals_in_scope(s: Session, reader: MB.Reader, scope_id, before: int | None = None) -> list[Found]:
    """The newest proposals of the messages one active scope covers that the reader may read (slice 2's rule), only
    those with an id below ``before`` if it is given: one page and, if there are more, one further row (R-172)."""
    return _found(s, reader, scope_id, true() if before is None else MailProposal.id < before, MB.PAGE_SIZE + 1)


def proposal_in_scope(s: Session, reader: MB.Reader, scope_id, proposal_id) -> Found:
    """One proposal the reader may read through this scope with its message, looked up alone; or the same 404 whether
    it is missing or not readable. The scope is decided first, whatever the id is."""
    MB.readable_scope(s, reader, scope_id)
    if isinstance(proposal_id, int) and not isinstance(proposal_id, bool) and 1 <= proposal_id <= MB.MAX_ID:
        for found in _found(s, reader, scope_id, MailProposal.id == proposal_id, 1):
            return found
    raise NotFound(NOT_FOUND)


def decide(s: Session, owner, scope_id, proposal_id, decision: str) -> MailProposal:
    """The mailbox owner accepts or discards one proposal, once. Changes the proposal's status and nothing else."""
    if decision not in DECISIONS:
        raise RuleViolation("a decision is accept or discard")
    if not isinstance(owner, User):                     # an agent never decides; nobody else reads the proposal
        raise NotFound(MB.NOT_FOUND)
    p, _, _ = proposal_in_scope(s, owner, scope_id, proposal_id)
    status = DECISIONS[decision]
    done = s.execute(update(MailProposal)
                     .where(MailProposal.id == p.id, MailProposal.status == "proposed")
                     .values(status=status, decided_by_id=owner.id, decided_at=utcnow())
                     .execution_options(synchronize_session=False))
    if done.rowcount != 1:  # type: ignore[attr-defined]
        raise RuleViolation("the proposal has already been decided; a decision is final")
    log(s, owner, f"mail.proposal.{status}", "mail_proposal", p.id, kind=p.kind)
    decided = s.scalar(select(MailProposal).where(MailProposal.id == p.id)
                       .execution_options(populate_existing=True))
    assert decided is not None
    return decided
