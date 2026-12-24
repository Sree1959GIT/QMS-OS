"""Authentication operations (R-3). Every operation records an ``auth.*`` audit event with actor kind and channel;
events never contain a password, code, secret or token. Rows are never deleted (D-14)."""
from __future__ import annotations

import base64
import hashlib
import secrets
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from argon2 import PasswordHasher
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..models import AccountAction, AuditEvent, AuthIdentity, AuthSession, RecoveryCode, User, UserCredential
from ..rules.findings import Role
from ..services.common import AuthFailure, Forbidden, Held, NotFound, RuleViolation, draft_notification
from ..timeutil import utcnow
from . import passwords as PW
from . import totp as T
from .keys import SecretBox
from .limits import AuthLimits

ACCOUNT_ADMIN = "account_admin"


@dataclass
class AuthContext:
    box: SecretBox
    limits: AuthLimits = field(default_factory=AuthLimits)
    now: Callable[[], datetime] = utcnow
    hasher: PasswordHasher = PW.HASHER


def _changing_rights(s: Session) -> AbstractContextManager[None]:
    """Around every change of a sign-in account or of the account admin role: it may end a turn, void a proposal or
    pause a connector in the same transaction (MVP-4 slice 14a; R-156, R-160)."""
    from ..connectors.authority import changing_rights  # local import: that module imports this one

    return changing_rights(s)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def event(s: Session, action: str, user_id: int | None, *, actor_id: int | None, channel: str,
          actor_kind: str = "human", **detail) -> None:
    s.add(AuditEvent(actor_id=actor_id, action=action, entity="account", entity_id=user_id, detail=detail,
                     actor_kind=actor_kind, channel=channel))


def find_user(s: Session, email: str) -> User | None:
    return s.scalar(select(User).where(func.lower(User.email) == (email or "").strip().lower()))


def _active_admins(s: Session, *exclude: int) -> list[User]:
    q = (select(User).join(UserCredential, UserCredential.user_id == User.id)
         .where(User.platform_role == ACCOUNT_ADMIN, UserCredential.status == "active"))
    return [u for u in s.scalars(q) if u.id not in exclude]


# ---------- sessions ----------

@dataclass
class IssuedSession:
    session: AuthSession
    token: str
    csrf: str


def issue_session(s: Session, ctx: AuthContext, user: User, method: str, *, mfa: bool) -> IssuedSession:
    now = ctx.now()
    token = secrets.token_urlsafe(32)
    csrf = ctx.box.csrf_for(token)          # R-67: derivable again by GET /auth/session
    sess = AuthSession(user_id=user.id, token_hash=_sha256(token), csrf_hash=_sha256(csrf), method=method,
                       created_at=now, last_seen_at=now, idle_expires_at=now + ctx.limits.session_idle,
                       absolute_expires_at=now + ctx.limits.session_absolute, mfa_at=now if mfa else None)
    s.add(sess)
    s.flush()
    return IssuedSession(sess, token, csrf)


def resolve_session(s: Session, ctx: AuthContext, token: str | None) -> AuthSession:
    """The live session for a cookie token; extends the idle limit up to the absolute limit."""
    sess = s.scalar(select(AuthSession).where(AuthSession.token_hash == _sha256(token))) if token else None
    if sess is None or sess.revoked_at is not None:
        raise AuthFailure("not_authenticated")
    now = ctx.now()
    if now >= sess.idle_expires_at or now >= sess.absolute_expires_at:
        sess.revoked_at, sess.revoked_reason = now, "expired"
        event(s, "auth.session.expired", sess.user_id, actor_id=sess.user_id, channel="web", session_id=sess.id)
        raise AuthFailure("session_expired")
    sess.last_seen_at = now
    sess.idle_expires_at = min(now + ctx.limits.session_idle, sess.absolute_expires_at)
    return sess


def csrf_ok(sess: AuthSession, header: str | None) -> bool:
    return bool(header) and secrets.compare_digest(_sha256(header), sess.csrf_hash)


def mfa_fresh(ctx: AuthContext, sess: AuthSession) -> bool:
    return sess.mfa_at is not None and ctx.now() - sess.mfa_at <= ctx.limits.step_up_window


def revoke_sessions(s: Session, ctx: AuthContext, user_id: int, reason: str, *, keep: int | None = None) -> int:
    q = update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if keep is not None:
        q = q.where(AuthSession.id != keep)
    return s.execute(q.values(revoked_at=ctx.now(), revoked_reason=reason)).rowcount


