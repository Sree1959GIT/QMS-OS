"""System-of-record tables. Portable SQL (SQLite for local dev/tests, PostgreSQL target)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base
from .timeutil import UTCDateTime, utcnow


def now() -> datetime:
    return utcnow()


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    head_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", use_alter=True))
    # directory status (MVP-1 slice 2): deactivated, never deleted (D-14)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    # resource classification for grants (MVP-1 slice 3; R-31, R-43): R-24's candidate values public < internal <
    # confidential; CHECK constraint in the migration
    classification: Mapped[str] = mapped_column(String(16), default="internal", server_default="internal")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    role: Mapped[str] = mapped_column(String(16))             # rules.findings.Role
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    trained_auditor: Mapped[bool] = mapped_column(Boolean, default=False)
    # account administration, deliberately separate from the QMS role: "account_admin" grants no QMS approval right
    platform_role: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    # directory status (MVP-1 slice 2), separate from the login account's status: deactivated, never deleted (D-14)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    # resource classification for grants (MVP-1 slice 3; R-31, R-43): R-24's candidate values public < internal <
    # confidential; CHECK constraint in the migration
    classification: Mapped[str] = mapped_column(String(16), default="internal", server_default="internal")
    department: Mapped[Department | None] = relationship(foreign_keys=[department_id])


class Holiday(Base):
    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(120))
    # taken off the organisation's calendar (MVP-4 slice 13b; R-154, R-158): the row stays (D-14)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AuditProgram(Base):
    __tablename__ = "audit_programs"
    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer, unique=True)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT")   # DRAFT | APPROVED
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # which policy the programme was planned/approved under: "organisation" or "synthetic-demo"
    policy_basis: Mapped[str] = mapped_column(String(16), default="")
    policy_fingerprint: Mapped[str | None] = mapped_column(String(64))
    policy_submission_id: Mapped[int | None] = mapped_column(ForeignKey("policy_submissions.id"))
    cycles: Mapped[list[AuditCycle]] = relationship(back_populates="program", order_by="AuditCycle.seq",
                                                      cascade="all, delete-orphan")


class AuditCycle(Base):
    __tablename__ = "audit_cycles"
    id: Mapped[int] = mapped_column(primary_key=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("audit_programs.id"))
    seq: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    program: Mapped[AuditProgram] = relationship(back_populates="cycles")
    audits: Mapped[list[Audit]] = relationship(back_populates="cycle", order_by="Audit.audit_date",
                                                 cascade="all, delete-orphan")


class Audit(Base):
    __tablename__ = "audits"
    __table_args__ = (UniqueConstraint("cycle_id", "department_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("audit_cycles.id"))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    auditor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    notify_on: Mapped[date] = mapped_column(Date)
    evidence_due: Mapped[date] = mapped_column(Date)
    audit_date: Mapped[date] = mapped_column(Date)
    report_due: Mapped[date] = mapped_column(Date)
    action_plan_due: Mapped[date] = mapped_column(Date)
    closure_limit: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="PLANNED")  # PLANNED | REPORTED
    reported_on: Mapped[date | None] = mapped_column(Date)
    cycle: Mapped[AuditCycle] = relationship(back_populates="audits")
    department: Mapped[Department] = relationship()
    auditor: Mapped[User | None] = relationship()


class Project(Base):
    """A project with an assigned project manager, who owns the project's risks (R-10).
    ``assignment_basis`` records where the manager assignment came from: "synthetic-fixture" in
    demo/test data. An organisational project/PM assignment workflow is not implemented yet
    (docs/DECISIONS.md D-16), so project-risk submission is held in operational mode."""
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    manager_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    assignment_basis: Mapped[str] = mapped_column(String(24))
    # resource classification for grants (MVP-1 slice 3; R-31, R-43): R-24's candidate values public < internal <
    # confidential; CHECK constraint in the migration
    classification: Mapped[str] = mapped_column(String(16), default="internal", server_default="internal")
    department: Mapped[Department] = relationship()


class Workpaper(Base):
    """Auditor-only pre-audit material (checklist, questions). Never visible to the auditee
    (VREF-16)."""
    __tablename__ = "workpapers"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id"))
    kind: Mapped[str] = mapped_column(String(16))   # checklist | questions | notes
    content: Mapped[str] = mapped_column(Text)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


finding_risks = Table(
    "finding_risks", Base.metadata,
    Column("finding_id", ForeignKey("findings.id"), primary_key=True),
    Column("risk_id", ForeignKey("risks.id"), primary_key=True),
)


class Finding(Base):
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id"))
    code: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), default="DRAFT")
    statement: Mapped[str] = mapped_column(Text)
    objective_evidence: Mapped[str] = mapped_column(Text, default="")
    iso_clause: Mapped[str] = mapped_column(String(16), default="")
    qms_ref: Mapped[str] = mapped_column(String(120), default="")
    concurred: Mapped[bool | None] = mapped_column(Boolean)
    concurrence_note: Mapped[str] = mapped_column(Text, default="")
    repeat_of_id: Mapped[int | None] = mapped_column(ForeignKey("findings.id"))
    reported_on: Mapped[date | None] = mapped_column(Date)
    closed_on: Mapped[date | None] = mapped_column(Date)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    audit: Mapped[Audit] = relationship()
    action: Mapped[CorrectiveAction | None] = relationship(back_populates="finding", uselist=False)
    risks: Mapped[list[Risk]] = relationship(secondary=finding_risks, back_populates="findings")


class CorrectiveAction(Base):
    """Auditee section of the NCR (VREF-06, auditee section)."""
    __tablename__ = "corrective_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id"), unique=True)
    containment: Mapped[str] = mapped_column(Text, default="")
    root_cause: Mapped[str] = mapped_column(Text)
    correction: Mapped[str] = mapped_column(Text, default="")
    corrective_action: Mapped[str] = mapped_column(Text)
    owner_name: Mapped[str] = mapped_column(String(120))
    planned_closure: Mapped[date] = mapped_column(Date)
    related_risks: Mapped[str] = mapped_column(Text, default="")
    submitted_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    accepted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    closure_evidence_ref: Mapped[str] = mapped_column(Text, default="")
    closure_note: Mapped[str] = mapped_column(Text, default="")
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    verification_note: Mapped[str] = mapped_column(Text, default="")
    finding: Mapped[Finding] = relationship(back_populates="action")


class Risk(Base):
    __tablename__ = "risks"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))   # project scope, if any
    process: Mapped[str] = mapped_column(String(200))
    failure_mode: Mapped[str] = mapped_column(Text)
    effect: Mapped[str] = mapped_column(Text, default="")
    cause: Mapped[str] = mapped_column(Text, default="")
    current_controls: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[int] = mapped_column(Integer)
    occurrence: Mapped[int] = mapped_column(Integer)
    detection: Mapped[int] = mapped_column(Integer)
    rpn: Mapped[int] = mapped_column(Integer)
    # proposed = computed from the owner's ratings under an effective scoring policy (None otherwise);
    # effective = issued only at Top Management sign-off (docs/DECISIONS.md R-10)
    proposed_classification: Mapped[str | None] = mapped_column(String(1))
    effective_classification: Mapped[str | None] = mapped_column(String(1))
    mitigation_plan: Mapped[str] = mapped_column(Text, default="")
    mitigation_due: Mapped[date | None] = mapped_column(Date)
    evidence_ref: Mapped[str] = mapped_column(Text, default="")
    # DRAFT -> SUBMITTED -> MA_REVIEWED -> ACTIVE -> CLOSED; any change returns to DRAFT (new version)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT")
    assessment_version: Mapped[int] = mapped_column(Integer, default=1)
    policy_fingerprint: Mapped[str | None] = mapped_column(String(64))   # scoring policy at submission
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    ma_reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    signed_off_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    review_due: Mapped[date | None] = mapped_column(Date)
    # snapshot of the most recent signed-off assessment; kept (and shown as "last approved — under
    # reassessment") while a newer version is being reassessed
    last_approved_version: Mapped[int | None] = mapped_column(Integer)
    last_approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    last_approved_policy_fingerprint: Mapped[str | None] = mapped_column(String(64))
    last_approved_classification: Mapped[str | None] = mapped_column(String(1))
    last_approved_ratings: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    department: Mapped[Department] = relationship()
    project: Mapped[Project | None] = relationship()
    findings: Mapped[list[Finding]] = relationship(secondary=finding_risks, back_populates="risks")


class Notification(Base):
    """Outbound message drafts. Nothing leaves the system without human approval
    (VREF-16); the MVP has no mail transport at all."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    to: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT")   # DRAFT | APPROVED | DISCARDED
    entity: Mapped[str] = mapped_column(String(32), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class RiskAssessmentRecord(Base):
    """Append-only record of every risk assessment action: actor, role, scope, version, ratings,
    scoring-policy fingerprint, evidence and decision (docs/DECISIONS.md R-10)."""
    __tablename__ = "risk_assessment_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    risk_id: Mapped[int] = mapped_column(ForeignKey("risks.id"))
    assessment_version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    actor_role: Mapped[str] = mapped_column(String(24))
    scope: Mapped[str] = mapped_column(String(64))
    severity: Mapped[int] = mapped_column(Integer)
    occurrence: Mapped[int] = mapped_column(Integer)
    detection: Mapped[int] = mapped_column(Integer)
    rpn: Mapped[int] = mapped_column(Integer)
    classification: Mapped[str | None] = mapped_column(String(1))
    policy_fingerprint: Mapped[str | None] = mapped_column(String(64))
    evidence_ref: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class PolicySubmission(Base):
    """A loaded organisation policy submitted for, and possibly given, final Top Management approval.
    Bound to the exact fingerprint, version and effective date (docs/DECISIONS.md R-9)."""
    __tablename__ = "policy_submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    policy_id: Mapped[str] = mapped_column(String(120))
    policy_version: Mapped[str] = mapped_column(String(60))
    effective_date: Mapped[date] = mapped_column(Date)
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="SUBMITTED")  # SUBMITTED | APPROVED | REJECTED | STALE
    submitted_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    submit_note: Mapped[str] = mapped_column(Text, default="")
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_by_name: Mapped[str] = mapped_column(String(120), default="")
    decided_role: Mapped[str] = mapped_column(String(16), default="")
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="")


