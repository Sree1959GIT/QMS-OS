"""Mail sync routes (MVP-4 slice 3; ADR 0011 (c); R-128 A, R-143). Mode ``simulated``, or ``test`` with the Gmail
adapter against a local fake (slice 14b; R-161); the body names the mode.

- ``POST /api/v1/mailbox-scopes/{id}/sync``: the owner of an active scope syncs its mailbox from the mail provider in
  use; page by page, each page committed with its cursor (``services/mail_sync.py``). Counts only in the body.
- ``GET /api/v1/mailbox-scopes/{id}/sync``: the owner's view of that scope's sync: the provider's state, whether a
  cursor is held, the committed batches' counts.
- ``GET /api/v1/mail-sync/status``: the mail provider's degraded state for any signed-in human; providers and states
  only, nothing of any mailbox (as the voice channel's status, R-119).

A scope that is missing, another person's or not active is the same 404 as in slice 2 (R-142). Signed-in humans
only; agents get no route (R-48). The sync widens nothing the scope's grant and opt-in did not already allow, so it
needs no step-up (R-143). Mail text decides nothing (R-108, R-129).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..models import User
from ..services import mail_sync as MS
from .deps import DB_SESSION, current_user

router = APIRouter(prefix="/api/v1/mailbox-scopes")
status_router = APIRouter(prefix="/api/v1/mail-sync")


@router.post("/{scope_id}/sync")
def sync(scope_id: int, request: Request, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.sync(s, request.app.state.evidence_store, request.app.state.mail, u, scope_id)


@router.get("/{scope_id}/sync")
def sync_state(scope_id: int, request: Request, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.scope_status(s, request.app.state.mail, request.app.state.evidence_store, u, scope_id)


@status_router.get("/status")
def provider_status(request: Request, _: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.provider_status(s, request.app.state.mail, request.app.state.evidence_store)