def logout(s: Session, ctx: AuthContext, sess: AuthSession, channel: str) -> None:
    sess.revoked_at, sess.revoked_reason = ctx.now(), "logout"
    event(s, "auth.logout", sess.user_id, actor_id=sess.user_id, channel=channel, session_id=sess.id)


# ---------- factor checks, lockout ----------

def _clear_expired_lock(s: Session, ctx: AuthContext, cred: UserCredential, channel: str) -> None:
    if cred.locked_until is not None and ctx.now() >= cred.locked_until:
        cred.locked_until, cred.failed_attempts = None, 0
        event(s, "auth.lockout.cleared", cred.user_id, actor_id=None, actor_kind="system", channel=channel,
              reason="expired")


def _locked(ctx: AuthContext, cred: UserCredential) -> bool:
    return cred.locked_until is not None and ctx.now() < cred.locked_until


def locked_credential(s: Session, user_id: int) -> UserCredential | None:
    """The credential row, locked for the rest of the transaction (``SELECT … FOR UPDATE`` on PostgreSQL), so that
    concurrent sign-ins for one person verify and update their factors one after another. SQLite has no row locks:
    it allows one writer at a time, and the conditional UPDATEs below keep single use and counting correct there."""
    return s.get(UserCredential, user_id, with_for_update=True, populate_existing=True)


def locked_person(s: Session, user_id: int) -> User | None:
    """The person's ``users`` row, locked ``FOR NO KEY UPDATE`` (PostgreSQL), so that account administration for one
    person runs one operation at a time even before a credential row exists. NO KEY UPDATE does not block rows that
    merely reference the person (sessions, audit events), which a plain FOR UPDATE would, risking deadlocks.
    Lock order everywhere: person, then credential, then account action."""
    return s.get(User, user_id, with_for_update={"key_share": True}, populate_existing=True)


def locked_action(s: Session, action_id: int) -> AccountAction | None:
    return s.get(AccountAction, action_id, with_for_update=True, populate_existing=True)


def _record_failure(s: Session, ctx: AuthContext, cred: UserCredential, action: str, reason: str,
                    channel: str) -> None:
    s.execute(update(UserCredential).where(UserCredential.user_id == cred.user_id)
              .values(failed_attempts=UserCredential.failed_attempts + 1).execution_options(synchronize_session=False))
    s.refresh(cred, ["failed_attempts"])
    event(s, action, cred.user_id, actor_id=cred.user_id, channel=channel, reason=reason)
    if cred.failed_attempts >= ctx.limits.lockout_threshold and not _locked(ctx, cred):
        cred.locked_until = ctx.now() + ctx.limits.lockout_duration
        revoke_sessions(s, ctx, cred.user_id, "lockout")
        event(s, "auth.lockout.started", cred.user_id, actor_id=None, actor_kind="system", channel=channel,
              until=cred.locked_until.isoformat())


def _check_totp(s: Session, ctx: AuthContext, cred: UserCredential, code: str) -> bool:
    if not cred.totp_secret_enc:
        return False
    step = T.accept(ctx.box.open(cred.user_id, cred.totp_secret_enc), code, ctx.now(), cred.totp_last_step)
    return step is not None and _claim_step(s, cred, step)


def _claim_step(s: Session, cred: UserCredential, step: int) -> bool:
    """Record ``step`` as used only if no other transaction recorded it (or a later one) first."""
    claimed = s.execute(update(UserCredential)
                        .where(UserCredential.user_id == cred.user_id,
                               or_(UserCredential.totp_last_step.is_(None), UserCredential.totp_last_step < step))
                        .values(totp_last_step=step).execution_options(synchronize_session=False)).rowcount == 1
    s.refresh(cred, ["totp_last_step"])
    return claimed


def _first_factor(s: Session, ctx: AuthContext, email: str, password: str, channel: str
                  ) -> tuple[User, UserCredential]:
    """Password check with the same work whether or not the account exists. Raises ``invalid_credentials``."""
    user = find_user(s, email)
    cred = locked_credential(s, user.id) if user else None
    if cred is not None:
        _clear_expired_lock(s, ctx, cred, channel)
    ok = PW.verify_password(cred.password_hash if cred else None, password, ctx.hasher)
    if cred is None:
        event(s, "auth.login.failed", None, actor_id=None, actor_kind="system", channel=channel,
              reason="invalid_credentials")          # the typed identifier is not stored
        raise AuthFailure("invalid_credentials")
    if cred.status != "active" or _locked(ctx, cred):
        reason = "locked" if _locked(ctx, cred) else f"account_{cred.status}"
        event(s, "auth.login.failed", user.id, actor_id=user.id, channel=channel, reason=reason)
        raise AuthFailure("invalid_credentials")
    if not ok:
        _record_failure(s, ctx, cred, "auth.login.failed", "password", channel)
        raise AuthFailure("invalid_credentials")
    return user, cred


