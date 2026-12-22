"""Connector approval routes (MVP-4 slice 13; ADR 0011 (e); R-130 A, R-153). Mode ``test``; synthetic only.

Every route needs an account admin with a fresh step-up (``account_admin``), reads included, as every ``/admin`` route.

- ``GET /api/v1/admin/connectors/{connector}``: the connector's versions, each with its exact configuration, digest and
  status, the latest version and the approved one.
- ``POST /api/v1/admin/connectors/{connector}/versions``: propose a new version after ``expected_version``.
- ``POST /api/v1/admin/connectors/{connector}/versions/{version}/approve``: a different account admin approves the
  exact ``digest`` they read.
- ``POST /api/v1/admin/connectors/{connector}/versions/{version}/revoke``: any one account admin ends the approval.

The rules are in ``connectors/service.py``. No route activates or connects to anything."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from ..connectors import service as CS
from ..models import User
from .deps import DB_SESSION, account_admin

router = APIRouter(prefix="/api/v1")


class ProposalIn(BaseModel):
    expected_version: StrictInt
    configuration: Any               # checked in the service, whose refusals never repeat a value or an unknown key


class ApprovalIn(BaseModel):
    digest: str = Field(max_length=64)


@router.get("/admin/connectors/{connector}")
def overview(connector: str, u: User = Depends(account_admin), s: Session = DB_SESSION):
    return CS.overview(s, connector)


@router.post("/admin/connectors/{connector}/versions")
def propose(connector: str, body: ProposalIn, u: User = Depends(account_admin), s: Session = DB_SESSION):
    return CS.row(CS.propose(s, u, connector, expected_version=body.expected_version,
                             configuration=body.configuration))


@router.post("/admin/connectors/{connector}/versions/{version}/approve")
def approve(connector: str, version: int, body: ApprovalIn, u: User = Depends(account_admin),
            s: Session = DB_SESSION):
    return CS.row(CS.approve(s, u, connector, version, digest=body.digest))


@router.post("/admin/connectors/{connector}/versions/{version}/revoke")
def revoke(connector: str, version: int, u: User = Depends(account_admin), s: Session = DB_SESSION):
    return CS.row(CS.revoke(s, u, connector, version))
