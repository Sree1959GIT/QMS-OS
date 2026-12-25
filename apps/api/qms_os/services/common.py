from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Audit, AuditEvent, Department, Finding, Holiday, Notification, User
from ..rules.findings import Role, Status


class ServiceError(Exception):
    status_code = 400

    def body(self) -> dict:
        return {"detail": str(self)}


class Forbidden(ServiceError):
    status_code = 403


class NotFound(ServiceError):
    status_code = 404


class RuleViolation(ServiceError):
    status_code = 422


class AuthFailure(ServiceError):
    """401 (docs/DECISIONS.md R-7). The reason never reveals whether an account exists, which factor was wrong, or
    whether the account is locked or disabled: all of those are ``invalid_credentials``. The API commits what the
    failure recorded (attempt counters, lockout, audit event) before responding."""
    status_code = 401
    MESSAGES = {
        "not_authenticated": "authentication required",
        "session_expired": "the session has expired; sign in again",
        "step_up_required": "confirm with a current authenticator code to continue",
        "totp_reenrollment_required": "set up a new authenticator before continuing",
        "invalid_credentials": "the sign-in details were not accepted",
        "invalid_link": "the link is not valid or has expired",
    }

    def __init__(self, reason: str):
        assert reason in self.MESSAGES, reason
        super().__init__(self.MESSAGES[reason])
        self.reason = reason

    def body(self) -> dict:
        return {"detail": str(self), "reason": self.reason}


class Held(ServiceError):
    """A consequential transition blocked by an unresolved audit-validity condition
    (missing training record, unresolved concurrence, incomplete programme).
    Never waivable: the condition must be resolved, then the transition retried.
    The API records a durable ``transition.held`` audit event after rolling back the request."""
    status_code = 409

    def __init__(self, rule: str, message: str, decision_needed: str, *, actor: User | None,
                 entity: str, entity_id: int | None, attempted: str):
        super().__init__(message)
        self.rule, self.decision_needed, self.attempted = rule, decision_needed, attempted
        self.actor_id = actor.id if actor else None
        self.entity, self.entity_id = entity, entity_id

    def body(self) -> dict:
        return {"detail": str(self), "held": True, "rule": self.rule, "decision_needed": self.decision_needed}


class AuditedRefusal(ServiceError):
    """A refused action that is recorded (R-49, R-53): the API rolls back the request, then commits one audit event
    ``action`` with ``detail`` (by default the ``reason`` code) and nothing else. ``status_code`` is what the refusal
    requires (403 or 422 for agent enrolment; 500 for an evidence integrity failure).

    ``public_reason`` (MVP-3 slice 8, R-123) puts the ``reason`` code in the response body as well, so that the
    admin web can show which refusal the server decided. Only the review and approval refusals of documents, skill
    versions and role profiles set it, and their routes read the target first (a record the caller may not read is
    the 404 of a missing one, with no reason); only the codes in ``PUBLIC_REFUSAL_REASONS`` may be made public. The
    complaint and CAPA transitions (MVP-4 slice 6, R-146) read their target first too and add ``stale_version``,
    ``wrong_state``, ``not_verified`` and ``capa_open``. Memory banks (MVP-4 slice 8, R-148) add the shared bank's
    ``review_required`` and the excluded classes a write is refused for; a bank other than the caller's own stays the
    404 of a missing one, with no reason. The organisation structure (MVP-4 slice 13b, R-158) adds its own codes; its
    routes give them only to an org admin or to a holder. So do the closed direct routes of slice 13c (R-159).
    The connector routes (MVP-4 slice 14a, R-160) give theirs only to an account admin or to people in a position on
    the version's route; anybody else gets the 404."""

    PUBLIC_REFUSAL_REASONS = frozenset({"self", "not_qualified", "delegation", "digest_mismatch",
                                        "source_not_approved", "skill_not_approved",
                                        "stale_version", "wrong_state", "not_verified", "capa_open",
                                        # memory banks (MVP-4 slice 8, R-148): the excluded classes and the shared bank
                                        "review_required", "raw_mail", "unverified_transcript", "credential",
                                        "privileged_legal", "candidate_cv",
                                        # the organisation structure (MVP-4 slice 13b, R-158)
                                        "own_line", "names_self", "not_topmost_holder", "it_admin", "topmost", "loop",
                                        "overlap", "conflict", "position_closed", "expired", "proposer_not_allowed",
                                        # who gets a role or heads a department (MVP-4 slice 13c, R-159)
                                        "needs_approval", "no_structure", "separate_roles", "not_under_topmost",
                                        # approval of technical connections (MVP-4 slice 14a, R-160)
                                        "quality_role", "no_right_to_propose", "no_approver", "limits_not_set",
                                        "not_your_turn", "reports_to_proposer", "lapsed", "void", "paused"})

    def __init__(self, status_code: int, message: str, *, actor: User, action: str, entity: str,
                 entity_id: int | None, reason: str, public_reason: bool = False):
        super().__init__(message)
        if public_reason and reason not in self.PUBLIC_REFUSAL_REASONS:
            raise ValueError(f"refusal reason {reason!r} may not be made public")
        self.status_code = status_code
        self.actor_id, self.action, self.entity, self.entity_id, self.reason = (actor.id, action, entity, entity_id,
                                                                                reason)
        self.public_reason = public_reason
        self.detail: dict = {"reason": reason}

    def body(self) -> dict:
        body = {"detail": str(self)}
        if self.public_reason:
            body["reason"] = self.reason
        return body