def _success(s: Session, ctx: AuthContext, user: User, cred: UserCredential, password: str) -> None:
    cred.failed_attempts, cred.locked_until = 0, None
    if PW.needs_rehash(cred.password_hash, ctx.hasher):
        cred.password_hash = PW.hash_password(password, ctx.hasher)


def login(s: Session, ctx: AuthContext, email: str, password: str, code: str, channel: str = "web"
          ) -> tuple[User, IssuedSession]:
    user, cred = _first_factor(s, ctx, email, password, channel)
    if not _check_totp(s, ctx, cred, code):
        _record_failure(s, ctx, cred, "auth.login.failed", "totp", channel)
        raise AuthFailure("invalid_credentials")
    _success(s, ctx, user, cred, password)
    issued = issue_session(s, ctx, user, "password_totp", mfa=True)
    event(s, "auth.login.succeeded", user.id, actor_id=user.id, channel=channel, method="password_totp",
          session_id=issued.session.id)
    return user, issued


def login_with_recovery_code(s: Session, ctx: AuthContext, email: str, password: str, code: str,
                             channel: str = "web") -> tuple[User, IssuedSession]:
    """A recovery code signs in but never counts as MFA: the session is limited to TOTP re-enrolment."""
    user, cred = _first_factor(s, ctx, email, password, channel)
    rc = s.scalar(select(RecoveryCode).where(RecoveryCode.user_id == user.id,
                                             RecoveryCode.code_hash == _sha256(normalise_code(code)),
                                             RecoveryCode.used_at.is_(None), RecoveryCode.superseded_at.is_(None)))
    if rc is None:
        _record_failure(s, ctx, cred, "auth.login.failed", "recovery_code", channel)
        raise AuthFailure("invalid_credentials")
    rc.used_at = ctx.now()
    cred.must_reenroll_totp = True
    _success(s, ctx, user, cred, password)
    issued = issue_session(s, ctx, user, "recovery_code", mfa=False)
    event(s, "auth.recovery_code.used", user.id, actor_id=user.id, channel=channel, session_id=issued.session.id)
    event(s, "auth.login.succeeded", user.id, actor_id=user.id, channel=channel, method="recovery_code",
          session_id=issued.session.id)
    admins = [a.email for a in _active_admins(s, user.id)]
    if admins:
        draft_notification(s, "security_notice", admins, "Recovery code used",
                           f"A recovery code was used to sign in to the account of {user.name}. The person must set "
                           "up a new authenticator before doing anything else.", entity="account", entity_id=user.id)
    return user, issued


def step_up(s: Session, ctx: AuthContext, user: User, sess: AuthSession, code: str, channel: str = "web") -> None:
    cred = locked_credential(s, user.id)
    if cred is None or not _check_totp(s, ctx, cred, code):
        if cred is not None:
            _record_failure(s, ctx, cred, "auth.stepup.failed", "totp", channel)
        raise AuthFailure("invalid_credentials")
    sess.mfa_at = ctx.now()
    event(s, "auth.stepup.succeeded", user.id, actor_id=user.id, channel=channel, session_id=sess.id)


# ---------- recovery codes ----------

def normalise_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def new_recovery_codes(s: Session, ctx: AuthContext, user_id: int) -> list[str]:
    """Supersede any unused codes and issue a fresh set: 24 base32 characters = 120 bits each."""
    now = ctx.now()
    s.execute(update(RecoveryCode).where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None),
                                         RecoveryCode.superseded_at.is_(None)).values(superseded_at=now))
    codes = []
    for _ in range(ctx.limits.recovery_code_count):
        raw = base64.b32encode(secrets.token_bytes(15)).decode()      # 120 bits, 24 characters
        s.add(RecoveryCode(user_id=user_id, code_hash=_sha256(raw), created_at=now))
        codes.append("-".join(raw[i:i + 4] for i in range(0, 24, 4)))
    return codes


def regenerate_recovery_codes(s: Session, ctx: AuthContext, user: User, channel: str = "web") -> list[str]:
    codes = new_recovery_codes(s, ctx, user.id)
    event(s, "auth.recovery_codes.regenerated", user.id, actor_id=user.id, channel=channel)
    return codes


# ---------- password change ----------

def check_password(user: User, password: str, ctx: AuthContext) -> None:
    problems = PW.password_problems(password, name=user.name, email=user.email, limits=ctx.limits)
    if problems:
        raise RuleViolation("password " + "; ".join(problems))


