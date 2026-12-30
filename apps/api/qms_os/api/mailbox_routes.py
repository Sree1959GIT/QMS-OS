"""Mailbox scopes, the owner's half, and grant-governed mail reads (MVP-4 slice 2; ADR 0011 (b); R-127 A, R-142).

- ``GET /api/v1/mailbox-scopes``: the caller's own scopes (any state), so the owner can see a grant to opt into.
- ``POST /api/v1/mailbox-scopes/{id}/opt-in``: the owner's consent, with a fresh step-up.
- ``POST /api/v1/mailbox-scopes/{id}/opt-out``: the owner withdraws (final); narrowing needs no step-up.
- ``GET /api/v1/mailbox-scopes/{id}/messages`` and ``.../messages/{sha256}``: the messages of one active scope of the
  caller's own mailbox, parsed from the stored original after the read is decided. A stored message the parser refuses
  now (it was stored under another version, or Python stops at it) is still listed, marked ``readable: false`` and
  without date, subject and sender; opening it is a 422 (R-165).

A scope that is missing, another person's or not active, and a message the scope does not cover, are the same 404
with no subject, sender or snippet. No route here searches or lists across mailboxes or takes a query. Agents get no
route (they cannot authenticate, R-48); they read through ``services.mailbox`` with the same rule. Signed-in humans
only; mail text decides nothing (R-108, R-129).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..evidence import service as EV
from ..mail import parser as P
from ..models import EvidenceObject, MailboxMessage, User
from ..services import mailbox as MB
from ..services.common import NotFound, RuleViolation
from .deps import DB_SESSION, current_user, step_up_user

router = APIRouter(prefix="/api/v1/mailbox-scopes")


def _store(request: Request):
    store = request.app.state.evidence_store
    if store is None:
        raise NotFound(MB.NOT_FOUND)
    return store


def read_stored(data: bytes) -> P.ParsedMail | None:
    """The parsed form of a stored original, or None if the parser refuses it now: one such message must not take the
    others away from their owner. Called only after the read is decided."""
    try:
        return P.parse(data)
    except P.MailRefused:
        return None


def message_row(m: MailboxMessage, obj: EvidenceObject, parsed: P.ParsedMail | None) -> dict:
    return {"sha256": obj.sha256, "folder": m.folder, "filed_at": m.filed_at, "classification": obj.classification,
            "readable": parsed is not None,
            "date": parsed.date if parsed else None, "subject": parsed.subject if parsed else None,
            "sender": parsed.sender.address if parsed else None}


@router.get("")
def my_scopes(u: User = Depends(current_user), s: Session = DB_SESSION):
    return MB.own_scopes(s, u)


@router.post("/{scope_id}/opt-in")
def opt_in(scope_id: int, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return MB.scope_row(MB.opt_in(s, u, scope_id))


@router.post("/{scope_id}/opt-out")
def opt_out(scope_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MB.scope_row(MB.opt_out(s, u, scope_id))


@router.get("/{scope_id}/messages")
def scope_messages(scope_id: int, request: Request, u: User = Depends(current_user), s: Session = DB_SESSION):
    store = _store(request)
    out = []
    for m, obj in MB.messages_in_scope(s, u, scope_id):
        _, data = EV.read_content(s, store, u, obj.sha256)        # the evidence rule again: the same scope check
        out.append(message_row(m, obj, read_stored(data)))
    return out


@router.get("/{scope_id}/messages/{sha256}")
def scope_message(scope_id: int, sha256: str, request: Request, u: User = Depends(current_user),
                  s: Session = DB_SESSION):
    store = _store(request)
    m, obj = MB.message_in_scope(s, u, scope_id, sha256)
    _, data = EV.read_content(s, store, u, obj.sha256)
    parsed = read_stored(data)
    if parsed is None:
        raise RuleViolation("this stored message is not readable: the mail parser refuses it; its original is "
                            "unchanged")
    return {"scope_id": scope_id, "sha256": obj.sha256, "folder": m.folder, "classification": obj.classification,
            "parsed_digest": parsed.digest, "message": parsed.as_dict()}