def log(s: Session, actor: User | None, action: str, entity: str, entity_id: int | None, **detail) -> None:
    """Actor kind and channel come from the authenticated principal of the request (``Session.info``)."""
    s.add(AuditEvent(actor_id=actor.id if actor else None, action=action, entity=entity,
                     entity_id=entity_id, detail={k: _jsonable(v) for k, v in detail.items()},
                     actor_kind=s.info.get("actor_kind", "human" if actor else "system"),
                     channel=s.info.get("channel")))


def _jsonable(v):
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def require(user: User, *roles: Role) -> None:
    if Role(user.role) not in roles:
        raise Forbidden(f"requires role {' or '.join(roles)}")


def get_or_404(s: Session, model, id_: int):
    obj = s.get(model, id_)
    if obj is None:
        raise NotFound(f"{model.__name__} {id_} not found")
    return obj


def holidays(s: Session) -> set[date]:
    return set(s.scalars(select(Holiday.day).where(Holiday.removed_at.is_(None))))


def draft_notification(s: Session, kind: str, to: list[str], subject: str, body: str,
                       entity: str = "", entity_id: int | None = None) -> Notification:
    n = Notification(kind=kind, to=", ".join(t for t in to if t), subject=subject, body=body,
                     entity=entity, entity_id=entity_id)
    s.add(n)
    return n


def dept_head(s: Session, dept: Department) -> User | None:
    return s.get(User, dept.head_user_id) if dept.head_user_id else None


def ma_emails(s: Session) -> list[str]:
    return list(s.scalars(select(User.email).where(User.role == Role.MA)))


# ---- visibility (VREF-16, VREF-19: auditor/auditee separation; role -> view) ----

ORG_WIDE_READERS = (Role.MA, Role.MD, Role.VIEWER)


def is_auditee_of(user: User, dept_id: int) -> bool:
    """Auditee rights come from department membership (head or process owner), not a global role:
    a department head may also be a trained auditor for other departments."""
    return user.department_id == dept_id and Role(user.role) in (Role.AUDITEE, Role.AUDITOR)


def require_assigned_auditor(user: User, audit: Audit) -> None:
    if audit.auditor_id != user.id:
        raise Forbidden("only the auditor assigned to this audit may do this")


def require_auditee(user: User, dept_id: int) -> None:
    if not is_auditee_of(user, dept_id):
        raise Forbidden("only the audited department may do this")


def can_see_audit(user: User, audit: Audit) -> bool:
    if Role(user.role) in ORG_WIDE_READERS:
        return True
    return audit.auditor_id == user.id or user.department_id == audit.department_id


def can_see_finding(user: User, f: Finding) -> bool:
    """Draft findings are auditor working state: only the assigned auditor and MA see them."""
    if Status(f.status) is Status.DRAFT:
        return Role(user.role) is Role.MA or f.audit.auditor_id == user.id
    return can_see_audit(user, f.audit)


def can_see_workpapers(user: User, audit: Audit) -> bool:
    return Role(user.role) is Role.MA or audit.auditor_id == user.id