def change_password(s: Session, ctx: AuthContext, user: User, sess: AuthSession | None, current: str, new: str,
                    channel: str = "web") -> None:
    cred = locked_credential(s, user.id)
    if cred is None or not PW.verify_password(cred.password_hash, current, ctx.hasher):
        if cred is not None:
            _record_failure(s, ctx, cred, "auth.password.change_failed", "password", channel)
        raise AuthFailure("invalid_credentials")
    check_password(user, new, ctx)
    cred.password_hash, cred.password_changed_at = PW.hash_password(new, ctx.hasher), ctx.now()
    revoked = revoke_sessions(s, ctx, user.id, "password_changed", keep=sess.id if sess else None)
    event(s, "auth.password.changed", user.id, actor_id=user.id, channel=channel, other_sessions_revoked=revoked)


# ---------- one-time links: invitation, reset, set-up (link-code slice; ADR 0003) ----------
# A link needs two parts: the link token (shown once to the approving admin) and a verification code (shown once to
# the initiating admin, who tells the person in person). Neither admin alone can redeem it. The only exception is the
# single-admin bootstrap invitation (exactly one account-admin record exists), which is recorded and flagged.

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"   # no look-alikes: 0/O and 1/I/L are excluded
CODE_LENGTH = 10                                     # 31^10, about 49.5 bits; shown as XXXXX-XXXXX


def new_link_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{raw[:5]}-{raw[5:]}"


def normalise_link_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch not in " -")


def _issue_code(ctx: AuthContext, action: AccountAction) -> str:
    code = new_link_code()
    action.code_hash, action.code_attempts = PW.hash_password(normalise_link_code(code), ctx.hasher), 0
    return code


def _issue_link(ctx: AuthContext, action: AccountAction) -> str:
    """The link token; the verification code (issued earlier) expires with it."""
    token = secrets.token_urlsafe(32)
    action.link_hash, action.link_expires_at, action.status = _sha256(token), ctx.now() + ctx.limits.link_lifetime, \
        "link_issued"
    return token


def _supersede_open_actions(s: Session, user_id: int) -> None:
    s.execute(update(AccountAction).where(AccountAction.target_user_id == user_id,
                                          AccountAction.status.in_(("pending_approval", "link_issued")))
              .values(status="superseded"))


def _lock_admin_records(s: Session) -> list[User]:
    """Lock every account-admin person row in id order (the first step of the lock order: admins by id, then the
    target person, credential, action) and return those still account admins once locked. Disabled accounts count:
    the role record exists whatever the state of the credential."""
    ids = s.scalars(select(User.id).where(User.platform_role == ACCOUNT_ADMIN).order_by(User.id)).all()
    locked = [locked_person(s, i) for i in ids]
    return [u for u in locked if u is not None and u.platform_role == ACCOUNT_ADMIN]


@dataclass
class IssuedAction:
    action: AccountAction
    code: str
    link_token: str | None = None          # only for the single-admin bootstrap invitation


def invite(s: Session, ctx: AuthContext, admin: User, target_id: int, channel: str = "web") -> IssuedAction:
    """Invitation for an existing person record. Normally a request that a different, active account admin must
    approve (the approver receives the link); the initiator receives the verification code. Only while exactly one
    account-admin record exists (counting disabled accounts, decided now under the admin locks) is the invitation
    issued at once, with both parts to this admin, recorded as split_knowledge = false."""
    admins = _lock_admin_records(s)
    target = locked_person(s, target_id)
    if target is None:
        raise NotFound(f"User {target_id} not found")
    cred = locked_credential(s, target.id)
    if cred is not None and cred.status != "invited":
        raise RuleViolation("this person already has an account; use a credential reset instead")
    single_admin = len(admins) == 1
    if not single_admin and not _active_admins(s, admin.id, target.id):
        raise Held("second_admin_required", "an invitation needs a second, active account admin to approve it",
                   "re-enable or appoint a second account admin", actor=admin, entity="account", entity_id=target.id,
                   attempted="invite")
    if cred is None:
        s.add(UserCredential(user_id=target.id, status="invited", created_at=ctx.now()))
        s.add(AuthIdentity(user_id=target.id, kind="local", created_at=ctx.now()))
    _supersede_open_actions(s, target.id)
    now = ctx.now()
    action = AccountAction(kind="invite", target_user_id=target.id, status="pending_approval", initiated_by_id=admin.id,
                           initiated_at=now, split_knowledge=not single_admin)
    code = _issue_code(ctx, action)
    token = None
    if single_admin:
        token = _issue_link(ctx, action)
    else:
        action.request_expires_at = now + ctx.limits.request_lifetime
    s.add(action)
    s.flush()
    event(s, "auth.account.invited", target.id, actor_id=admin.id, channel=channel, action_id=action.id,
          split_knowledge=action.split_knowledge, code_issued=True)
    if single_admin:
        event(s, "auth.invite.single_admin", target.id, actor_id=admin.id, channel=channel, action_id=action.id)
    return IssuedAction(action, code, token)


