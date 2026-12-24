"""Test-only bootstrap for the browser end-to-end tests (MVP-1 slice 10b; ADR 0007, R-71).

``main.create_app`` includes this router **only in test mode**; in demo and operational mode the route does not exist
(404), and no environment variable can add it. ``POST /api/v1/test/bootstrap`` creates a synthetic person with an
active local account, a random password and a random authenticator secret, holding the org admin permission so that
the step-up on ``/api/v1/org/`` routes can be exercised. It returns the password and the secret once, to the test
that asked; neither is logged or written to the audit event. The route checks the mode again, so a mistake in the
registration alone does not expose it.

An optional body ``{"role": ...}`` (MVP-1 slice step 10f) gives the account another QMS role than ``VIEWER``, so that
the browser tests can sign in as two different quality representatives (``MA``: an author and a qualified approver,
R-56, R-57) and show self-approval refused and a second approver baselining. Same route, same guards; nothing else
about the account changes.

An optional ``{"delegation": true}`` (MVP-3 slice 8, R-123) also declares one delegation from the new account to the
synthetic fixture's managing director (``delegations`` has no route; R-31), so that the browser tests can show an
approval refused for ``delegation`` (R-86, R-101). It grants nothing: a delegation only makes the approval services
refuse the account.

An optional ``{"topmost": true}`` (MVP-4 slice 13b, R-158) makes the new account the holder of the topmost position of
the organisation's structure, by the operator's own function, and gives it no admin permission: the browser tests use it
to approve a change to the structure. Without a structure the route answers 422.

An optional ``{"account_admin": true}`` (MVP-4 slice 14a, R-160) makes the new account an account admin (IT admin) and
no org admin, since nobody is both (R-40): the browser tests use it to propose a technical connection.
"""
from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import passwords as PW
from ..auth import service as AS
from ..auth import totp as T
from ..models import ORG_ADMIN, AuthIdentity, Delegation, PlatformPermission, User, UserCredential
from ..policy import Mode
from ..rules.findings import Role
from ..services.common import NotFound
from ..structure import operator as OP
from .deps import DB_SESSION, public

router = APIRouter(prefix="/api/v1/test")


class BootstrapIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["MA", "AUDITOR", "AUDITEE", "MD", "VIEWER"] = "VIEWER"
    delegation: StrictBool = False
    topmost: StrictBool = False
    account_admin: StrictBool = False


@router.post("/bootstrap")
def bootstrap(request: Request, body: BootstrapIn | None = None, _: None = Depends(public),
              s: Session = DB_SESSION):
    if request.app.state.policy_ctx.mode is not Mode.TEST:
        raise NotFound("Not Found")
    body = body or BootstrapIn()
    role = body.role
    ctx: AS.AuthContext = request.app.state.auth
    label = secrets.token_hex(4)
    password = secrets.token_urlsafe(24)
    secret = T.new_secret()
    now = ctx.now()
    user = User(name=f"E2E Admin {label}", email=f"e2e-{label}@fixture-org.example", role=role,
                platform_role=AS.ACCOUNT_ADMIN if body.account_admin else "none")
    s.add(user)
    s.flush()
    s.add(UserCredential(user_id=user.id, status="active", password_hash=PW.hash_password(password, ctx.hasher),
                         password_changed_at=now, totp_secret_enc=ctx.box.seal(user.id, secret),
                         totp_enrolled_at=now, created_at=now))
    s.add(AuthIdentity(user_id=user.id, kind="local", created_at=now))
    if body.topmost:
        s.flush()
        OP.set_holder(s, user.email)
    elif not body.account_admin:
        s.add(PlatformPermission(user_id=user.id, permission=ORG_ADMIN))
    if body.delegation:
        md = s.scalar(select(User).where(User.role == Role.MD.value, User.id != user.id).order_by(User.id))
        if md is None:
            raise NotFound("the synthetic fixture has no managing director to delegate to")
        s.add(Delegation(from_user_id=user.id, to_user_id=md.id, starts_at=now, ends_at=now + timedelta(days=1)))
    AS.event(s, "test.bootstrap_account", user.id, actor_id=None, actor_kind="test", channel="test",
             permission=None if body.topmost or body.account_admin else ORG_ADMIN, role=role,
             delegation=body.delegation)
    return {"email": user.email, "password": password, "totp_secret": secret}
