"""Connector approval routes (MVP-4 slices 13 and 14a; ADR 0012 (2) and (3); R-153, R-155, R-156, R-160). Mode ``test``;
synthetic only, but for the one address of ``QMS_LIVE_MAILBOX_FILE`` (R-170). Every route needs a fresh step-up, reads
included. The rules are in ``connectors/service.py``.

For the IT admin, with the account admin role:

- ``GET /api/v1/admin/connectors/{connector}``: every version with its exact configuration, digest, route and state.
- ``POST .../versions``: propose a new version after ``expected_version``, for a position they hold.
- ``POST .../versions/{version}/activate``: use an approval, before its limit; ``.../revoke``: end it.

For approvers, who need no admin role:

- ``GET /api/v1/connections``: what waits for me, each version in full.
- ``POST /api/v1/connections/{connector}/versions/{version}/approve`` and ``/reject``: the holder or a deputy of the
  position whose turn it is, on the exact digest; ``/confirm``, ``/resume`` and ``/revoke``: the holder of the position
  that approved it.

No route connects to anything."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..connectors import service as CS
from ..models import User
from .deps import DB_SESSION, account_admin, step_up_user

router = APIRouter(prefix="/api/v1")


class ProposalIn(BaseModel):
    position_id: StrictInt
    expected_version: StrictInt
    configuration: Any               # checked in the service, whose refusals never repeat a value or an unknown key


class DigestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(max_length=64)


class RejectionIn(DigestIn):
    reason: str = Field(max_length=CS.ST.REASON_LIMIT)


@router.get("/admin/connectors/{connector}")
def overview(connector: str, request: Request, u: User = Depends(account_admin), s: Session = DB_SESSION):
    """``live_offered``: whether a proposal may name mode ``live`` now, for the screen only. It does not say for which
    address: the proposal is compared with it (R-171)."""
    return CS.overview(s, u, connector) | {
        "live_offered": connector == CS.MAIL and request.app.state.live_mailbox is not None}


@router.post("/admin/connectors/{connector}/versions")
def propose(connector: str, body: ProposalIn, request: Request, u: User = Depends(account_admin),
            s: Session = DB_SESSION):
    return CS.read(s, CS.propose(s, u, connector, position_id=body.position_id,
                                 expected_version=body.expected_version, configuration=body.configuration,
                                 live_mailbox=request.app.state.live_mailbox))


@router.post("/admin/connectors/{connector}/versions/{version}/activate")
def activate(connector: str, version: int, body: DigestIn, u: User = Depends(account_admin), s: Session = DB_SESSION):
    return CS.read(s, CS.activate(s, u, connector, version, digest=body.digest))


@router.post("/admin/connectors/{connector}/versions/{version}/revoke")
def revoke(connector: str, version: int, u: User = Depends(account_admin), s: Session = DB_SESSION):
    return CS.read(s, CS.revoke(s, u, connector, version))


@router.get("/connections")
def waiting(u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return CS.waiting(s, u)


@router.post("/connections/{connector}/versions/{version}/approve")
def approve(connector: str, version: int, body: DigestIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return CS.read(s, CS.approve(s, u, connector, version, digest=body.digest))


@router.post("/connections/{connector}/versions/{version}/reject")
def reject(connector: str, version: int, body: RejectionIn, u: User = Depends(step_up_user),
           s: Session = DB_SESSION):
    return CS.read(s, CS.reject(s, u, connector, version, digest=body.digest, reason=body.reason))


@router.post("/connections/{connector}/versions/{version}/confirm")
def confirm(connector: str, version: int, body: DigestIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return CS.read(s, CS.confirm(s, u, connector, version, digest=body.digest))


@router.post("/connections/{connector}/versions/{version}/resume")
def resume(connector: str, version: int, body: DigestIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return CS.read(s, CS.resume(s, u, connector, version, digest=body.digest))


@router.post("/connections/{connector}/versions/{version}/revoke")
def revoke_as_approver(connector: str, version: int, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return CS.read(s, CS.revoke(s, u, connector, version))