def request_reset(s: Session, ctx: AuthContext, admin: User, target_id: int, identity_proof: str,
                  channel: str = "web") -> IssuedAction:
    target = locked_person(s, target_id)
    if target is None:
        raise NotFound(f"User {target_id} not found")
    if target.id == admin.id:
        raise Forbidden("an account admin cannot reset their own account")
    cred = locked_credential(s, target.id)
    if cred is None or cred.status == "invited":
        raise RuleViolation("this person has no active account; send an invitation instead")
    if not (identity_proof or "").strip():
        raise RuleViolation("record how the person's identity was confirmed in person")
    if not _active_admins(s, admin.id, target.id):
        raise Held("second_admin_required", "a credential reset needs a second account admin to approve it",
                   "appoint a second account admin", actor=admin, entity="account", entity_id=target.id,
                   attempted="request_reset")
    _supersede_open_actions(s, target.id)
    now = ctx.now()
    action = AccountAction(kind="reset", target_user_id=target.id, status="pending_approval", initiated_by_id=admin.id,
                           initiated_at=now, identity_proof=identity_proof.strip(), split_knowledge=True,
                           request_expires_at=now + ctx.limits.request_lifetime)
    code = _issue_code(ctx, action)
    s.add(action)
    s.flush()
    event(s, "auth.reset.requested", target.id, actor_id=admin.id, channel=channel, action_id=action.id,
          code_issued=True)
    return IssuedAction(action, code)


def approve_account_action(s: Session, ctx: AuthContext, admin: User, action_id: int, channel: str = "web"
                           ) -> tuple[AccountAction, str]:
    """A different account admin approves a pending invitation or reset and receives the link token, never the code.
    A reset also clears the person's old credentials and sessions."""
    found = s.get(AccountAction, action_id)
    if found is None or found.kind not in ("invite", "reset"):
        raise NotFound(f"account request {action_id} not found")
    # lock in the standard order (person, credential, action), then decide on the locked, freshly read action
    locked_person(s, found.target_user_id)
    cred = locked_credential(s, found.target_user_id)
    action = locked_action(s, action_id)
    if action.status != "pending_approval":
        raise RuleViolation(f"this request is {action.status}")
    if action.request_expires_at is not None and ctx.now() >= action.request_expires_at:
        raise RuleViolation("this request has expired; start a new one")
    if admin.id in (action.initiated_by_id, action.target_user_id):
        raise Forbidden("a request must be approved by a different account admin, not the initiator or the person")
    if action.kind == "reset":
        with _changing_rights(s):
            cred.status = "invited"
        cred.password_hash, cred.totp_secret_enc, cred.totp_pending_enc = None, None, None
        cred.totp_enrolled_at, cred.totp_last_step, cred.must_reenroll_totp = None, None, False
        cred.failed_attempts, cred.locked_until = 0, None
        revoke_sessions(s, ctx, action.target_user_id, "credential_reset")
        s.execute(update(RecoveryCode).where(RecoveryCode.user_id == action.target_user_id,
                                             RecoveryCode.used_at.is_(None), RecoveryCode.superseded_at.is_(None))
                  .values(superseded_at=ctx.now()))
    action.approved_by_id, action.approved_at = admin.id, ctx.now()
    token = _issue_link(ctx, action)
    event(s, f"auth.{action.kind}.approved", action.target_user_id, actor_id=admin.id, channel=channel,
          action_id=action.id)
    return action, token