class AuditEvent(Base):
    """Append-only provenance log of every state-changing operation. Database triggers refuse every change (R-184)."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    # who acted (human | agent | telegram | system) and through which channel (web | cli | telegram | test);
    # NULL on events recorded before R-3
    actor_kind: Mapped[str | None] = mapped_column(String(16))
    channel: Mapped[str | None] = mapped_column(String(16))


# The same statements as migration 7b1f4d9c2e58 (PostgreSQL); SQLite test and demo databases get theirs here, when the
# table is made: a SQLite file that exists already has none. Nothing stops the owner of the database, which is the login
# of the application today, from switching a trigger off, dropping it or dropping the table (R-184).
AUDIT_FIXED_PG = (
    "CREATE FUNCTION audit_events_append_only() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'audit_events is append-only: no event is changed or deleted (R-184)'; END $$",
    "CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON audit_events "
    "FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()",
    "CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events "
    "FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()",
)
AUDIT_FIXED_SQLITE = (
    "CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events "
    "BEGIN SELECT RAISE(ABORT, 'audit_events is append-only: no event is changed or deleted (R-184)'); END",
    "CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events "
    "BEGIN SELECT RAISE(ABORT, 'audit_events is append-only: no event is changed or deleted (R-184)'); END",
    # INSERT OR REPLACE deletes the old row without firing a DELETE trigger
    "CREATE TRIGGER audit_events_no_replace BEFORE INSERT ON audit_events "
    "WHEN EXISTS (SELECT 1 FROM audit_events WHERE id = NEW.id) "
    "BEGIN SELECT RAISE(ABORT, 'audit_events is append-only: no event is changed or deleted (R-184)'); END",
)
for _stmt in AUDIT_FIXED_PG:
    event.listen(AuditEvent.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in AUDIT_FIXED_SQLITE:
    event.listen(AuditEvent.__table__, "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- authentication (docs/adr/0003-auth-dev-identity.md, R-3) ----------
# Rows are never deleted (D-14): sessions are revoked, recovery codes and one-time links are marked used.

class UserCredential(Base):
    """Secrets of a human account, kept out of the users table so they never reach a user row in the API."""
    __tablename__ = "user_credentials"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="invited")      # invited | active | disabled
    password_hash: Mapped[str | None] = mapped_column(Text)                  # Argon2id, encoded
    password_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)                # AES-GCM, key file outside Git
    totp_enrolled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    totp_last_step: Mapped[int | None] = mapped_column(Integer)              # single use: last accepted step
    # new secret until its first code is confirmed
    totp_pending_enc: Mapped[str | None] = mapped_column(Text)
    must_reenroll_totp: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AuthIdentity(Base):
    """How a person signs in. A local account has provider and subject NULL; an OIDC identity later records
    (issuer, subject). Accounts are never linked by e-mail address."""
    __tablename__ = "auth_identities"
    __table_args__ = (UniqueConstraint("provider", "subject"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))                            # local | oidc
    provider: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)         # SHA-256 of the cookie token
    csrf_hash: Mapped[str] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(24))                          # password_totp | recovery_code
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    idle_expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    absolute_expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    mfa_at: Mapped[datetime | None] = mapped_column(UTCDateTime)             # last TOTP; never set by a recovery code
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_reason: Mapped[str] = mapped_column(String(32), default="")


class RecoveryCode(Base):
    """120-bit single-use codes, stored as SHA-256 (approved alternative to Argon2id: at least 112 bits)."""
    __tablename__ = "recovery_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AccountAction(Base):
    """An invitation or a credential reset, with its one-time link. A reset is initiated by one account admin and
    approved by a different one; the person then sets their own password and enrols TOTP through the link."""
    __tablename__ = "account_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))                            # invite | reset
    target_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # pending_approval | link_issued | completed | superseded | void
    status: Mapped[str] = mapped_column(String(16))
    initiated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    initiated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    identity_proof: Mapped[str] = mapped_column(Text, default="")            # in-person identity check, as recorded
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    link_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    link_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # verification code (link-code slice): issued to the initiator at request time and needed with the link token;
    # stored only as Argon2id; it expires with the link. A link issued without a code (before this slice) is refused.
    code_hash: Mapped[str | None] = mapped_column(Text)
    code_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # False for the single-admin bootstrap invitation (one admin received both the link and the code) and for rows
    # from before the link-code slice; set explicitly on every new row
    split_knowledge: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_false())
    request_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)   # only while awaiting approval


# ---------- platform permissions (MVP-1 slice 2; R-30, R-39, R-40) ----------

ORG_ADMIN = "org_admin"


class PlatformPermission(Base):
    """A platform permission held by a person, separate from the QMS role and from ``users.platform_role``
    (``account_admin``). In MVP-1 the only permission is ``org_admin`` (R-30). Granted and revoked only by the operator
    CLI (R-39); a revoked permission keeps its row with ``revoked_at`` set (D-14), and a later grant adds a new row."""
    __tablename__ = "platform_permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    permission: Mapped[str] = mapped_column(String(32))
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# ---------- account admin and Quality Manager are two people (MVP-4 slice 13c; R-159) ----------
# The same statements as migration c3d80b5f2e17 (PostgreSQL); SQLite test and demo databases get theirs here. They
# refuse only a row that becomes both: one that was both before stays as it is, and can be changed in other fields.
PEOPLE_SEPARATE_PG = (
    "CREATE FUNCTION users_it_or_quality() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'one person cannot be both account admin and Quality Manager (R-159)'; END $$",
    "CREATE TRIGGER users_it_or_quality_new BEFORE INSERT ON users FOR EACH ROW "
    "WHEN (NEW.platform_role = 'account_admin' AND NEW.role = 'MA') EXECUTE FUNCTION users_it_or_quality()",
    "CREATE TRIGGER users_it_or_quality_change BEFORE UPDATE ON users FOR EACH ROW "
    "WHEN (NEW.platform_role = 'account_admin' AND NEW.role = 'MA' AND "
    "NOT (OLD.platform_role = 'account_admin' AND OLD.role = 'MA')) EXECUTE FUNCTION users_it_or_quality()",
)
for _stmt in PEOPLE_SEPARATE_PG[1:]:
    event.listen(User.__table__, "after_create", DDL(_stmt.replace(" FOR EACH ROW", "").replace(
        "EXECUTE FUNCTION users_it_or_quality()", "BEGIN SELECT RAISE(ABORT, "
        "'one person cannot be both account admin and Quality Manager (R-159)'); END")).execute_if(dialect="sqlite"))


# ---------- grants (MVP-1 slice 3; R-31, R-43, R-44) ----------
# Effective grants = role + project + resource classification. Time-limited delegation is declared here but always
# empty (no write path; ``services/access.py`` ignores it, and a test asserts it). Mailbox scopes were declared empty
# in MVP-1 (R-31) and decide mail reads only from MVP-4 slice 2 (R-127 A, R-142; ``services/mailbox.py``); they never
# decide any other resource.
# Rows are never deleted (D-14): a grant is revoked and a membership removed by setting a timestamp.

class RoleGrant(Base):
    """What every person with QMS ``role`` may read of ``resource_kind`` (department, person or project): resources
    classified at or below ``max_classification``; for projects ``scope`` is ``all`` or ``member`` (only projects the
    person is a member of)."""
    __tablename__ = "role_grants"
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    resource_kind: Mapped[str] = mapped_column(String(16))
    max_classification: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(8), default="all", server_default="all")
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ProjectMember(Base):
    """A person's membership of a project (the project's manager is a member without a row)."""
    __tablename__ = "project_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class MailboxScope(Base):
    """An explicit mailbox scope (spec line 53): one person's mailbox, optionally only named folders. Declared, empty
    in MVP-1 (R-31); from MVP-4 slice 2 (R-127 A, R-142) a scope is **active** only when an org admin granted it with
    a fresh step-up (``granted_by_id``) **and** the mailbox owner (``user_id``) opted in (``opted_in_at``), and it has
    been neither revoked nor withdrawn by the owner. Its content (owner, mailbox, folders) never changes after the
    grant; revocation and withdrawal are final (a new grant adds a new row, D-14). At most one open (not revoked, not
    withdrawn) scope per mailbox (partial unique index). ``folders`` is a sorted JSON list of folder names, or NULL for
    the whole mailbox."""
    __tablename__ = "mailbox_scopes"
    __table_args__ = (
        Index("uq_mailbox_scopes_open_mailbox", "mailbox_ref", unique=True,
              postgresql_where=text("revoked_at IS NULL AND opted_out_at IS NULL"),
              sqlite_where=text("revoked_at IS NULL AND opted_out_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    mailbox_ref: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    # MVP-4 slice 2 (migration 3d8f1b6c5e27): nullable, so the MVP-1 shape stays valid; a row without a grant is never
    # active
    folders: Mapped[str | None] = mapped_column(Text)
    granted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    opted_in_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    opted_out_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class MailboxMessage(Base):
    """A stored mail original (``message/rfc822`` in ``evidence_objects``) filed in one folder of one mailbox (MVP-4
    slice 2; R-127 A, R-142). Read only through an active mailbox scope covering that mailbox and folder
    (``services/mailbox.py``). Written only by ``services.mailbox.file_message``, called by the mail sync of slice 3
    (``services/mail_sync.py``, R-128 A, R-143) and by tests; there is no route that writes it directly and no update
    or delete."""
    __tablename__ = "mailbox_messages"
    __table_args__ = (
        UniqueConstraint("mailbox_ref", "folder", "sha256", name="uq_mailbox_messages_mailbox_folder_sha256"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    mailbox_ref: Mapped[str] = mapped_column(String(200))
    folder: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(ForeignKey("evidence_objects.sha256"))
    filed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# ---------- mail sync (MVP-4 slice 3; ADR 0011 (c); R-128 A, R-143) ----------
# Written only by ``services/mail_sync.py``. One provider page is one transaction: the messages it stores, its batch
# row and the cursor commit together, so the cursor never advances past an uncommitted message. Nothing is updated or
# deleted except the cursor row's own cursor and version (D-14).

class MailSyncCursor(Base):
    """The provider's cursor for one mailbox scope, as last committed with the messages before it. ``version`` rises
    with every committed batch: a batch commits only if the version it read is still the stored one, so two syncs of
    one scope never both advance the cursor."""
    __tablename__ = "mail_sync_cursors"
    __table_args__ = (
        UniqueConstraint("provider_id", "scope_id", name="uq_mail_sync_cursors_provider_scope"),
        CheckConstraint("version >= 1", name="ck_mail_sync_cursors_version"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(64))
    scope_id: Mapped[int] = mapped_column(ForeignKey("mailbox_scopes.id"))
    cursor: Mapped[str | None] = mapped_column(String(512))
    version: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MailSyncBatch(Base):
    """One committed provider page (a delta page, or a page of a full listing after a cursor expired) and what it
    did. Never updated."""
    __tablename__ = "mail_sync_batches"
    __table_args__ = (
        CheckConstraint("kind IN ('delta', 'full')", name="ck_mail_sync_batches_kind"),
        CheckConstraint("seen >= 0 AND stored >= 0 AND already_present >= 0 AND refused >= 0 AND conflicts >= 0 "
                        "AND out_of_scope >= 0", name="ck_mail_sync_batches_counts"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(64))
    scope_id: Mapped[int] = mapped_column(ForeignKey("mailbox_scopes.id"))
    started_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(8))
    cursor_before: Mapped[str | None] = mapped_column(String(512))
    cursor_after: Mapped[str | None] = mapped_column(String(512))
    seen: Mapped[int] = mapped_column(Integer)
    stored: Mapped[int] = mapped_column(Integer)
    already_present: Mapped[int] = mapped_column(Integer)
    refused: Mapped[int] = mapped_column(Integer)
    conflicts: Mapped[int] = mapped_column(Integer)
    out_of_scope: Mapped[int] = mapped_column(Integer)
    committed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MailSyncMessage(Base):
    """One provider message revision, recorded once per (provider, mailbox, stable message id, revision): stored (its
    original's SHA-256 and its filing) or refused (the parser's or the store's reason; nothing stored). Never
    updated: the first record of a key stands."""
    __tablename__ = "mail_sync_messages"
    __table_args__ = (
        UniqueConstraint("provider_id", "mailbox_ref", "provider_message_id", "revision",
                         name="uq_mail_sync_messages_key"),
        CheckConstraint("outcome IN ('stored', 'refused')", name="ck_mail_sync_messages_outcome"),
        CheckConstraint("(outcome = 'stored' AND sha256 IS NOT NULL AND mailbox_message_id IS NOT NULL "
                        "AND reason IS NULL) OR (outcome = 'refused' AND sha256 IS NULL "
                        "AND mailbox_message_id IS NULL AND reason IS NOT NULL)",
                        name="ck_mail_sync_messages_outcome_fields"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(64))
    mailbox_ref: Mapped[str] = mapped_column(String(200))
    provider_message_id: Mapped[str] = mapped_column(String(256))
    revision: Mapped[str] = mapped_column(String(128))
    folder: Mapped[str] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(64))
    sha256: Mapped[str | None] = mapped_column(ForeignKey("evidence_objects.sha256"))
    mailbox_message_id: Mapped[int | None] = mapped_column(ForeignKey("mailbox_messages.id"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("mail_sync_batches.id"))
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MailProposal(Base):
    """A fact drawn from a stored mail original by the deterministic rules ``mail-facts/1`` (MVP-4 slice 4; ADR 0011
    (d); R-129 A, R-144): a **proposal** only, for the mailbox owner to accept or discard. It cites the original
    (``sha256``) and a half-open character span of its parsed text (``parser``, ``mail-parse/1``); the quote is
    rebuilt from the original when read, never stored. One set per (mailbox, original, rules): written only by
    ``services.mail_proposals.derive`` in the mail sync's page transaction (``services/mail_sync.py``), with a unique
    constraint behind it. Only ``status``, ``decided_by_id`` and ``decided_at`` change, once, from ``proposed`` to
    ``accepted`` or ``discarded`` (final, nothing deleted, D-14). Nothing reads a proposal to grant, approve, release,
    sign, send or route anything (R-108, R-129)."""
    __tablename__ = "mail_proposals"
    __table_args__ = (
        UniqueConstraint("mailbox_ref", "sha256", "rules", "kind", "span_start", "span_end",
                         name="uq_mail_proposals_fact"),
        CheckConstraint("kind IN ('owner', 'due_date', 'commitment', 'complaint')", name="ck_mail_proposals_kind"),
        CheckConstraint("status IN ('proposed', 'accepted', 'discarded')", name="ck_mail_proposals_status"),
        CheckConstraint("span_start >= 0 AND span_end > span_start", name="ck_mail_proposals_span"),
        CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                        "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL)",
                        name="ck_mail_proposals_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    mailbox_ref: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(ForeignKey("evidence_objects.sha256"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("mail_sync_batches.id"))
    rules: Mapped[str] = mapped_column(String(32))
    parser: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    span_start: Mapped[int] = mapped_column(Integer)
    span_end: Mapped[int] = mapped_column(Integer)
    value: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(16))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Delegation(Base):
    """Declared, empty in MVP-1 (R-31): a time-limited delegation from one person to another (spec line 53)."""
    __tablename__ = "delegations"
    id: Mapped[int] = mapped_column(primary_key=True)
    from_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    to_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime)


# ---------- agents (MVP-1 slice 4; R-48, R-49) ----------
# Zero by default: a profile exists only after an org admin enrols it. It holds no runtime, model, tool, Telegram,
# mailbox or credential: it is the record of who the agent assists and its classification ceiling. Never deleted
# (D-14); revocation is final, and a later enrolment adds a new row.

class AgentProfile(Base):
    """An agent enrolled for one person. It reads at most what that person reads, capped at ``max_classification``
    (``services/access.py``, ``agent_access``). At most one active agent per person (partial unique index)."""
    __tablename__ = "agent_profiles"
    __table_args__ = (
        CheckConstraint("max_classification IN ('public', 'internal', 'confidential')",
                        name="ck_agent_profiles_max_classification"),
        Index("uq_agent_profiles_active_person", "person_id", unique=True,
              postgresql_where=text("revoked_at IS NULL"), sqlite_where=text("revoked_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    max_classification: Mapped[str] = mapped_column(String(16))
    enrolled_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    enrolled_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoke_reason: Mapped[str | None] = mapped_column(String(200))



# ---------- original evidence (MVP-1 slice 5; R-34, R-50 to R-54) ----------
# Metadata of the objects in the interim local content-addressed store (qms_os/evidence). Synthetic fixtures only.
# Rows are immutable: database triggers refuse UPDATE and DELETE (R-52); they do not stop TRUNCATE or DROP by a
# database owner, so true append-only enforcement is still open (docs/HANDOFF.md).

def _hex_only(column: str) -> str:
    """SQL that is the empty string when ``column`` holds only 0-9 and a-f (portable: SQLite has no regex)."""
    for c in "0123456789abcdef":
        column = f"replace({column}, '{c}', '')"
    return column


EVIDENCE_HEX_CHECK = f"length(sha256) = 64 AND {_hex_only('sha256')} = ''"
EVIDENCE_MIME_CHECK = ("mime IN ('text/plain', 'text/markdown', 'application/json', 'application/pdf', "
                       "'image/png', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', "
                       "'audio/ogg', 'message/rfc822')")
# DOCX added in MVP-2 slice 3 (R-94, a reviewed change to R-50; migration c4e8a1f05b27 widens ``mime`` to 128);
# audio/ogg added in MVP-3 slice 1 (R-107 A, R-115; migration a7e3c5d29f14 replaces the CHECK again);
# message/rfc822 added in MVP-4 slice 1 (R-126 A, R-141; migration 9c2e6b4d1a70 replaces the CHECK again).


class EvidenceObject(Base):
    """One stored original, named by its SHA-256 (lower-case hex). Reads go through ``services/access.py``
    (resource kind ``evidence``, classified by ``classification``); the owner has no bypass (R-51)."""
    __tablename__ = "evidence_objects"
    __table_args__ = (
        CheckConstraint(EVIDENCE_HEX_CHECK, name="ck_evidence_objects_sha256"),
        CheckConstraint("size >= 0 AND size <= 10485760", name="ck_evidence_objects_size"),
        CheckConstraint(EVIDENCE_MIME_CHECK, name="ck_evidence_objects_mime"),
        CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                        name="ck_evidence_objects_classification"),
        CheckConstraint("synthetic = true", name="ck_evidence_objects_synthetic"),
    )
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    size: Mapped[int] = mapped_column(Integer)
    mime: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    classification: Mapped[str] = mapped_column(String(16))
    synthetic: Mapped[bool] = mapped_column(Boolean)
    stored_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    stored_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))      # NULL when stored by the CLI


class EvidenceGrant(Base):
    """What every person with QMS ``role`` may read of the evidence store: objects classified at or below
    ``max_classification`` (R-51). A table of its own: ``role_grants`` is unchanged (additive-only migrations)."""
    __tablename__ = "evidence_grants"
    __table_args__ = (
        CheckConstraint("role IN ('MA', 'AUDITOR', 'AUDITEE', 'MD', 'VIEWER')", name="ck_evidence_grants_role"),
        CheckConstraint("max_classification IN ('public', 'internal', 'confidential')",
                        name="ck_evidence_grants_max_classification"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    max_classification: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class WorkflowGrant(Base):
    """What every person with QMS ``role`` may read of the workflow records: guidelines classified at or below
    ``max_classification``, with their templates, versions, cases and drafted proposals (R-74, R-75; ADR 0008). A
    table of its own, like ``evidence_grants``: ``role_grants`` is unchanged."""
    __tablename__ = "workflow_grants"
    __table_args__ = (
        CheckConstraint("role IN ('MA', 'AUDITOR', 'AUDITEE', 'MD', 'VIEWER')", name="ck_workflow_grants_role"),
        CheckConstraint("max_classification IN ('public', 'internal', 'confidential')",
                        name="ck_workflow_grants_max_classification"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    max_classification: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# The same statements as migration 1145709a6ca6 (PostgreSQL); SQLite test and demo databases get theirs here.
EVIDENCE_IMMUTABLE_PG = (
    "CREATE FUNCTION evidence_objects_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'evidence_objects rows are immutable (R-52)'; END $$",
    "CREATE TRIGGER evidence_objects_immutable BEFORE UPDATE OR DELETE ON evidence_objects "
    "FOR EACH ROW EXECUTE FUNCTION evidence_objects_immutable()",
)
EVIDENCE_IMMUTABLE_SQLITE = (
    "CREATE TRIGGER evidence_objects_no_update BEFORE UPDATE ON evidence_objects "
    "BEGIN SELECT RAISE(ABORT, 'evidence_objects rows are immutable (R-52)'); END",
    "CREATE TRIGGER evidence_objects_no_delete BEFORE DELETE ON evidence_objects "
    "BEGIN SELECT RAISE(ABORT, 'evidence_objects rows are immutable (R-52)'); END",
)
for _stmt in EVIDENCE_IMMUTABLE_PG:
    event.listen(EvidenceObject.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in EVIDENCE_IMMUTABLE_SQLITE:
    event.listen(EvidenceObject.__table__, "after_create", DDL(_stmt).execute_if(dialect="sqlite"))

# ---------- model providers (docs/adr/0005-provider-contract-and-egress.md, R-17 to R-21) ----------
# Rows are never deleted (D-14): an allow-list entry is disabled, not removed; the egress log is append-only.

class ProviderAllowEntry(Base):
    """An admin-approved (provider, model) pair. ``egress_class`` is copied from adapter code when the entry is
    created and must still match it at call time; ``max_data_class`` is the most sensitive data class it may
    receive."""
    __tablename__ = "provider_allow_entries"
    __table_args__ = (UniqueConstraint("provider_id", "model"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(200))
    model_digest: Mapped[str | None] = mapped_column(String(100))        # required for live adapters later (R-21)
    egress_class: Mapped[str] = mapped_column(String(24))                # contract.EgressClass
    max_data_class: Mapped[str] = mapped_column(String(16))              # contract.DataClass
    ceiling_reason: Mapped[str] = mapped_column(Text, default="")        # why a cloud ceiling was raised
    status: Mapped[str] = mapped_column(String(16), default="enabled")   # enabled | disabled
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ProviderEgressSetting(Base):
    """Global switch for third-party cloud providers: one row (id 1) once an admin has changed it. No row means
    off (R-17)."""
    __tablename__ = "provider_egress_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    third_party_cloud_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ModelEgressLog(Base):
    """One row per model-call decision (R-18): identifiers and codes only. There is deliberately no text or JSON
    column, so no prompt, response or error message can be stored here (tests/test_providers.py). Written in its
    own committed transaction; an allowed call writes ``dispatched`` before any data leaves, then ``completed`` or
    ``failed``, linked by ``request_id``."""
    __tablename__ = "model_egress_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    request_id: Mapped[str] = mapped_column(String(32), index=True)
    provider_id: Mapped[str | None] = mapped_column(String(64))          # NULL if the caller's value was malformed
    model: Mapped[str | None] = mapped_column(String(200))               # NULL if the caller's value was malformed
    egress_class: Mapped[str | None] = mapped_column(String(24))         # NULL for an unknown provider
    data_class: Mapped[str | None] = mapped_column(String(16))           # NULL if missing or unknown
    outcome: Mapped[str] = mapped_column(String(16))                     # refused | dispatched | completed | failed
    reason: Mapped[str | None] = mapped_column(String(32))               # gateway.REASONS
    integration_mode: Mapped[str | None] = mapped_column(String(16))     # simulated | test | live
    allow_entry_id: Mapped[int | None] = mapped_column(ForeignKey("provider_allow_entries.id"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    actor_kind: Mapped[str | None] = mapped_column(String(16))
    channel: Mapped[str | None] = mapped_column(String(16))


# ---------- workflow engine (MVP-1 slices 6 to 9; R-56 to R-64; docs/adr/0006-workflow-engine.md) ----------
# Guideline -> template -> versioned template (graph as canonical JSON) -> case instance. Nothing is deleted. A
# baselined or superseded version's content is frozen and approval rows are append-only: the service refuses the
# change and database triggers refuse UPDATE and DELETE (R-58); TRUNCATE or DROP by a database owner is not
# prevented.

VERSION_STATUSES = ("draft", "proposed", "baselined", "superseded")


class WorkflowGuideline(Base):
    """An approved process area owned by one department, with its reference citations (free text or IDs only; never
    licensed standard text). ``classification`` governs the reads of the guideline and everything under it (R-74)."""
    __tablename__ = "workflow_guidelines"
    __table_args__ = (
        CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                        name="ck_workflow_guidelines_classification"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    references: Mapped[list] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    classification: Mapped[str] = mapped_column(String(16), default="internal", server_default="internal")


class WorkflowTemplate(Base):
    __tablename__ = "workflow_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    guideline_id: Mapped[int] = mapped_column(ForeignKey("workflow_guidelines.id"))
    title: Mapped[str] = mapped_column(String(200))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class WorkflowTemplateVersion(Base):
    """One version of a template. ``graph_json`` is the canonical JSON of the node and edge graph; ``digest`` is set
    on submission (``qms_os.workflow.digest``). Editable only while ``draft``."""
    __tablename__ = "workflow_template_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version_no", name="uq_workflow_template_versions_no"),
        CheckConstraint("status IN ('draft', 'proposed', 'baselined', 'superseded')",
                        name="ck_workflow_template_versions_status"),
        CheckConstraint("origin IN ('manual', 'proposal', 'finding')", name="ck_workflow_template_versions_origin"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("workflow_templates.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    graph_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    digest: Mapped[str | None] = mapped_column(String(64))
    origin: Mapped[str] = mapped_column(String(16), default="manual")
    origin_ref: Mapped[int | None] = mapped_column(Integer)                 # finding id or proposal id
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    effective_date: Mapped[date | None] = mapped_column(Date)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class WorkflowApproval(Base):
    """One decision on a proposed version, bound to the digest the approver confirmed (R-32, R-59). Append-only."""
    __tablename__ = "workflow_approvals"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="ck_workflow_approvals_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("workflow_template_versions.id"))
    decision: Mapped[str] = mapped_column(String(16))
    digest: Mapped[str] = mapped_column(String(64))
    effective_date: Mapped[date | None] = mapped_column(Date)
    validator_version: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(500))
    decided_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# The same statements as migration 0e0fc698155b (PostgreSQL); SQLite test and demo databases get theirs here.
WORKFLOW_IMMUTABLE_PG = (
    "CREATE FUNCTION workflow_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'workflow rows are immutable (R-58)'; END $$",
    "CREATE FUNCTION workflow_version_frozen() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF OLD.status = 'baselined' AND NEW.status = 'superseded' AND NEW.superseded_at IS NOT NULL "
    "AND NEW.template_id = OLD.template_id AND NEW.version_no = OLD.version_no AND NEW.title = OLD.title "
    "AND NEW.graph_json = OLD.graph_json AND NEW.digest = OLD.digest "
    "AND NEW.effective_date IS NOT DISTINCT FROM OLD.effective_date THEN RETURN NEW; END IF; "
    "RAISE EXCEPTION 'a baselined or superseded workflow version is frozen (R-58)'; END $$",
    "CREATE TRIGGER workflow_version_frozen BEFORE UPDATE ON workflow_template_versions FOR EACH ROW "
    "WHEN (OLD.status IN ('baselined', 'superseded')) EXECUTE FUNCTION workflow_version_frozen()",
    "CREATE TRIGGER workflow_versions_no_delete BEFORE DELETE ON workflow_template_versions FOR EACH ROW "
    "EXECUTE FUNCTION workflow_rows_immutable()",
    "CREATE TRIGGER workflow_approvals_immutable BEFORE UPDATE OR DELETE ON workflow_approvals FOR EACH ROW "
    "EXECUTE FUNCTION workflow_rows_immutable()",
)
WORKFLOW_IMMUTABLE_SQLITE = (
    "CREATE TRIGGER workflow_version_frozen BEFORE UPDATE ON workflow_template_versions "
    "WHEN OLD.status IN ('baselined', 'superseded') AND NOT (OLD.status = 'baselined' AND NEW.status = 'superseded' "
    "AND NEW.superseded_at IS NOT NULL AND NEW.template_id = OLD.template_id AND NEW.version_no = OLD.version_no "
    "AND NEW.title = OLD.title AND NEW.graph_json = OLD.graph_json AND NEW.digest = OLD.digest "
    "AND NEW.effective_date IS OLD.effective_date) "
    "BEGIN SELECT RAISE(ABORT, 'a baselined or superseded workflow version is frozen (R-58)'); END",
    "CREATE TRIGGER workflow_versions_no_delete BEFORE DELETE ON workflow_template_versions "
    "BEGIN SELECT RAISE(ABORT, 'workflow_template_versions rows are immutable (R-58)'); END",
    "CREATE TRIGGER workflow_approvals_no_update BEFORE UPDATE ON workflow_approvals "
    "BEGIN SELECT RAISE(ABORT, 'workflow_approvals rows are immutable (R-58)'); END",
    "CREATE TRIGGER workflow_approvals_no_delete BEFORE DELETE ON workflow_approvals "
    "BEGIN SELECT RAISE(ABORT, 'workflow_approvals rows are immutable (R-58)'); END",
)
# Attached to workflow_approvals, which is created after workflow_template_versions (foreign key order).
for _stmt in WORKFLOW_IMMUTABLE_PG:
    event.listen(WorkflowApproval.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in WORKFLOW_IMMUTABLE_SQLITE:
    event.listen(WorkflowApproval.__table__, "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


class WorkflowCase(Base):
    """A case instance (MVP-1 slice 8; R-61): pinned to one baselined version, which never changes on its own; it
    changes only through an approved migration (``workflow_case_migrations``)."""
    __tablename__ = "workflow_cases"
    __table_args__ = (CheckConstraint("status IN ('running', 'closed')", name="ck_workflow_cases_status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("workflow_templates.id"))
    version_id: Mapped[int] = mapped_column(ForeignKey("workflow_template_versions.id"))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="running")
    start_date: Mapped[date] = mapped_column(Date)
    assignments: Mapped[dict] = mapped_column(JSON, default=dict)          # QMS role -> person id
    started_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class WorkflowCaseMigration(Base):
    """A request to move a case to a newer baselined version, and its decision. Once decided, the row cannot change,
    and no row is deleted (database triggers, R-61)."""
    __tablename__ = "workflow_case_migrations"
    __table_args__ = (
        CheckConstraint("decision IN ('pending', 'approved', 'rejected')", name="ck_workflow_case_migrations_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("workflow_cases.id"))
    from_version_id: Mapped[int] = mapped_column(ForeignKey("workflow_template_versions.id"))
    to_version_id: Mapped[int] = mapped_column(ForeignKey("workflow_template_versions.id"))
    reason: Mapped[str] = mapped_column(String(500))
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    decision: Mapped[str] = mapped_column(String(16), default="pending")
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_reason: Mapped[str | None] = mapped_column(String(500))


# The same statements as migration 08e8ac87f38c (PostgreSQL; the function comes from migration 0e0fc698155b).
CASE_MIGRATIONS_IMMUTABLE_PG = (
    "CREATE TRIGGER workflow_case_migrations_decided BEFORE UPDATE ON workflow_case_migrations FOR EACH ROW "
    "WHEN (OLD.decision <> 'pending') EXECUTE FUNCTION workflow_rows_immutable()",
    "CREATE TRIGGER workflow_case_migrations_no_delete BEFORE DELETE ON workflow_case_migrations FOR EACH ROW "
    "EXECUTE FUNCTION workflow_rows_immutable()",
)
CASE_MIGRATIONS_IMMUTABLE_SQLITE = (
    "CREATE TRIGGER workflow_case_migrations_decided BEFORE UPDATE ON workflow_case_migrations "
    "WHEN OLD.decision <> 'pending' "
    "BEGIN SELECT RAISE(ABORT, 'a decided case migration is immutable (R-61)'); END",
    "CREATE TRIGGER workflow_case_migrations_no_delete BEFORE DELETE ON workflow_case_migrations "
    "BEGIN SELECT RAISE(ABORT, 'workflow_case_migrations rows are immutable (R-61)'); END",
)
for _stmt in CASE_MIGRATIONS_IMMUTABLE_PG:
    event.listen(WorkflowCaseMigration.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in CASE_MIGRATIONS_IMMUTABLE_SQLITE:
    event.listen(WorkflowCaseMigration.__table__, "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


class WorkflowProposal(Base):
    """A natural-language workflow request turned into a structured graph by rules (MVP-1 slice 9; R-33, R-62). Unknown
    facts stay ``"?"`` in the graph and are listed as questions. It can only become a draft version; it never submits
    or baselines anything. The request text is stored here and never copied into an audit event."""
    __tablename__ = "workflow_proposals"
    __table_args__ = (CheckConstraint("status IN ('open', 'drafted')", name="ck_workflow_proposals_status"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    request_text: Mapped[str] = mapped_column(Text)
    rule: Mapped[str | None] = mapped_column(String(32))
    graph_json: Mapped[str | None] = mapped_column(Text)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    questions: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="open")
    version_id: Mapped[int | None] = mapped_column(ForeignKey("workflow_template_versions.id"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# ---------- controlled documents (MVP-2 slices 1 and 2; ADR 0009 (b) and (g); R-85, R-86, R-93) ----------
# QMS OS owns documents and their revisions. Rows are never deleted (D-14). Triggers (below, and migration
# b7d41e9a2c63 for PostgreSQL) let a document change only from active to obsolete, freeze an approved, superseded or
# obsolete revision (the only changes allowed are approved -> superseded and approved -> obsolete), and refuse UPDATE
# and DELETE of approval rows and of decided obsoletions. They do not stop TRUNCATE or DROP by a database owner.

DOC_CLASSIFICATION_CHECK = "classification IN ('public', 'internal', 'confidential')"


class Document(Base):
    """A controlled document. ``doc_ref`` is free text (D-09: no format validation). Reads go through
    ``services/access.py`` (resource kind ``document``, R-93)."""
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(DOC_CLASSIFICATION_CHECK, name="ck_documents_classification"),
        CheckConstraint("status IN ('active', 'obsolete')", name="ck_documents_status"),
        UniqueConstraint("doc_ref", name="uq_documents_doc_ref"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    doc_ref: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    owning_department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    classification: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    obsoleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DocumentRevision(Base):
    """One revision of a document. Status is exactly draft, approved, superseded or obsolete (R-85); submission is
    recorded within ``draft`` (``submitted_digest``, ``submitted_at``). ``evidence_sha256`` names the original."""
    __tablename__ = "document_revisions"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'approved', 'superseded', 'obsolete')",
                        name="ck_document_revisions_status"),
        CheckConstraint(DOC_CLASSIFICATION_CHECK, name="ck_document_revisions_classification"),
        CheckConstraint("expiry_date IS NULL OR expiry_date > effective_date", name="ck_document_revisions_expiry"),
        CheckConstraint("length(evidence_sha256) = 64", name="ck_document_revisions_evidence_sha256"),
        UniqueConstraint("document_id", "revision_label", name="uq_document_revisions_label"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    revision_label: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    effective_date: Mapped[date | None] = mapped_column(Date)          # required to submit
    expiry_date: Mapped[date | None] = mapped_column(Date)
    classification: Mapped[str] = mapped_column(String(16))
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(128))
    submitted_digest: Mapped[str | None] = mapped_column(String(64))
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    superseded_by_revision_id: Mapped[int | None] = mapped_column(ForeignKey("document_revisions.id"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class DocumentRevisionApproval(Base):
    """The digest-bound approval of one revision (R-86; one per revision). Append-only."""
    __tablename__ = "document_revision_approvals"
    __table_args__ = (UniqueConstraint("revision_id", name="uq_document_revision_approvals_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    digest: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    effective_date: Mapped[date] = mapped_column(Date)


class DocumentGrant(Base):
    """What every person with QMS ``role`` may read of the controlled documents: documents (and revisions) classified
    at or below ``max_classification`` (R-93). Role ceilings only: no department or project scope in MVP-2."""
    __tablename__ = "document_grants"
    __table_args__ = (
        CheckConstraint("role IN ('MA', 'AUDITOR', 'AUDITEE', 'MD', 'VIEWER')", name="ck_document_grants_role"),
        CheckConstraint("max_classification IN ('public', 'internal', 'confidential')",
                        name="ck_document_grants_max_classification"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    max_classification: Mapped[str] = mapped_column(String(16))
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DocumentObsoletion(Base):
    """A proposal to obsolete a document, by its process owner, and its digest-bound approval by a different
    qualified person (R-86). One per document; immutable once approved."""
    __tablename__ = "document_obsoletions"
    __table_args__ = (UniqueConstraint("document_id", name="uq_document_obsoletions_document"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    reason: Mapped[str] = mapped_column(String(500))
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    proposed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    digest: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# The same statements as migration b7d41e9a2c63 (PostgreSQL), in the same order; SQLite gets its own below. Attached
# to the table each trigger is on (trigger functions to ``documents``, which the other tables reference).
_DOC_REVISION_CONTENT_SAME = (
    "NEW.document_id = OLD.document_id AND NEW.revision_label = OLD.revision_label "
    "AND NEW.effective_date IS NOT DISTINCT FROM OLD.effective_date "
    "AND NEW.expiry_date IS NOT DISTINCT FROM OLD.expiry_date AND NEW.classification = OLD.classification "
    "AND NEW.evidence_sha256 = OLD.evidence_sha256 AND NEW.mime_type = OLD.mime_type "
    "AND NEW.submitted_digest IS NOT DISTINCT FROM OLD.submitted_digest AND NEW.created_by_id = OLD.created_by_id")
DOCUMENTS_IMMUTABLE_PG = (
    "CREATE FUNCTION document_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'document rows are immutable (R-85)'; END $$",
    "CREATE FUNCTION document_frozen() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF OLD.status = 'active' AND NEW.status = 'obsolete' AND NEW.obsoleted_at IS NOT NULL "
    "AND NEW.doc_ref = OLD.doc_ref AND NEW.title = OLD.title AND NEW.owning_department_id = OLD.owning_department_id "
    "AND NEW.classification = OLD.classification AND NEW.created_by_id = OLD.created_by_id THEN RETURN NEW; END IF; "
    "RAISE EXCEPTION 'a document changes only from active to obsolete (R-85)'; END $$",
    "CREATE FUNCTION document_revision_frozen() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF OLD.status = 'approved' AND ((NEW.status = 'superseded' AND NEW.superseded_by_revision_id IS NOT NULL) "
    "OR (NEW.status = 'obsolete' AND NEW.superseded_by_revision_id IS NOT DISTINCT FROM "
    "OLD.superseded_by_revision_id)) AND " + _DOC_REVISION_CONTENT_SAME + " THEN RETURN NEW; END IF; "
    "RAISE EXCEPTION 'an approved, superseded or obsolete document revision is frozen (R-85)'; END $$",
    "CREATE TRIGGER document_frozen BEFORE UPDATE ON documents FOR EACH ROW EXECUTE FUNCTION document_frozen()",
    "CREATE TRIGGER documents_no_delete BEFORE DELETE ON documents FOR EACH ROW "
    "EXECUTE FUNCTION document_rows_immutable()",
    "CREATE TRIGGER document_revision_frozen BEFORE UPDATE ON document_revisions FOR EACH ROW "
    "WHEN (OLD.status IN ('approved', 'superseded', 'obsolete')) EXECUTE FUNCTION document_revision_frozen()",
    "CREATE TRIGGER document_revisions_no_delete BEFORE DELETE ON document_revisions FOR EACH ROW "
    "EXECUTE FUNCTION document_rows_immutable()",
    "CREATE TRIGGER document_revision_approvals_immutable BEFORE UPDATE OR DELETE ON document_revision_approvals "
    "FOR EACH ROW EXECUTE FUNCTION document_rows_immutable()",
    "CREATE TRIGGER document_obsoletions_decided BEFORE UPDATE ON document_obsoletions FOR EACH ROW "
    "WHEN (OLD.approved_at IS NOT NULL) EXECUTE FUNCTION document_rows_immutable()",
    "CREATE TRIGGER document_obsoletions_no_delete BEFORE DELETE ON document_obsoletions FOR EACH ROW "
    "EXECUTE FUNCTION document_rows_immutable()",
)
_SQLITE_ABORT = "BEGIN SELECT RAISE(ABORT, '{}'); END"
DOCUMENTS_IMMUTABLE_SQLITE = (
    "CREATE TRIGGER document_frozen BEFORE UPDATE ON documents WHEN NOT (OLD.status = 'active' "
    "AND NEW.status = 'obsolete' AND NEW.obsoleted_at IS NOT NULL AND NEW.doc_ref = OLD.doc_ref "
    "AND NEW.title = OLD.title AND NEW.owning_department_id = OLD.owning_department_id "
    "AND NEW.classification = OLD.classification AND NEW.created_by_id = OLD.created_by_id) "
    + _SQLITE_ABORT.format("a document changes only from active to obsolete (R-85)"),
    "CREATE TRIGGER documents_no_delete BEFORE DELETE ON documents "
    + _SQLITE_ABORT.format("documents rows are immutable (R-85)"),
    "CREATE TRIGGER document_revision_frozen BEFORE UPDATE ON document_revisions "
    "WHEN OLD.status IN ('approved', 'superseded', 'obsolete') AND NOT (OLD.status = 'approved' "
    "AND ((NEW.status = 'superseded' AND NEW.superseded_by_revision_id IS NOT NULL) "
    "OR (NEW.status = 'obsolete' AND NEW.superseded_by_revision_id IS OLD.superseded_by_revision_id)) AND "
    + _DOC_REVISION_CONTENT_SAME.replace("IS NOT DISTINCT FROM", "IS") + ") "
    + _SQLITE_ABORT.format("an approved, superseded or obsolete document revision is frozen (R-85)"),
    "CREATE TRIGGER document_revisions_no_delete BEFORE DELETE ON document_revisions "
    + _SQLITE_ABORT.format("document_revisions rows are immutable (R-85)"),
    "CREATE TRIGGER document_revision_approvals_no_update BEFORE UPDATE ON document_revision_approvals "
    + _SQLITE_ABORT.format("document_revision_approvals rows are immutable (R-85)"),
    "CREATE TRIGGER document_revision_approvals_no_delete BEFORE DELETE ON document_revision_approvals "
    + _SQLITE_ABORT.format("document_revision_approvals rows are immutable (R-85)"),
    "CREATE TRIGGER document_obsoletions_decided BEFORE UPDATE ON document_obsoletions "
    "WHEN OLD.approved_at IS NOT NULL " + _SQLITE_ABORT.format("a decided obsoletion is immutable (R-86)"),
    "CREATE TRIGGER document_obsoletions_no_delete BEFORE DELETE ON document_obsoletions "
    + _SQLITE_ABORT.format("document_obsoletions rows are immutable (R-86)"),
)


def _trigger_table(stmt: str):
    """The table a trigger statement is on; trigger functions go with ``documents``, which is created first."""
    import re
    m = re.search(r" ON ([a-z_]+) ", stmt)
    name = m.group(1) if m else "documents"
    return Base.metadata.tables[name]


for _stmt in DOCUMENTS_IMMUTABLE_PG:
    event.listen(_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in DOCUMENTS_IMMUTABLE_SQLITE:
    event.listen(_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- ingestion, chunks and the retrieval index (MVP-2 slice 3; ADR 0009 (a), (c); R-83, R-88, R-94) ----------
# One ``document_ingestions`` row per revision and ingester version holds the SHA-256 of the revision text (it is not
# stored on ``document_revisions``, whose approved rows are frozen, R-85). ``document_chunks`` rows are immutable;
# re-chunking with a new ingester version writes new rows. On PostgreSQL ``document_chunks`` also has
# ``search_vector``, a stored ``tsvector`` (configuration ``simple``) with a GIN index, created by migration
# c4e8a1f05b27 only: the SQLite suite cannot hold it, so it is listed in ``PG_ONLY_SCHEMA`` and left out of the models.
# ``retrieval_index_entries`` records what each adapter has indexed; ``remove_revision`` sets ``removed_at`` (index
# only: chunks and originals stay).

PG_ONLY_SCHEMA = frozenset({("column", "document_chunks.search_vector"), ("index", "ix_document_chunks_search_vector")})


class DocumentIngestion(Base):
    __tablename__ = "document_ingestions"
    __table_args__ = (
        UniqueConstraint("revision_id", "ingester_version", name="uq_document_ingestions_revision_version"),
        CheckConstraint("length(text_sha256) = 64", name="ck_document_ingestions_text_sha256"),
        CheckConstraint("chunk_count >= 0", name="ck_document_ingestions_chunk_count"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    ingester_version: Mapped[str] = mapped_column(String(32))
    text_sha256: Mapped[str] = mapped_column(String(64))
    text_length: Mapped[int] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class DocumentChunk(Base):
    """One passage of a revision text: the half-open span [char_start, char_end) in code points and the SHA-256 of
    exactly that text (R-88). ``page`` is null for text, Markdown and DOCX sources."""
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("revision_id", "ingester_version", "ordinal", name="uq_document_chunks_ordinal"),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="ck_document_chunks_span"),
        CheckConstraint("length(sha256) = 64", name="ck_document_chunks_sha256"),
        CheckConstraint("page IS NULL OR page >= 1", name="ck_document_chunks_page"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    ingester_version: Mapped[str] = mapped_column(String(32))
    ordinal: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(300))
    page: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))


class RetrievalIndexEntry(Base):
    """A revision indexed by one adapter (``index_revision``); ``removed_at`` set by ``remove_revision``."""
    __tablename__ = "retrieval_index_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    adapter_id: Mapped[str] = mapped_column(String(32))
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    ingester_version: Mapped[str] = mapped_column(String(32))
    indexed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


CHUNKS_IMMUTABLE_PG = (
    "CREATE TRIGGER document_ingestions_immutable BEFORE UPDATE OR DELETE ON document_ingestions FOR EACH ROW "
    "EXECUTE FUNCTION document_rows_immutable()",
    "CREATE TRIGGER document_chunks_immutable BEFORE UPDATE OR DELETE ON document_chunks FOR EACH ROW "
    "EXECUTE FUNCTION document_rows_immutable()",
)
CHUNKS_IMMUTABLE_SQLITE = tuple(
    f"CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table} "
    + _SQLITE_ABORT.format(f"{table} rows are immutable (R-85, R-88)")
    for table in ("document_ingestions", "document_chunks") for op in ("UPDATE", "DELETE"))
for _stmt in CHUNKS_IMMUTABLE_PG:
    event.listen(_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in CHUNKS_IMMUTABLE_SQLITE:
    event.listen(_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- the agent-channel contract and the chat simulator (MVP-2 slice 6; ADR 0009 (e); R-90, R-91, R-100) ----
# One row per answered inbound event: the idempotency record. A repeat of (channel, event_id) from the same principal
# with the same request returns ``response`` and writes no audit event. The question text is not stored, only the
# SHA-256 of the canonical request (R-100). Rows are immutable (triggers below; not TRUNCATE or DROP, as R-52).

class AgentChannelEvent(Base):
    __tablename__ = "agent_channel_events"
    __table_args__ = (
        UniqueConstraint("channel", "event_id", name="uq_agent_channel_events_event"),
        CheckConstraint("integration_mode IN ('simulated')", name="ck_agent_channel_events_mode"),
        CheckConstraint("policy_status IN ('answered', 'no_authorised_source', 'held')",
                        name="ck_agent_channel_events_status"),
        CheckConstraint("length(request_sha256) = 64", name="ck_agent_channel_events_request_sha256"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(128))
    channel_message_id: Mapped[str] = mapped_column(String(128))
    session_id: Mapped[str] = mapped_column(String(128))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    agent_profile_id: Mapped[int | None] = mapped_column(ForeignKey("agent_profiles.id"))
    request_sha256: Mapped[str] = mapped_column(String(64))
    response_id: Mapped[str] = mapped_column(String(64))
    trace_id: Mapped[str] = mapped_column(String(64))
    policy_status: Mapped[str] = mapped_column(String(32))
    integration_mode: Mapped[str] = mapped_column(String(16))
    response: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# The same statements as migration d2a7c4e91f06 (PostgreSQL); SQLite gets its own.
AGENT_CHANNEL_IMMUTABLE_PG = (
    "CREATE FUNCTION agent_channel_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'agent channel events are immutable (R-100)'; END $$",
    "CREATE TRIGGER agent_channel_events_immutable BEFORE UPDATE OR DELETE ON agent_channel_events FOR EACH ROW "
    "EXECUTE FUNCTION agent_channel_rows_immutable()",
)
AGENT_CHANNEL_IMMUTABLE_SQLITE = tuple(
    f"CREATE TRIGGER agent_channel_events_no_{op.lower()} BEFORE {op} ON agent_channel_events "
    + _SQLITE_ABORT.format("agent_channel_events rows are immutable (R-100)")
    for op in ("UPDATE", "DELETE"))
for _stmt in AGENT_CHANNEL_IMMUTABLE_PG:
    event.listen(AgentChannelEvent.__table__, "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in AGENT_CHANNEL_IMMUTABLE_SQLITE:
    event.listen(AgentChannelEvent.__table__, "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- Hermes role profiles and the skill registry (MVP-2 slice 7; ADR 0009 (f); R-92, R-101) ----------
# Governed records only: nothing here installs, loads or runs a skill, and no grant, ceiling or allowed-revision
# computation reads these tables (services/access.py, retrieval/service.py; tested by mutation in
# tests/test_skills.py). A skill version's manifest is stored as the canonical JSON it was digested from
# (``manifest_json``) and never changes; a version moves only proposed -> reviewed -> approved -> retired. A superseded
# or obsolete source revision adds a ``skill_review_flags`` row and leaves the version unchanged. Rows are never
# deleted (D-14). Triggers below (and migration e5b19c3a7d42 for PostgreSQL); they do not stop TRUNCATE or DROP by a
# database owner (as R-52).

GOVERNED_STATUS_CHECK = "status IN ('proposed', 'reviewed', 'approved', 'retired')"
CLASS_CHECK_VALUES = "('public', 'internal', 'confidential')"


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("skill_key", name="uq_skills_skill_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    skill_key: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class SkillVersion(Base):
    """One version of a skill with its manifest (ADR 0009 (f)). ``digest`` is the SHA-256 of ``manifest_json``'s
    canonical content (``qms_os/skills/digest.py``); the key columns repeat manifest values for referential checks."""
    __tablename__ = "skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "version_no", name="uq_skill_versions_version"),
        CheckConstraint(GOVERNED_STATUS_CHECK, name="ck_skill_versions_status"),
        CheckConstraint(f"allowed_data_class IN {CLASS_CHECK_VALUES}", name="ck_skill_versions_data_class"),
        CheckConstraint("length(digest) = 64", name="ck_skill_versions_digest"),
        CheckConstraint("version_no >= 1", name="ck_skill_versions_version_no"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skills.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    manifest_json: Mapped[str] = mapped_column(Text)
    process_owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    source_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    source_revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    allowed_data_class: Mapped[str] = mapped_column(String(16))
    review_due: Mapped[date] = mapped_column(Date)
    digest: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    superseded_by_version_id: Mapped[int | None] = mapped_column(ForeignKey("skill_versions.id"))


class SkillVersionApproval(Base):
    """The process owner's digest-bound approval of one skill version (R-92, as R-86). Append-only."""
    __tablename__ = "skill_version_approvals"
    __table_args__ = (UniqueConstraint("skill_version_id", name="uq_skill_version_approvals_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    skill_version_id: Mapped[int] = mapped_column(ForeignKey("skill_versions.id"))
    digest: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class SkillReviewFlag(Base):
    """A skill version flagged for review because its source revision was superseded or made obsolete. The version
    itself is not changed. Append-only."""
    __tablename__ = "skill_review_flags"
    __table_args__ = (
        UniqueConstraint("skill_version_id", "source_revision_id", "reason", name="uq_skill_review_flags_flag"),
        CheckConstraint("reason IN ('source_superseded', 'source_obsolete')", name="ck_skill_review_flags_reason"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    skill_version_id: Mapped[int] = mapped_column(ForeignKey("skill_versions.id"))
    source_revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    reason: Mapped[str] = mapped_column(String(32))
    flagged_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AgentRoleProfile(Base):
    """A versioned Hermes role profile (``quality``, ``project`` or, R-150, ``complaint_intake``): purpose,
    data-class ceiling and the approved skill versions it may use (``agent_role_profile_skills``). ``digest`` covers
    all of them."""
    __tablename__ = "agent_role_profiles"
    __table_args__ = (
        UniqueConstraint("profile_key", "version_no", name="uq_agent_role_profiles_version"),
        CheckConstraint("profile_key IN ('quality', 'project', 'complaint_intake')",
                        name="ck_agent_role_profiles_key"),
        CheckConstraint(GOVERNED_STATUS_CHECK, name="ck_agent_role_profiles_status"),
        CheckConstraint(f"max_classification IN {CLASS_CHECK_VALUES}",
                        name="ck_agent_role_profiles_max_classification"),
        CheckConstraint("length(digest) = 64", name="ck_agent_role_profiles_digest"),
        CheckConstraint("version_no >= 1", name="ck_agent_role_profiles_version_no"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_key: Mapped[str] = mapped_column(String(16))
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    purpose: Mapped[str] = mapped_column(String(1000))
    max_classification: Mapped[str] = mapped_column(String(16))
    digest: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    superseded_by_profile_id: Mapped[int | None] = mapped_column(ForeignKey("agent_role_profiles.id"))


class AgentRoleProfileSkill(Base):
    """A skill version a role profile may use; written with the profile and never changed."""
    __tablename__ = "agent_role_profile_skills"
    __table_args__ = (UniqueConstraint("role_profile_id", "skill_version_id", name="uq_agent_role_profile_skills"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role_profile_id: Mapped[int] = mapped_column(ForeignKey("agent_role_profiles.id"))
    skill_version_id: Mapped[int] = mapped_column(ForeignKey("skill_versions.id"))


class AgentRoleProfileApproval(Base):
    """The quality representative's digest-bound approval of one role profile version (R-101). Append-only."""
    __tablename__ = "agent_role_profile_approvals"
    __table_args__ = (UniqueConstraint("role_profile_id", name="uq_agent_role_profile_approvals_profile"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role_profile_id: Mapped[int] = mapped_column(ForeignKey("agent_role_profiles.id"))
    digest: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AgentProfileAttachment(Base):
    """An approved role profile attached to an enrolled agent by an org admin. Attaching is refused when the
    profile's ceiling is wider than the agent's (it can only narrow). At most one active attachment per agent;
    detaching sets ``detached_at`` and nothing else changes."""
    __tablename__ = "agent_profile_attachments"
    __table_args__ = (
        Index("uq_agent_profile_attachments_active_agent", "agent_profile_id", unique=True,
              postgresql_where=text("detached_at IS NULL"), sqlite_where=text("detached_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_profile_id: Mapped[int] = mapped_column(ForeignKey("agent_profiles.id"))
    role_profile_id: Mapped[int] = mapped_column(ForeignKey("agent_role_profiles.id"))
    attached_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    attached_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    detached_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    detached_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


SKILL_TABLES = ("skills", "skill_versions", "skill_version_approvals", "skill_review_flags", "agent_role_profiles",
                "agent_role_profile_skills", "agent_role_profile_approvals", "agent_profile_attachments")

# What may change on an update. A version or profile: only the status steps proposed -> reviewed (reviewer set),
# reviewed -> approved, approved -> retired (retired_at, and the successor when superseded); every other column equal.
_SKILL_VERSION_SAME = (
    "NEW.skill_id = OLD.skill_id AND NEW.version_no = OLD.version_no AND NEW.manifest_json = OLD.manifest_json "
    "AND NEW.process_owner_id = OLD.process_owner_id AND NEW.source_document_id = OLD.source_document_id "
    "AND NEW.source_revision_id = OLD.source_revision_id AND NEW.allowed_data_class = OLD.allowed_data_class "
    "AND NEW.review_due = OLD.review_due AND NEW.digest = OLD.digest AND NEW.created_by_id = OLD.created_by_id "
    "AND NEW.created_at = OLD.created_at")
_ROLE_PROFILE_SAME = (
    "NEW.profile_key = OLD.profile_key AND NEW.version_no = OLD.version_no AND NEW.purpose = OLD.purpose "
    "AND NEW.max_classification = OLD.max_classification AND NEW.digest = OLD.digest "
    "AND NEW.created_by_id = OLD.created_by_id AND NEW.created_at = OLD.created_at")


def _governed_steps(successor: str) -> str:
    return (
        "((OLD.status = 'proposed' AND NEW.status = 'reviewed' AND OLD.reviewed_by_id IS NULL "
        "AND NEW.reviewed_by_id IS NOT NULL AND NEW.reviewed_at IS NOT NULL AND NEW.retired_at IS NULL "
        f"AND NEW.{successor} IS NULL) "
        "OR (OLD.status = 'reviewed' AND NEW.status = 'approved' AND NEW.reviewed_by_id = OLD.reviewed_by_id "
        f"AND NEW.reviewed_at = OLD.reviewed_at AND NEW.retired_at IS NULL AND NEW.{successor} IS NULL) "
        "OR (OLD.status = 'approved' AND NEW.status = 'retired' AND NEW.reviewed_by_id = OLD.reviewed_by_id "
        f"AND NEW.reviewed_at = OLD.reviewed_at AND NEW.retired_at IS NOT NULL AND OLD.{successor} IS NULL))")


_ATTACHMENT_DETACH = (
    "OLD.detached_at IS NULL AND NEW.detached_at IS NOT NULL AND NEW.detached_by_id IS NOT NULL "
    "AND NEW.agent_profile_id = OLD.agent_profile_id AND NEW.role_profile_id = OLD.role_profile_id "
    "AND NEW.attached_by_id = OLD.attached_by_id AND NEW.attached_at = OLD.attached_at")

SKILLS_IMMUTABLE_PG = (
    "CREATE FUNCTION skill_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'skill registry rows are immutable (R-92)'; END $$",
    "CREATE FUNCTION skill_version_steps() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF " + _SKILL_VERSION_SAME + " AND " + _governed_steps("superseded_by_version_id") + " THEN RETURN NEW; "
    "END IF; RAISE EXCEPTION 'a skill version changes only proposed, reviewed, approved, retired (R-92)'; END $$",
    "CREATE FUNCTION agent_role_profile_steps() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF " + _ROLE_PROFILE_SAME + " AND " + _governed_steps("superseded_by_profile_id") + " THEN RETURN NEW; "
    "END IF; RAISE EXCEPTION 'a role profile changes only proposed, reviewed, approved, retired (R-92)'; END $$",
    "CREATE FUNCTION agent_profile_attachment_detach() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF " + _ATTACHMENT_DETACH + " THEN RETURN NEW; END IF; "
    "RAISE EXCEPTION 'an attachment changes only by being detached (R-101)'; END $$",
    "CREATE TRIGGER skills_immutable BEFORE UPDATE OR DELETE ON skills FOR EACH ROW "
    "EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER skill_version_steps BEFORE UPDATE ON skill_versions FOR EACH ROW "
    "EXECUTE FUNCTION skill_version_steps()",
    "CREATE TRIGGER skill_versions_no_delete BEFORE DELETE ON skill_versions FOR EACH ROW "
    "EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER skill_version_approvals_immutable BEFORE UPDATE OR DELETE ON skill_version_approvals "
    "FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER skill_review_flags_immutable BEFORE UPDATE OR DELETE ON skill_review_flags FOR EACH ROW "
    "EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER agent_role_profile_steps BEFORE UPDATE ON agent_role_profiles FOR EACH ROW "
    "EXECUTE FUNCTION agent_role_profile_steps()",
    "CREATE TRIGGER agent_role_profiles_no_delete BEFORE DELETE ON agent_role_profiles FOR EACH ROW "
    "EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER agent_role_profile_skills_immutable BEFORE UPDATE OR DELETE ON agent_role_profile_skills "
    "FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER agent_role_profile_approvals_immutable BEFORE UPDATE OR DELETE ON agent_role_profile_approvals "
    "FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()",
    "CREATE TRIGGER agent_profile_attachment_detach BEFORE UPDATE ON agent_profile_attachments FOR EACH ROW "
    "EXECUTE FUNCTION agent_profile_attachment_detach()",
    "CREATE TRIGGER agent_profile_attachments_no_delete BEFORE DELETE ON agent_profile_attachments FOR EACH ROW "
    "EXECUTE FUNCTION skill_rows_immutable()",
)


def _sqlite(expr: str) -> str:
    """The SQLite form of a permitted-update condition. ``COALESCE(..., 0)``: a comparison with NULL counts as not
    permitted, so ``WHEN NOT`` fires (a NULL ``WHEN`` would let the update through)."""
    return "COALESCE((" + expr.replace("IS NOT DISTINCT FROM", "IS") + "), 0)"


SKILLS_IMMUTABLE_SQLITE = (
    *(f"CREATE TRIGGER {t}_no_{op.lower()} BEFORE {op} ON {t} "
      + _SQLITE_ABORT.format(f"{t} rows are immutable (R-92)")
      for t in ("skills", "skill_version_approvals", "skill_review_flags", "agent_role_profile_skills",
                "agent_role_profile_approvals") for op in ("UPDATE", "DELETE")),
    "CREATE TRIGGER skill_version_steps BEFORE UPDATE ON skill_versions WHEN NOT ("
    + _sqlite(_SKILL_VERSION_SAME + " AND " + _governed_steps("superseded_by_version_id")) + ") "
    + _SQLITE_ABORT.format("a skill version changes only proposed, reviewed, approved, retired (R-92)"),
    "CREATE TRIGGER skill_versions_no_delete BEFORE DELETE ON skill_versions "
    + _SQLITE_ABORT.format("skill_versions rows are immutable (R-92)"),
    "CREATE TRIGGER agent_role_profile_steps BEFORE UPDATE ON agent_role_profiles WHEN NOT ("
    + _sqlite(_ROLE_PROFILE_SAME + " AND " + _governed_steps("superseded_by_profile_id")) + ") "
    + _SQLITE_ABORT.format("a role profile changes only proposed, reviewed, approved, retired (R-92)"),
    "CREATE TRIGGER agent_role_profiles_no_delete BEFORE DELETE ON agent_role_profiles "
    + _SQLITE_ABORT.format("agent_role_profiles rows are immutable (R-92)"),
    "CREATE TRIGGER agent_profile_attachment_detach BEFORE UPDATE ON agent_profile_attachments WHEN NOT ("
    + _sqlite(_ATTACHMENT_DETACH) + ") " + _SQLITE_ABORT.format("an attachment changes only by being detached (R-101)"),
    "CREATE TRIGGER agent_profile_attachments_no_delete BEFORE DELETE ON agent_profile_attachments "
    + _SQLITE_ABORT.format("agent_profile_attachments rows are immutable (R-101)"),
)


def _skill_trigger_table(stmt: str):
    import re
    m = re.search(r" ON ([a-z_]+) ", stmt)
    # trigger functions go with ``users``, which every skill registry table references and so is created first
    return Base.metadata.tables[m.group(1) if m and not stmt.startswith("CREATE FUNCTION") else "users"]


for _stmt in SKILLS_IMMUTABLE_PG:
    event.listen(_skill_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in SKILLS_IMMUTABLE_SQLITE:
    event.listen(_skill_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- the simulated voice channel (MVP-3 slice 1; ADR 0010 (a) to (d); R-104 B, R-105 B, R-107 A, R-115) ----
# Synthetic fixtures only, integration mode ``simulated``. A channel user id (numeric, as Telegram's user ids) is
# enrolled for one person by the operator on the host; identity is never taken from a display name. One
# ``voice_events`` row per inbound voice message (unique per channel and update id, and per channel and event id):
# its original is in the evidence store by hash; ``receipt`` is the response replayed for a repeated update. One
# ``voice_transcripts`` row per transcript version: version 1 is the recogniser's, ``unverified``; confirmation and
# correction (slice 2, R-108) add versions and never change a row. Rows are immutable (triggers below; not TRUNCATE
# or DROP by a database owner, as R-52); an enrolment changes only by being revoked once.

def _digits_only(column: str) -> str:
    """SQL that is the empty string when ``column`` holds only 0-9 (portable: SQLite has no regex)."""
    for c in "0123456789":
        column = f"replace({column}, '{c}', '')"
    return column


VOICE_CHANNEL_USER_ID_CHECK = f"length(channel_user_id) BETWEEN 1 AND 20 AND {_digits_only('channel_user_id')} = ''"


class VoiceChannelEnrolment(Base):
    __tablename__ = "voice_channel_enrolments"
    __table_args__ = (
        CheckConstraint(VOICE_CHANNEL_USER_ID_CHECK, name="ck_voice_channel_enrolments_user_id"),
        Index("uq_voice_channel_enrolments_active_user", "channel", "channel_user_id", unique=True,
              postgresql_where=text("revoked_at IS NULL"), sqlite_where=text("revoked_at IS NULL")),
        Index("uq_voice_channel_enrolments_active_person", "channel", "person_id", unique=True,
              postgresql_where=text("revoked_at IS NULL"), sqlite_where=text("revoked_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(32))
    channel_user_id: Mapped[str] = mapped_column(String(20))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    enrolled_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoke_reason: Mapped[str | None] = mapped_column(String(200))


class VoiceEvent(Base):
    __tablename__ = "voice_events"
    __table_args__ = (
        UniqueConstraint("channel", "event_id", name="uq_voice_events_event"),
        UniqueConstraint("channel", "channel_message_id", name="uq_voice_events_update"),
        CheckConstraint("integration_mode IN ('simulated')", name="ck_voice_events_mode"),
        CheckConstraint("length(request_sha256) = 64", name="ck_voice_events_request_sha256"),
        CheckConstraint("duration_ms BETWEEN 1 AND 60000", name="ck_voice_events_duration"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(128))
    channel_message_id: Mapped[str] = mapped_column(String(128))       # the update id
    session_id: Mapped[str] = mapped_column(String(128))
    enrolment_id: Mapped[int] = mapped_column(ForeignKey("voice_channel_enrolments.id"))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    audio_sha256: Mapped[str] = mapped_column(ForeignKey("evidence_objects.sha256"))
    audio_mime: Mapped[str] = mapped_column(String(128))
    duration_ms: Mapped[int] = mapped_column(Integer)                  # declared by the channel; not measured
    request_sha256: Mapped[str] = mapped_column(String(64))
    integration_mode: Mapped[str] = mapped_column(String(16))
    receipt: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class VoiceTranscript(Base):
    __tablename__ = "voice_transcripts"
    __table_args__ = (
        UniqueConstraint("voice_event_id", "version_no", name="uq_voice_transcripts_version"),
        CheckConstraint("status IN ('unverified', 'confirmed', 'corrected')", name="ck_voice_transcripts_status"),
        CheckConstraint("integration_mode IN ('simulated')", name="ck_voice_transcripts_mode"),
        CheckConstraint("data_class IN ('public', 'internal', 'confidential')", name="ck_voice_transcripts_class"),
        CheckConstraint("(status = 'unverified' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                        "(status <> 'unverified' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL)",
                        name="ck_voice_transcripts_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    voice_event_id: Mapped[int] = mapped_column(ForeignKey("voice_events.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    previous_id: Mapped[int | None] = mapped_column(ForeignKey("voice_transcripts.id"))
    audio_sha256: Mapped[str] = mapped_column(ForeignKey("evidence_objects.sha256"))
    provider_id: Mapped[str] = mapped_column(String(64))
    provider_version: Mapped[str] = mapped_column(String(64))
    integration_mode: Mapped[str] = mapped_column(String(16))
    data_class: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(String(500))
    confidences: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


VOICE_TABLES = ("voice_channel_enrolments", "voice_events", "voice_transcripts")
_ENROLMENT_REVOKE = (
    "OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND NEW.channel = OLD.channel "
    "AND NEW.channel_user_id = OLD.channel_user_id AND NEW.person_id = OLD.person_id "
    "AND NEW.enrolled_at = OLD.enrolled_at")
# The same statements as migration a7e3c5d29f14 (PostgreSQL); SQLite gets its own.
VOICE_IMMUTABLE_PG = (
    "CREATE FUNCTION voice_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'voice channel rows are immutable (R-115)'; END $$",
    "CREATE FUNCTION voice_enrolment_revoke() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
    "IF " + _ENROLMENT_REVOKE + " THEN RETURN NEW; END IF; "
    "RAISE EXCEPTION 'a voice channel enrolment changes only by being revoked (R-115)'; END $$",
    "CREATE TRIGGER voice_events_immutable BEFORE UPDATE OR DELETE ON voice_events FOR EACH ROW "
    "EXECUTE FUNCTION voice_rows_immutable()",
    "CREATE TRIGGER voice_transcripts_immutable BEFORE UPDATE OR DELETE ON voice_transcripts FOR EACH ROW "
    "EXECUTE FUNCTION voice_rows_immutable()",
    "CREATE TRIGGER voice_channel_enrolments_no_delete BEFORE DELETE ON voice_channel_enrolments FOR EACH ROW "
    "EXECUTE FUNCTION voice_rows_immutable()",
    "CREATE TRIGGER voice_channel_enrolment_revoke BEFORE UPDATE ON voice_channel_enrolments FOR EACH ROW "
    "EXECUTE FUNCTION voice_enrolment_revoke()",
)
VOICE_IMMUTABLE_SQLITE = (
    *(f"CREATE TRIGGER {t}_no_{op.lower()} BEFORE {op} ON {t} "
      + _SQLITE_ABORT.format(f"{t} rows are immutable (R-115)")
      for t in ("voice_events", "voice_transcripts") for op in ("UPDATE", "DELETE")),
    "CREATE TRIGGER voice_channel_enrolments_no_delete BEFORE DELETE ON voice_channel_enrolments "
    + _SQLITE_ABORT.format("voice_channel_enrolments rows are immutable (R-115)"),
    "CREATE TRIGGER voice_channel_enrolment_revoke BEFORE UPDATE ON voice_channel_enrolments WHEN NOT ("
    + _sqlite(_ENROLMENT_REVOKE) + ") "
    + _SQLITE_ABORT.format("a voice channel enrolment changes only by being revoked (R-115)"),
)
for _stmt in VOICE_IMMUTABLE_PG:
    event.listen(_skill_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
for _stmt in VOICE_IMMUTABLE_SQLITE:
    event.listen(_skill_trigger_table(_stmt), "after_create", DDL(_stmt).execute_if(dialect="sqlite"))


# ---------- complaints and CAPAs (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146) ----------
# Written only by ``complaints/service.py``, one signed-in human's transition at a time: each changes the record's
# status and fields, raises its ``version`` by one and adds one ``work_item_transitions`` row in the same transaction
# (unique per item and version, so two writers with the same expected version cannot both commit). Nothing is deleted
# (D-14). No trigger (as R-143, R-144): that a record changes only through a transition and that a transition row is
# never updated are rules of the application and its tests. The audit module's ``corrective_actions`` is unchanged.

WORK_ITEM_STATES = ("'detected', 'triaged', 'proposed', 'evidence_checked', 'human_review', 'approved', "
                    "'rejected', 'executed', 'independently_verified', 'closed', 'rework', 'blocked'")
WORK_ITEM_BLOCKABLE = ("'detected', 'triaged', 'proposed', 'evidence_checked', 'human_review', 'approved', "
                       "'rejected', 'executed', 'independently_verified', 'rework'")


def _work_item_checks(table: str) -> tuple:
    return (
        CheckConstraint(f"status IN ({WORK_ITEM_STATES})", name=f"ck_{table}_status"),
        CheckConstraint("version >= 1", name=f"ck_{table}_version"),
        CheckConstraint("(status = 'blocked' AND blocked_from IS NOT NULL AND "
                        f"blocked_from IN ({WORK_ITEM_BLOCKABLE})) OR "
                        "(status <> 'blocked' AND blocked_from IS NULL)", name=f"ck_{table}_blocked"),
    )


class Complaint(Base):
    """A customer complaint (R-135 A): registered by a signed-in person with at least one evidence link
    (``complaint_evidence``), then moved through the section 9 states by humans only (``complaints/service.py``). It may
    raise CAPAs; it closes only after independent verification and once every CAPA it raised is closed."""
    __tablename__ = "complaints"
    __table_args__ = _work_item_checks("complaints")
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    summary: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    proposal: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    blocked_from: Mapped[str | None] = mapped_column(String(24))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Capa(Base):
    """A corrective and preventive action raised from a complaint (R-135 A), with the same states and rules: its
    owner, its approver and its independent verifier are three different people; it closes only after independent
    verification."""
    __tablename__ = "capas"
    __table_args__ = _work_item_checks("capas")
    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(ForeignKey("complaints.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    summary: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    proposal: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    blocked_from: Mapped[str | None] = mapped_column(String(24))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ComplaintEvidence(Base):
    """One link from a complaint to the evidence it rests on, fixed at registration: a stored mail message, a chat
    simulator event, a voice event or a document revision, with the SHA-256 that pins its content. A link grants
    nothing: the evidence is still read only through its own rule."""
    __tablename__ = "complaint_evidence"
    __table_args__ = (
        UniqueConstraint("complaint_id", "kind", "ref_id", name="uq_complaint_evidence_link"),
        CheckConstraint("kind IN ('mail_message', 'channel_event', 'voice_event', 'document_revision')",
                        name="ck_complaint_evidence_kind"),
        CheckConstraint("length(sha256) = 64", name="ck_complaint_evidence_sha256"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(ForeignKey("complaints.id"))
    kind: Mapped[str] = mapped_column(String(24))
    ref_id: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))


class ComplaintMailSource(Base):
    """The mail proposal a person accepted into this complaint (MVP-4 slice 11; R-151): one per complaint, and one
    complaint per proposal (unique). Written only by ``complaints.service.register`` in the registration's
    transaction; never updated or deleted."""
    __tablename__ = "complaint_mail_sources"
    __table_args__ = (
        UniqueConstraint("complaint_id", name="uq_complaint_mail_sources_complaint"),
        UniqueConstraint("proposal_id", name="uq_complaint_mail_sources_proposal"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(ForeignKey("complaints.id"))
    proposal_id: Mapped[int] = mapped_column(ForeignKey("mail_proposals.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class WorkItemTransition(Base):
    """One human transition of a complaint or a CAPA (section 9): the actor, the authority they acted on, the time,
    the expected version and the resulting one, the digest of the record they confirmed, the exact payload (canonical
    JSON) and its digest, and the digest of the record it left. ``register`` (a complaint) and ``raise`` (a CAPA)
    start at expected version 0; every other row continues its item's versions one by one."""
    __tablename__ = "work_item_transitions"
    __table_args__ = (
        UniqueConstraint("item_kind", "item_id", "version", name="uq_work_item_transitions_version"),
        CheckConstraint("item_kind IN ('complaint', 'capa')", name="ck_work_item_transitions_kind"),
        CheckConstraint("authority IN ('registrant', 'MA', 'owner', 'verifier')",
                        name="ck_work_item_transitions_authority"),
        CheckConstraint("version = expected_version + 1", name="ck_work_item_transitions_version"),
        CheckConstraint("(expected_version = 0 AND action IN ('register', 'raise') AND from_status IS NULL "
                        "AND confirmed_digest IS NULL) OR (expected_version >= 1 AND action NOT IN ('register', "
                        "'raise') AND from_status IS NOT NULL AND confirmed_digest IS NOT NULL)",
                        name="ck_work_item_transitions_start"),
        CheckConstraint("length(payload_digest) = 64 AND length(result_digest) = 64",
                        name="ck_work_item_transitions_digests"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    item_kind: Mapped[str] = mapped_column(String(16))
    item_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    expected_version: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    authority: Mapped[str] = mapped_column(String(16))
    machine: Mapped[str] = mapped_column(String(16))
    confirmed_digest: Mapped[str | None] = mapped_column(String(64))
    payload_json: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64))
    result_digest: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# ---------- external message drafts and the outbox (MVP-4 slice 7; ADR 0011 (k); R-136 A, R-147) ----------
# Written only by ``drafts/service.py`` (drafts, their actions and the outbox row of an approval) and
# ``drafts/outbox.py`` (delivery). A draft changes only through an action, which raises its ``version`` by one and adds
# one ``message_draft_actions`` row in the same transaction (unique per draft and version). Approval writes the one
# outbox row of the draft in the same transaction. Nothing is deleted (D-14). No trigger (as R-143, R-144, R-146):
# that a draft changes only through an action and that action and delivery rows are never updated are rules of the
# application and its tests. The audit module's ``notifications`` is unchanged.

class MessageDraft(Base):
    """An external message draft (R-136 A): the exact message one person would send (``sender_id``, from their own
    address), written by that person or by their agent, sent only after that person approved its exact digest with a
    fresh step-up. ``recipients`` and ``attachments`` are sorted JSON lists (addresses; SHA-256 of evidence objects);
    ``in_reply_to`` is the SHA-256 of the mail original it answers, if any. ``approved`` and ``discarded`` are final,
    and only the sender decides (CHECK)."""
    __tablename__ = "message_drafts"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'approved', 'discarded')", name="ck_message_drafts_status"),
        CheckConstraint("version >= 1", name="ck_message_drafts_version"),
        CheckConstraint("(status = 'draft' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                        "(status <> 'draft' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
                        "AND decided_by_id = sender_id)", name="ck_message_drafts_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    from_address: Mapped[str] = mapped_column(String(200))
    recipients: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    attachments: Mapped[str] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(ForeignKey("evidence_objects.sha256"))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MessageDraftAction(Base):
    """One action on a draft: who (the person, or their agent for ``create`` and ``revise`` only: CHECK), the expected
    and resulting version, the digest confirmed (none for ``create``), and the draft's canonical content and digest
    after the action."""
    __tablename__ = "message_draft_actions"
    __table_args__ = (
        UniqueConstraint("draft_id", "version", name="uq_message_draft_actions_version"),
        CheckConstraint("action IN ('create', 'revise', 'approve', 'discard')", name="ck_message_draft_actions_action"),
        CheckConstraint("version = expected_version + 1", name="ck_message_draft_actions_version"),
        CheckConstraint("(expected_version = 0 AND action = 'create' AND confirmed_digest IS NULL) OR "
                        "(expected_version >= 1 AND action <> 'create' AND confirmed_digest IS NOT NULL)",
                        name="ck_message_draft_actions_start"),
        CheckConstraint("(actor_kind = 'person' AND agent_id IS NULL) OR (actor_kind = 'agent' AND agent_id IS NOT "
                        "NULL AND action IN ('create', 'revise'))", name="ck_message_draft_actions_actor"),
        CheckConstraint("length(digest) = 64", name="ck_message_draft_actions_digest"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("message_drafts.id"))
    action: Mapped[str] = mapped_column(String(16))
    expected_version: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    actor_kind: Mapped[str] = mapped_column(String(8))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent_profiles.id"))
    confirmed_digest: Mapped[str | None] = mapped_column(String(64))
    content_json: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ComplaintReply(Base):
    """The complaint a reply draft answers (MVP-4 slice 11; R-151): one complaint per draft (unique). Written only by
    ``complaints/journey.py`` in the transaction that creates the draft; never updated or deleted. The link grants
    nothing: the draft is still read and decided only by its person (R-147), and the message holds no trace of it."""
    __tablename__ = "complaint_replies"
    __table_args__ = (
        UniqueConstraint("draft_id", name="uq_complaint_replies_draft"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    complaint_id: Mapped[int] = mapped_column(ForeignKey("complaints.id"))
    draft_id: Mapped[int] = mapped_column(ForeignKey("message_drafts.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class OutboxMessage(Base):
    """The outbox row of one approved draft (spec section 9, transactional outbox): the exact envelope approved and its
    digest, written with the approval in one transaction; one per draft (unique). Delivery records the sender's mode
    (``simulated`` only: CHECK) and the external message id the sender returned, once."""
    __tablename__ = "outbox"
    __table_args__ = (
        UniqueConstraint("draft_id", name="uq_outbox_draft"),
        UniqueConstraint("idempotency_key", name="uq_outbox_idempotency_key"),
        CheckConstraint("status IN ('pending', 'delivered')", name="ck_outbox_status"),
        CheckConstraint("(status = 'pending' AND delivered_at IS NULL AND external_message_id IS NULL AND "
                        "sender_mode IS NULL) OR (status = 'delivered' AND delivered_at IS NOT NULL AND "
                        "external_message_id IS NOT NULL AND sender_mode = 'simulated')", name="ck_outbox_delivery"),
        CheckConstraint("length(digest) = 64 AND length(idempotency_key) = 64", name="ck_outbox_hashes"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("message_drafts.id"))
    draft_version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    envelope_json: Mapped[str] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    approved_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16))
    sender_mode: Mapped[str | None] = mapped_column(String(16))
    external_message_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class SimulatedDelivery(Base):
    """What the ``simulated`` sender recorded instead of sending (``drafts/outbox.py``): one row per idempotency key
    (unique), so a replayed delivery records nothing new and returns the same external message id. Nothing leaves the
    host."""
    __tablename__ = "simulated_deliveries"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_simulated_deliveries_key"),
        CheckConstraint("length(idempotency_key) = 64 AND length(envelope_digest) = 64",
                        name="ck_simulated_deliveries_hashes"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    external_message_id: Mapped[str] = mapped_column(String(64))
    envelope_digest: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# ---------- memory banks (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148) ----------
# QMS-owned agent memory on the database (the ``reference`` store, mode ``test``; synthetic only). A bank is named by an
# id the server derives (``memory/service.py``): one per person and role, and one shared bank of reviewed lessons. No
# trigger (as R-143, R-144, R-146, R-147): an item changes only through the service and a version row is never updated,
# rules of the application and its tests. Nothing is deleted (D-14).

MEMORY_KINDS = ("preference", "lesson", "reference")
MEMORY_SOURCE_KINDS = ("document_revision", "voice_transcript")
_MEMORY_SOURCE_CHECK = ("(source_kind IS NULL AND source_ref IS NULL) OR (source_kind IN ('document_revision', "
                        "'voice_transcript') AND source_ref IS NOT NULL)")


class MemoryItem(Base):
    """One memory item in one bank: its current version, status (``active`` is recalled, ``expired`` is not) and
    content. A personal bank's item names its person (``owner_id``); a shared lesson names none. A source, if any, is a
    document revision or a confirmed voice transcript; a mail original can never be one (CHECK)."""
    __tablename__ = "memory_items"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'expired')", name="ck_memory_items_status"),
        CheckConstraint("kind IN ('preference', 'lesson', 'reference')", name="ck_memory_items_kind"),
        CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                        name="ck_memory_items_classification"),
        CheckConstraint("version >= 1", name="ck_memory_items_version"),
        CheckConstraint(_MEMORY_SOURCE_CHECK, name="ck_memory_items_source"),
        Index("ix_memory_items_bank", "bank_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    bank_id: Mapped[str] = mapped_column(String(120))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    classification: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    source_kind: Mapped[str | None] = mapped_column(String(32))
    source_ref: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MemoryItemVersion(Base):
    """One version of a memory item, kept for ever: the action that made it (``write``, ``correct``, ``expire``,
    ``restore``), who (the person, or their agent for ``write`` only: CHECK; for the shared bank, the reviewer who
    approved the lesson proposal named), the expected and resulting version, the digest confirmed (none for
    ``write``), and the item's canonical content and digest after the action."""
    __tablename__ = "memory_item_versions"
    __table_args__ = (
        UniqueConstraint("item_id", "version", name="uq_memory_item_versions_version"),
        CheckConstraint("action IN ('write', 'correct', 'expire', 'restore')", name="ck_memory_item_versions_action"),
        CheckConstraint("version = expected_version + 1", name="ck_memory_item_versions_version"),
        CheckConstraint("(expected_version = 0 AND action = 'write' AND confirmed_digest IS NULL) OR "
                        "(expected_version >= 1 AND action <> 'write' AND confirmed_digest IS NOT NULL)",
                        name="ck_memory_item_versions_start"),
        CheckConstraint("(actor_kind = 'person' AND agent_id IS NULL) OR (actor_kind = 'agent' AND agent_id IS NOT "
                        "NULL AND action = 'write' AND lesson_id IS NULL)", name="ck_memory_item_versions_actor"),
        CheckConstraint("length(digest) = 64", name="ck_memory_item_versions_digest"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("memory_items.id"))
    action: Mapped[str] = mapped_column(String(16))
    expected_version: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    actor_kind: Mapped[str] = mapped_column(String(8))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent_profiles.id"))
    lesson_id: Mapped[int | None] = mapped_column(ForeignKey("memory_lesson_proposals.id"))
    confirmed_digest: Mapped[str | None] = mapped_column(String(64))
    content_json: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MemoryLessonProposal(Base):
    """A proposed change to the shared lessons bank: ``add`` a lesson, or ``correct``, ``expire`` or ``restore`` one
    (the item and the digest it had when read). Proposed by a person or their agent; decided once, by a person other
    than the proposer (CHECK); approval writes the shared bank in the same transaction."""
    __tablename__ = "memory_lesson_proposals"
    __table_args__ = (
        CheckConstraint("action IN ('add', 'correct', 'expire', 'restore')", name="ck_memory_lessons_action"),
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="ck_memory_lessons_status"),
        CheckConstraint("classification IS NULL OR classification IN ('public', 'internal')",
                        name="ck_memory_lessons_classification"),
        CheckConstraint("(action = 'add' AND item_id IS NULL AND item_digest IS NULL AND text IS NOT NULL AND "
                        "classification IS NOT NULL) OR (action = 'correct' AND item_id IS NOT NULL AND item_digest IS "
                        "NOT NULL AND text IS NOT NULL AND classification IS NOT NULL) OR (action IN ('expire', "
                        "'restore') AND item_id IS NOT NULL AND item_digest IS NOT NULL AND text IS NULL AND "
                        "classification IS NULL AND source_kind IS NULL)", name="ck_memory_lessons_shape"),
        CheckConstraint(_MEMORY_SOURCE_CHECK, name="ck_memory_lessons_source"),
        CheckConstraint("(proposer_kind = 'person' AND agent_id IS NULL) OR (proposer_kind = 'agent' AND agent_id IS "
                        "NOT NULL)", name="ck_memory_lessons_proposer"),
        CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                        "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                        "decided_by_id <> proposed_by_id)", name="ck_memory_lessons_decision"),
        CheckConstraint("length(digest) = 64", name="ck_memory_lessons_digest"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[str] = mapped_column(String(16))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("memory_items.id"))
    item_digest: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[str | None] = mapped_column(String(16))
    source_kind: Mapped[str | None] = mapped_column(String(32))
    source_ref: Mapped[str | None] = mapped_column(String(64))
    proposer_kind: Mapped[str] = mapped_column(String(8))
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    agent_id: Mapped[int | None] = mapped_column(ForeignKey("agent_profiles.id"))
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


# ---------- vault export (MVP-4 slice 9; ADR 0011 (h); R-133 A, R-149) ----------
# Derived notes for one agent and the hand edits read back from them. Never QMS authority: nothing reads these to
# answer, retrieve, approve or grant. Synthetic only.

class VaultNote(Base):
    """The last export of one revision's note to one vault: its bytes (``content``, the base of a later hand edit) and
    their SHA-256, and the SHA-256 of the last edited file already read back. The row stays when the note is removed;
    whether a note may be exported or read is always decided afresh."""
    __tablename__ = "vault_notes"
    __table_args__ = (
        UniqueConstraint("vault_id", "revision_id", name="uq_vault_notes_revision"),
        CheckConstraint("length(note_sha256) = 64", name="ck_vault_notes_sha256"),
        Index("ix_vault_notes_agent", "agent_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    vault_id: Mapped[str] = mapped_column(String(64))
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent_profiles.id"))
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    note_sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    handled_sha256: Mapped[str | None] = mapped_column(String(64))
    exported_at: Mapped[datetime] = mapped_column(UTCDateTime)


class VaultNoteProposal(Base):
    """A hand edit of a vault note, read back: what changed (``delta``), never applied to a document. A file has no
    signed author, so the row names the vault's person, not an editor. Decided once, by someone else (CHECK)."""
    __tablename__ = "vault_note_proposals"
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="ck_vault_note_proposals_status"),
        CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                        name="ck_vault_note_proposals_classification"),
        CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                        "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                        "decided_by_id <> person_id)", name="ck_vault_note_proposals_decision"),
        CheckConstraint("length(digest) = 64", name="ck_vault_note_proposals_digest"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    vault_id: Mapped[str] = mapped_column(String(64))
    agent_id: Mapped[int] = mapped_column(ForeignKey("agent_profiles.id"))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    revision_id: Mapped[int] = mapped_column(ForeignKey("document_revisions.id"))
    base_sha256: Mapped[str] = mapped_column(String(64))
    edited_sha256: Mapped[str] = mapped_column(String(64))
    delta: Mapped[str] = mapped_column(Text)
    classification: Mapped[str] = mapped_column(String(16))
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ConnectorVersion(Base):
    """One version of a connector's exact configuration and its approval up the reporting line (MVP-4 slices 13 and 14a;
    ADR 0011 (e), ADR 0012 (2) and (3); R-153, R-155, R-156, R-160). ``config_json`` is the canonical configuration,
    holding the secret's name and never its value; nothing writes to it after the proposal (a change is a new version).
    ``calendar_json`` keeps the time zone, working week, holidays and use limit the proposal started with. Approved by
    someone other than the proposer (CHECK); at most one approved version per connector (partial unique index); every
    status but ``proposed`` and ``approved`` is final. A version of slice 13 has no ``proposer_position_id``: it is
    history and is never usable (OC-6). ``checked_at`` is the moment up to which the passing of time and every change of
    a right have been looked at (``connectors/authority.py``)."""
    __tablename__ = "connector_versions"
    __table_args__ = (
        UniqueConstraint("connector", "version", name="uq_connector_versions_version"),
        CheckConstraint("status IN ('proposed', 'approved', 'superseded', 'revoked', 'rejected', 'lapsed', 'void')",
                        name="ck_connector_versions_status"),
        CheckConstraint("version >= 1", name="ck_connector_versions_version"),
        CheckConstraint("length(digest) = 64", name="ck_connector_versions_digest"),
        CheckConstraint("approved_by_id <> proposed_by_id", name="ck_connector_versions_two_people"),
        CheckConstraint("(status = 'proposed' AND approved_by_id IS NULL AND ended_by_id IS NULL AND ended_at IS "
                        "NULL) OR (status = 'approved' AND approved_by_id IS NOT NULL AND ended_by_id IS NULL AND "
                        "ended_at IS NULL) OR (status = 'superseded' AND ended_by_id IS NOT NULL AND ended_at IS NOT "
                        "NULL) OR (status = 'revoked' AND approved_by_id IS NOT NULL AND ended_by_id IS NOT NULL AND "
                        "ended_at IS NOT NULL) OR (status = 'rejected' AND approved_by_id IS NULL AND ended_by_id IS "
                        "NOT NULL AND ended_at IS NOT NULL AND ended_by_id <> proposed_by_id AND rejection_reason IS "
                        "NOT NULL) OR (status = 'lapsed' AND ended_by_id IS NULL AND ended_at IS NOT NULL AND "
                        "end_reason IS NOT NULL) OR (status = 'void' AND approved_by_id IS NULL AND ended_by_id IS "
                        "NULL AND ended_at IS NOT NULL AND end_reason IS NOT NULL)",
                        name="ck_connector_versions_decision"),
        CheckConstraint("(approved_by_id IS NULL) = (approved_at IS NULL)",
                        name="ck_connector_versions_approval"),
        CheckConstraint("(proposer_position_id IS NULL AND calendar_json IS NULL AND checked_at IS NULL AND "
                        "approving_position_id IS NULL) OR (proposer_position_id IS NOT NULL AND calendar_json IS "
                        "NOT NULL AND checked_at IS NOT NULL AND (approving_position_id IS NULL) = (approved_at IS "
                        "NULL))",
                        name="ck_connector_versions_route"),
        CheckConstraint("(approving_position_id IS NULL AND approved_as_deputy IS NULL AND use_by IS NULL AND "
                        "confirmed_by_id IS NULL AND activated_by_id IS NULL) OR (approving_position_id IS NOT NULL "
                        "AND approved_as_deputy IS NOT NULL AND use_by IS NOT NULL)",
                        name="ck_connector_versions_given"),
        CheckConstraint("(confirmed_by_id IS NULL AND confirmed_at IS NULL) OR (confirmed_by_id IS NOT NULL AND "
                        "confirmed_at IS NOT NULL AND approved_as_deputy AND confirmed_by_id <> proposed_by_id)",
                        name="ck_connector_versions_confirmation"),
        CheckConstraint("(activated_by_id IS NULL AND activated_at IS NULL) OR (activated_by_id IS NOT NULL AND "
                        "activated_at IS NOT NULL AND activated_at < use_by)",
                        name="ck_connector_versions_activation"),
        Index("uq_connector_versions_approved", "connector", unique=True,
              postgresql_where=text("status = 'approved'"), sqlite_where=text("status = 'approved'")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    connector: Mapped[str] = mapped_column(String(32))
    version: Mapped[int]
    config_json: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    proposed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    proposer_position_id: Mapped[int | None] = mapped_column(ForeignKey("org_positions.id"))
    calendar_json: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    approving_position_id: Mapped[int | None] = mapped_column(ForeignKey("org_positions.id"))
    approved_as_deputy: Mapped[bool | None] = mapped_column(Boolean)
    use_by: Mapped[datetime | None] = mapped_column(UTCDateTime)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))      # the holder, for a deputy
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    activated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    end_reason: Mapped[str | None] = mapped_column(String(32))                       # a code: lapsed or void
    rejection_reason: Mapped[str | None] = mapped_column(String(500))                # the approver's words


class ConnectorApprovalStep(Base):
    """One position on the route of a proposal, nearest first, with its limit; fixed when it is proposed (R-155).
    The next step starts at the moment the one before it ended."""
    __tablename__ = "connector_approval_steps"
    __table_args__ = (
        UniqueConstraint("version_id", "ordinal", name="uq_connector_approval_steps_ordinal"),
        UniqueConstraint("version_id", "position_id", name="uq_connector_approval_steps_position"),
        CheckConstraint("ordinal >= 1 AND limit_days BETWEEN 1 AND 30", name="ck_connector_approval_steps_numbers"),
        CheckConstraint("(started_at IS NULL AND due_at IS NULL AND ended_at IS NULL AND outcome IS NULL AND "
                        "decided_by_id IS NULL AND as_deputy IS NULL) OR (started_at IS NOT NULL AND due_at IS NOT "
                        "NULL AND (outcome IS NULL) = (ended_at IS NULL) AND ((outcome IN ('approved', 'rejected') "
                        "AND decided_by_id IS NOT NULL AND as_deputy IS NOT NULL) OR ((outcome IS NULL OR outcome IN "
                        "('passed_over', 'ran_out', 'ended')) AND decided_by_id IS NULL AND as_deputy IS NULL)))",
                        name="ck_connector_approval_steps_outcome"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("connector_versions.id"))
    ordinal: Mapped[int]
    position_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    limit_days: Mapped[int]                                                # working days
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    outcome: Mapped[str | None] = mapped_column(String(16))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    as_deputy: Mapped[bool | None] = mapped_column(Boolean)


class ConnectorPause(Base):
    """An approved connector stands still from ``paused_at``, because its approver lost the right, until the holder of
    the approving position approves the same digest again (R-156). At most one open pause for a version."""
    __tablename__ = "connector_pauses"
    __table_args__ = (
        CheckConstraint("(resumed_by_id IS NULL) = (resumed_at IS NULL)",
                        name="ck_connector_pauses_resumed"),
        Index("uq_connector_pauses_open", "version_id", unique=True,
              postgresql_where=text("resumed_at IS NULL"), sqlite_where=text("resumed_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("connector_versions.id"))
    reason: Mapped[str] = mapped_column(String(32))
    paused_at: Mapped[datetime] = mapped_column(UTCDateTime)
    resumed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# ---------- organisation structure (MVP-4 slice 13b; ADR 0012 (1); R-154, R-158) ----------
# Every dated row is in force from ``starts_at`` until the earlier of ``ends_at`` (its planned end) and ``closed_at``
# (when it was ended or replaced). ``closed_at`` is set once; nothing else in the row ever changes and no row is
# deleted (triggers below). ``qms_os/structure`` holds the rules; no title is known to the code.

class OrgStructure(Base):
    """The one structure of the installation: its version, the two time limits, the working week and the time zone
    (empty until the organisation has saved them). Every writer locks this row first, so changes run one after the
    other."""
    __tablename__ = "org_structure"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_org_structure_one"),
        CheckConstraint("version >= 1", name="ck_org_structure_version"),
        CheckConstraint("(step_limit_days IS NULL AND use_limit_days IS NULL AND working_week IS NULL) OR "
                        "(step_limit_days IS NOT NULL AND use_limit_days IS NOT NULL AND working_week IS NOT NULL AND "
                        "step_limit_days BETWEEN 1 AND 30 AND use_limit_days BETWEEN 1 AND 30 AND "
                        "length(working_week) = 7 AND working_week <> '0000000')", name="ck_org_structure_limits"),
        CheckConstraint("time_zone IS NULL OR (step_limit_days IS NOT NULL AND length(time_zone) BETWEEN 1 AND 64)",
                        name="ck_org_structure_time_zone"),
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    version: Mapped[int]
    step_limit_days: Mapped[int | None]                                    # working days
    use_limit_days: Mapped[int | None]                                     # calendar days
    working_week: Mapped[str | None] = mapped_column(String(7))            # Monday first; 1 is a working day
    time_zone: Mapped[str | None] = mapped_column(String(64))              # an IANA name (MVP-4 slice 14a, R-160)


class OrgPosition(Base):
    """A position. ``topmost`` is the one active position with nobody above it (partial unique index)."""
    __tablename__ = "org_positions"
    __table_args__ = (
        CheckConstraint("step_limit_days BETWEEN 1 AND 30", name="ck_org_positions_step_limit"),
        CheckConstraint("closed_at IS NULL OR NOT topmost", name="ck_org_positions_topmost_open"),
        Index("uq_org_positions_topmost", "topmost", unique=True, postgresql_where=text("topmost"),
              sqlite_where=text("topmost")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    topmost: Mapped[bool] = mapped_column(Boolean)
    step_limit_days: Mapped[int | None]                                    # its own limit, or the organisation's
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrgReportingLine(Base):
    """The position above a position; at most one is current (partial unique index)."""
    __tablename__ = "org_reporting_lines"
    __table_args__ = (
        CheckConstraint("position_id <> above_id", name="ck_org_reporting_lines_not_itself"),
        Index("uq_org_reporting_lines_current", "position_id", unique=True,
              postgresql_where=text("closed_at IS NULL"), sqlite_where=text("closed_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    above_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrgPositionHolder(Base):
    """A person who holds a position between two moments. One holder at a time: the service refuses an overlap under
    the structure's lock; the index is the second line for two holdings without an end."""
    __tablename__ = "org_position_holders"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_org_position_holders_dates"),
        CheckConstraint("closed_at < ends_at", name="ck_org_position_holders_closed"),
        Index("uq_org_position_holders_open", "position_id", unique=True,
              postgresql_where=text("ends_at IS NULL AND closed_at IS NULL"),
              sqlite_where=text("ends_at IS NULL AND closed_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrgPositionDeputy(Base):
    """A person who stands in for a position between two dates, with the position's own powers only."""
    __tablename__ = "org_position_deputies"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_org_position_deputies_dates"),
        CheckConstraint("closed_at < ends_at", name="ck_org_position_deputies_closed"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    person_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrgPositionPower(Base):
    """What a position may propose or approve. The only kind is a technical connection; never a quality subject."""
    __tablename__ = "org_position_powers"
    __table_args__ = (
        CheckConstraint("action IN ('propose', 'approve')", name="ck_org_position_powers_action"),
        CheckConstraint("kind IN ('technical_connection')", name="ck_org_position_powers_kind"),
        Index("uq_org_position_powers_current", "position_id", "action", "kind", unique=True,
              postgresql_where=text("closed_at IS NULL"), sqlite_where=text("closed_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("org_positions.id"))
    action: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(32))
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrgStructureChange(Base):
    """One proposed change, exactly as proposed (canonical JSON and digest), and its one decision by someone else."""
    __tablename__ = "org_structure_changes"
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name="ck_org_structure_changes_status"),
        CheckConstraint("length(digest) = 64", name="ck_org_structure_changes_digest"),
        CheckConstraint("decided_by_id <> proposed_by_id", name="ck_org_structure_changes_two_people"),
        CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL AND reason IS NULL) OR "
                        "(status = 'approved' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                        "reason IS NULL) OR "
                        "(status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                        "reason IS NOT NULL)", name="ck_org_structure_changes_decision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    position_id: Mapped[int | None] = mapped_column(ForeignKey("org_positions.id"))
    change_json: Mapped[str] = mapped_column(Text)
    base_version: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    proposed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(String(500))


# The same statements as migration f1a6c83d5b90 (PostgreSQL); SQLite test and demo databases get theirs here. A dated
# row may only get its ``closed_at``, once; a closed position and a decided change are frozen; nothing is deleted.
ORG_STRUCTURE_IMMUTABLE_PG = (
    "CREATE FUNCTION org_structure_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
    "$$ BEGIN RAISE EXCEPTION 'organisation structure history is immutable (R-154)'; END $$",
    "CREATE TRIGGER org_structure_no_delete BEFORE DELETE ON org_structure FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_positions_no_delete BEFORE DELETE ON org_positions FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_positions_closed BEFORE UPDATE ON org_positions FOR EACH ROW "
    "WHEN (OLD.closed_at IS NOT NULL) EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_reporting_lines_no_delete BEFORE DELETE ON org_reporting_lines FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_reporting_lines_close_only BEFORE UPDATE ON org_reporting_lines FOR EACH ROW "
    "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
    "NEW.position_id = OLD.position_id AND NEW.above_id = OLD.above_id AND NEW.starts_at = OLD.starts_at)) "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_holders_no_delete BEFORE DELETE ON org_position_holders FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_holders_close_only BEFORE UPDATE ON org_position_holders FOR EACH ROW "
    "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
    "NEW.position_id = OLD.position_id AND NEW.person_id = OLD.person_id AND NEW.starts_at = OLD.starts_at AND "
    "NEW.ends_at IS NOT DISTINCT FROM OLD.ends_at)) EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_deputies_no_delete BEFORE DELETE ON org_position_deputies FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_deputies_close_only BEFORE UPDATE ON org_position_deputies FOR EACH ROW "
    "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
    "NEW.position_id = OLD.position_id AND NEW.person_id = OLD.person_id AND NEW.starts_at = OLD.starts_at AND "
    "NEW.ends_at = OLD.ends_at)) EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_powers_no_delete BEFORE DELETE ON org_position_powers FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_position_powers_close_only BEFORE UPDATE ON org_position_powers FOR EACH ROW "
    "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
    "NEW.position_id = OLD.position_id AND NEW.action = OLD.action AND NEW.kind = OLD.kind AND "
    "NEW.starts_at = OLD.starts_at)) EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_structure_changes_no_delete BEFORE DELETE ON org_structure_changes FOR EACH ROW "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
    "CREATE TRIGGER org_structure_changes_decided BEFORE UPDATE ON org_structure_changes FOR EACH ROW "
    "WHEN (OLD.status <> 'proposed' OR NEW.kind <> OLD.kind OR NEW.change_json <> OLD.change_json OR "
    "NEW.base_version <> OLD.base_version OR NEW.digest <> OLD.digest OR "
    "NEW.proposed_by_id <> OLD.proposed_by_id OR NEW.proposed_at <> OLD.proposed_at) "
    "EXECUTE FUNCTION org_structure_rows_immutable()",
)


def _org_sqlite(statement: str) -> str:
    """The SQLite form of one of the trigger statements above: the same condition, with ``RAISE`` for the function."""
    return (statement.replace(" FOR EACH ROW", "").replace("IS NOT DISTINCT FROM", "IS")
            .replace("EXECUTE FUNCTION org_structure_rows_immutable()",
                     "BEGIN SELECT RAISE(ABORT, 'organisation structure history is immutable (R-154)'); END"))


# Each trigger is attached to its own table, so a second ``create_all`` on an existing database makes none again.
for _stmt in ORG_STRUCTURE_IMMUTABLE_PG[1:]:
    event.listen(Base.metadata.tables[_stmt.split(" ON ")[1].split()[0]], "after_create",
                 DDL(_org_sqlite(_stmt)).execute_if(dialect="sqlite"))
