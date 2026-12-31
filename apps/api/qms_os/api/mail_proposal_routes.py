"""Mail proposal routes (MVP-4 slice 4; ADR 0011 (d); R-129 A, R-144). Mode ``test``.

- ``GET /api/v1/mailbox-scopes/{id}/proposals``: the proposals of the messages one active scope of the caller's own
  mailbox covers, each with the quote of its span rebuilt from the stored original after the read is decided. If the
  parser refuses that original now, its proposals have no quote and are marked ``readable: false`` (R-165). The list
  comes in pages, and only the mails of the page are read (R-172, ``mailbox_routes.mail_page``).
- ``POST /api/v1/mailbox-scopes/{id}/proposals/{proposal_id}/accept`` and ``.../discard``: the owner's decision,
  once and final; it changes the proposal's status and nothing else (``services/mail_proposals.py``).

A scope that is missing, another person's or not active is the same 404 as in slice 2 (R-142), and a proposal the
caller may not read is the same 404 as a missing one. The only query parameter is the list's ``before``. Signed-in
humans only; agents get no route (R-48). Accepting or discarding is a decision, so it needs a fresh step-up as every
decision route does (R-3's reviewed decision segments, ``tests/test_auth_routes.py``; R-144); CSRF as every unsafe
route. Mail text decides nothing (R-108, R-129).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..evidence import service as EV
from ..models import User
from ..services import mail_proposals as PR
from ..services import mailbox as MB
from ..services.common import NotFound
from . import mailbox_routes as MR
from .deps import DB_SESSION, current_user, step_up_user
from .mailbox_routes import read_stored

router = APIRouter(prefix="/api/v1/mailbox-scopes")


@router.get("/{scope_id}/proposals")
def scope_proposals(scope_id: int, request: Request, before: MR.Before = None, u: User = Depends(current_user),
                    s: Session = DB_SESSION):
    found = PR.proposals_in_scope(s, u, scope_id, before)
    store = request.app.state.evidence_store
    if found and store is None:
        raise NotFound(MB.NOT_FOUND)
    started = MR.clock()
    texts: dict[str, str | None] = {}                              # None: the original is not readable any more
    out: list[dict] = []
    for p, m, obj in found[:MB.PAGE_SIZE]:
        if obj.sha256 not in texts:
            if MR.time_is_up(started, out):
                break
            _, data = EV.read_content(s, store, u, obj.sha256)     # the evidence rule again: the same scope check
            parsed = read_stored(data)
            texts[obj.sha256] = None if parsed is None else parsed.text if parsed.parser == p.parser else ""
        text = texts[obj.sha256]
        quote = text[p.span_start:p.span_end] if text is not None and p.span_end <= len(text) else None
        out.append({**PR.row(p), "folder": m.folder, "readable": text is not None, "quote": quote})
    return MR.mail_page(out, found)


@router.post("/{scope_id}/proposals/{proposal_id}/accept")
def accept(scope_id: int, proposal_id: int, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return PR.row(PR.decide(s, u, scope_id, proposal_id, "accept"))


@router.post("/{scope_id}/proposals/{proposal_id}/discard")
def discard(scope_id: int, proposal_id: int, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return PR.row(PR.decide(s, u, scope_id, proposal_id, "discard"))