def _open_link(s: Session, ctx: AuthContext, token: str, code: str | None
               ) -> tuple[AccountAction, User, UserCredential]:
    """The link and, for step 1 (``code`` given), its verification code. Every failure is ``invalid_link``. The code is
    checked (Argon2id) only after the token matched a live link; wrong codes are counted and the link is voided at
    the limit. A link without a code (issued before this slice) is refused."""
    found = s.scalar(select(AccountAction).where(AccountAction.link_hash == _sha256(token))) if token else None
    if found is None:
        raise AuthFailure("invalid_link")
    # standard lock order, then check the link on the locked, freshly read row (a concurrent redemption, a wrong-code
    # attempt or a new request may have changed it while this request waited)
    user = locked_person(s, found.target_user_id)
    cred = locked_credential(s, found.target_user_id)
    action = locked_action(s, found.id)
    if action.status != "link_issued" or ctx.now() >= action.link_expires_at or not action.code_hash:
        raise AuthFailure("invalid_link")
    if code is not None and not PW.verify_password(action.code_hash, normalise_link_code(code), ctx.hasher):
        action.code_attempts += 1
        event(s, "auth.link.code_rejected", user.id, actor_id=None, actor_kind="system", channel="web",
              action_id=action.id, attempt=action.code_attempts)
        if action.code_attempts >= ctx.limits.link_code_attempts:
            action.status = "void"
            event(s, "auth.link.voided", user.id, actor_id=None, actor_kind="system", channel="web",
                  action_id=action.id, reason="too_many_wrong_codes")
        raise AuthFailure("invalid_link")
    return action, user, cred


def setup_password(s: Session, ctx: AuthContext, token: str, code: str, password: str, channel: str = "web") -> dict:
    """Step 1 of the link: with the link token and the verification code, the person sets their own password and
    receives a new authenticator secret."""
    action, user, cred = _open_link(s, ctx, token, code)
    check_password(user, password, ctx)
    secret = T.new_secret()
    cred.password_hash, cred.password_changed_at = PW.hash_password(password, ctx.hasher), ctx.now()
    cred.totp_pending_enc = ctx.box.seal(user.id, secret)
    event(s, "auth.setup.password_set", user.id, actor_id=user.id, channel=channel, action_id=action.id,
          code_verified=True)
    return {"otpauth_uri": T.provisioning_uri(secret, user.email), "secret": secret}


def setup_confirm(s: Session, ctx: AuthContext, token: str, code: str, channel: str = "web") -> list[str]:
    """Step 2: the first authenticator code activates the account and returns recovery codes (shown once). It needs
    no verification code: the authenticator secret it proves was given only to whoever completed step 1."""
    action, user, cred = _open_link(s, ctx, token, None)
    if not cred.password_hash or not cred.totp_pending_enc:
        raise RuleViolation("set a password first")
    step = T.accept(ctx.box.open(user.id, cred.totp_pending_enc), code, ctx.now(), None)
    if step is None:
        event(s, "auth.setup.code_rejected", user.id, actor_id=user.id, channel=channel, action_id=action.id)
        raise AuthFailure("invalid_credentials")
    cred.totp_secret_enc, cred.totp_pending_enc, cred.totp_last_step = cred.totp_pending_enc, None, step
    with _changing_rights(s):
        cred.totp_enrolled_at, cred.status, cred.must_reenroll_totp = ctx.now(), "active", False
    cred.failed_attempts, cred.locked_until = 0, None
    action.status, action.completed_at = "completed", ctx.now()
    codes = new_recovery_codes(s, ctx, user.id)
    event(s, "auth.totp.enrolled", user.id, actor_id=user.id, channel=channel, action_id=action.id)
    event(s, "auth.account.activated", user.id, actor_id=user.id, channel=channel, action_id=action.id)
    return codes


def reenroll_start(s: Session, ctx: AuthContext, user: User, channel: str = "web") -> dict:
    cred = locked_credential(s, user.id)
    secret = T.new_secret()
    cred.totp_pending_enc = ctx.box.seal(user.id, secret)
    event(s, "auth.totp.reenrollment_started", user.id, actor_id=user.id, channel=channel)
    return {"otpauth_uri": T.provisioning_uri(secret, user.email), "secret": secret}


def reenroll_confirm(s: Session, ctx: AuthContext, user: User, sess: AuthSession | None, code: str,
                     channel: str = "web") -> tuple[list[str], bool]:
    """Activates the new authenticator. Re-enrolment never makes a session step-up fresh. After a recovery-code
    sign-in it also ends the session, so the person must sign in normally with password + the new TOTP.
    Returns the new recovery codes and whether a new sign-in is required."""
    cred = locked_credential(s, user.id)
    if not cred.totp_pending_enc:
        raise RuleViolation("start the authenticator set-up first")
    step = T.accept(ctx.box.open(user.id, cred.totp_pending_enc), code, ctx.now(), None)
    if step is None:
        _record_failure(s, ctx, cred, "auth.totp.reenrollment_failed", "totp", channel)
        raise AuthFailure("invalid_credentials")
    after_recovery = cred.must_reenroll_totp
    cred.totp_secret_enc, cred.totp_pending_enc, cred.totp_last_step = cred.totp_pending_enc, None, step
    cred.totp_enrolled_at, cred.must_reenroll_totp = ctx.now(), False
    codes = new_recovery_codes(s, ctx, user.id)
    event(s, "auth.totp.reenrolled", user.id, actor_id=user.id, channel=channel, after_recovery=after_recovery)
    if after_recovery and sess is not None:
        sess.revoked_at, sess.revoked_reason = ctx.now(), "reenrolled_after_recovery"
        event(s, "auth.session.revoked", user.id, actor_id=user.id, channel=channel, session_id=sess.id,
              reason="reenrolled_after_recovery")
    return codes, after_recovery


# ---------- account administration ----------

def set_disabled(s: Session, ctx: AuthContext, admin: User, target_id: int, disabled: bool, channel: str = "web"
                 ) -> UserCredential:
    if target_id == admin.id:
        raise Forbidden("an account admin cannot disable or enable their own account")
    locked_person(s, target_id)
    cred = locked_credential(s, target_id)
    if cred is None or cred.status == "invited":
        raise RuleViolation("this person has no active account")
    with _changing_rights(s):
        if disabled:
            cred.status = "disabled"
        else:
            cred.status = "active" if cred.totp_enrolled_at else "invited"
    if disabled:
        revoke_sessions(s, ctx, target_id, "account_disabled")
    event(s, "auth.account.disabled" if disabled else "auth.account.enabled", target_id, actor_id=admin.id,
          channel=channel)
    return cred


def unlock(s: Session, ctx: AuthContext, admin: User, target_id: int, channel: str = "web") -> UserCredential:
    locked_person(s, target_id)
    cred = locked_credential(s, target_id)
    if cred is None:
        raise RuleViolation("this person has no account")
    cred.locked_until, cred.failed_attempts = None, 0
    event(s, "auth.lockout.cleared", target_id, actor_id=admin.id, channel=channel, reason="admin")
    return cred


# ---------- account_admin platform role: granted and revoked only by the operator, through the CLI ----------
# There is no API route. A QMS role never confers this role; it is set only here and by bootstrap_admin.

def _role_change_target(s: Session, email: str) -> tuple[User, UserCredential]:
    """The person with this e-mail address, with their person and credential rows locked (standard order)."""
    found = find_user(s, email)
    if found is None:
        raise RuleViolation("no person has that e-mail address")
    user = locked_person(s, found.id)
    cred = locked_credential(s, user.id)
    if cred is None or cred.status != "active":
        state = "no account" if cred is None else f"an account that is {cred.status}"
        raise RuleViolation(f"{user.email} has {state}; only a person with an active account can hold or lose the "
                            "account_admin role here")
    return user, cred


def _role_event(s: Session, user: User, action: str, old: str, new: str) -> None:
    event(s, action, user.id, actor_id=None, actor_kind="operator", channel="cli", target_user_id=user.id,
          old_platform_role=old, new_platform_role=new)


def _not_quality_manager(user: User) -> None:
    """R-159: whichever is given first. Giving the role checks it too (``structure``), and the database (trigger)."""
    if user.role == Role.MA.value:
        raise RuleViolation(f"{user.email} is the Quality Manager (MA); one person cannot be both account admin and "
                            "Quality Manager (R-159)")


def grant_account_admin(s: Session, email: str) -> User:
    from .permissions import holds_org_admin  # local import: permissions imports this module

    user, _ = _role_change_target(s, email)      # person row locked first, so a concurrent org-admin grant waits
    if user.platform_role == ACCOUNT_ADMIN:
        raise RuleViolation(f"{user.email} is already an account admin")
    if holds_org_admin(s, user.id):
        raise RuleViolation(f"{user.email} holds the org admin permission; one person cannot hold both account admin "
                            "and org admin (R-40)")
    _not_quality_manager(user)
    with _changing_rights(s):
        old, user.platform_role = user.platform_role, ACCOUNT_ADMIN
    _role_event(s, user, "auth.account_admin.granted", old, ACCOUNT_ADMIN)
    return user


def revoke_account_admin(s: Session, email: str) -> User:
    """Refused if it would leave no active account admin. Every current account admin's person row is locked first
    (in id order, before any credential), so two concurrent revocations cannot both count the other admin."""
    _lock_admin_records(s)
    user, _ = _role_change_target(s, email)
    if user.platform_role != ACCOUNT_ADMIN:
        raise RuleViolation(f"{user.email} is not an account admin")
    if not _active_admins(s, user.id):
        raise RuleViolation(f"refusing to revoke: {user.email} is the only active account admin")
    with _changing_rights(s):
        old, user.platform_role = user.platform_role, "none"
    _role_event(s, user, "auth.account_admin.revoked", old, "none")
    return user


def account_rows(s: Session) -> list[dict]:
    creds = {c.user_id: c for c in s.scalars(select(UserCredential))}
    rows = []
    for u in s.scalars(select(User).order_by(User.id)):
        c = creds.get(u.id)
        rows.append({"user_id": u.id, "name": u.name, "email": u.email, "platform_role": u.platform_role,
                     "status": c.status if c else "none", "totp_enrolled": bool(c and c.totp_enrolled_at),
                     "locked_until": c.locked_until.isoformat() if c and c.locked_until else None})
    return rows


# ---------- first Admin ----------

def bootstrap_admin(s: Session, ctx: AuthContext, *, email: str, name: str, password: str,
                    confirm_code: Callable[[dict], str]) -> tuple[User, list[str]]:
    """CLI only. Refuses if an active account admin exists. No default password: the operator types it."""
    if _active_admins(s):
        raise RuleViolation("an active account admin already exists; use an invitation instead")
    user = find_user(s, email)
    if user is None:
        # person record with the least-privileged QMS role; account administration grants no QMS rights
        user = User(name=name.strip(), email=email.strip(), role="VIEWER")
        s.add(user)
        s.flush()
    else:
        user = locked_person(s, user.id)     # the role below cannot change until this commits
    if s.get(UserCredential, user.id) is not None:
        raise RuleViolation("this person already has an account")
    _not_quality_manager(user)
    check_password(user, password, ctx)
    secret = T.new_secret()
    step = T.accept(secret, confirm_code({"otpauth_uri": T.provisioning_uri(secret, user.email), "secret": secret}),
                    ctx.now(), None)
    if step is None:
        raise AuthFailure("invalid_credentials")
    now = ctx.now()
    user.platform_role = ACCOUNT_ADMIN
    s.add(UserCredential(user_id=user.id, status="active", password_hash=PW.hash_password(password, ctx.hasher),
                         password_changed_at=now, totp_secret_enc=ctx.box.seal(user.id, secret),
                         totp_enrolled_at=now, totp_last_step=step, created_at=now))
    s.add(AuthIdentity(user_id=user.id, kind="local", created_at=now))
    s.flush()
    codes = new_recovery_codes(s, ctx, user.id)
    event(s, "auth.bootstrap_admin", user.id, actor_id=user.id, channel="cli")
    return user, codes


# ---------- demo accounts (CLI, demo mode only) ----------

DEMO_DOMAIN = "fixture-org.example"       # the synthetic fixture's reserved domain (qms_os.fixtures.MAIL_DOMAIN)


def create_demo_account(s: Session, ctx: AuthContext, *, email: str, password: str,
                        confirm_code: Callable[[dict], str]) -> tuple[User, list[str]]:
    """CLI only; the caller refuses every mode but demo and every database but SQLite (``cli.run_demo_account``).
    An account for an existing, active fixture person who has none, set up as ``bootstrap_admin`` does (password typed
    by the operator, a confirming authenticator code), but with no platform role or permission: account_admin and the
    org admin permission stay with their own commands. Bypasses the two-admin invitation, so synthetic people only."""
    found = find_user(s, email)
    if found is None or not found.email.lower().endswith("@" + DEMO_DOMAIN):
        raise RuleViolation(f"only an existing fixture person (an address under {DEMO_DOMAIN}) can get a demo account")
    user = locked_person(s, found.id)
    if not user.active:
        raise RuleViolation(f"{user.email} is not an active person")
    if locked_credential(s, user.id) is not None:
        raise RuleViolation(f"{user.email} already has an account")
    check_password(user, password, ctx)
    secret = T.new_secret()
    step = T.accept(secret, confirm_code({"otpauth_uri": T.provisioning_uri(secret, user.email), "secret": secret}),
                    ctx.now(), None)
    if step is None:
        raise AuthFailure("invalid_credentials")
    now = ctx.now()
    with _changing_rights(s):
        s.add(UserCredential(user_id=user.id, status="active", password_hash=PW.hash_password(password, ctx.hasher),
                             password_changed_at=now, totp_secret_enc=ctx.box.seal(user.id, secret),
                             totp_enrolled_at=now, totp_last_step=step, created_at=now))
    s.add(AuthIdentity(user_id=user.id, kind="local", created_at=now))
    s.flush()
    codes = new_recovery_codes(s, ctx, user.id)
    event(s, "auth.demo_account.created", user.id, actor_id=None, actor_kind="operator", channel="cli",
          target_user_id=user.id)
    return user, codes
