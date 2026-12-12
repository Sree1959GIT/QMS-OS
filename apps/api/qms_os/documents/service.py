"""Documents, revisions, digest-bound revision approval and obsoletion (MVP-2 slices 1 and 2; ADR 0009 (b); R-85,
R-86, R-87, R-93). Synthetic fixtures only.

Authors (R-57's rule, per department): an org admin, the quality representative (``MA``) or the active head of the
document's owning department. Qualified approvers (R-56; candidates until R-4 names owners): ``MA`` or the active head
of the owning department, who did not contribute to the revision (created, edited, submitted or withdrew it), has no
delegation row and has a fresh step-up (the route's access level), confirming the digest. The digest must equal the
stored one and a fresh recomputation. Refusals roll back and record ``document.revision.approval_refused`` with
``not_qualified``, ``self``, ``delegation`` or ``digest_mismatch``.

Approving a revision marks the document's earlier approved revision ``superseded`` (``superseded_by_revision_id``
set) in the same transaction, and flags the skill versions sourced from it for review (R-92; they are not changed).
An older revision (earlier effective date) cannot replace a newer approved one.

Obsoletion: proposed by the document's process owner (the owning department's active head until R-4 names owners),
with a reason and a digest over ``document_obsoletion/1``; approved by a different qualified person with a fresh
step-up confirming that digest. Approval makes the document and its approved revision ``obsolete``. Refusals record
``document.obsoletion.approval_refused``. R-57's limit applies: one human with two accounts is not detected.

Reads (R-93, R-44): ``require_document`` and ``require_revision`` give the same 404 for a missing record and one the
caller may not read; lists leave unreadable records out and carry no count. A draft revision is read only by its
contributors, the document's authors and its qualified approvers, each within their grant.

In effect (R-87) on date *d*: status ``approved`` or ``superseded``, document ``active``, ``effective_date <= d``,
``expiry_date`` null or later than *d*, and no later approved revision of the same document with
``effective_date <= d``. At most one revision per document is in effect on any date.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..auth.permissions import holds_org_admin
from ..models import (
    AuditEvent,
    Delegation,
    Department,
    Document,
    DocumentObsoletion,
    DocumentRevision,
    DocumentRevisionApproval,
    EvidenceObject,
    User,
)
from ..rules.findings import Role
from ..services import access as ACC
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, ServiceError, log
from ..timeutil import utcnow
from .digest import obsoletion_digest, revision_digest

DOCUMENT_NOT_FOUND = "document not found"
REVISION_NOT_FOUND = "document revision not found"
HEX64 = re.compile(r"[0-9a-f]{64}")
CONTRIBUTOR_ACTIONS = ("document.revision.created", "document.revision.updated", "document.revision.submitted",
                       "document.revision.withdrawn")
DRAFT_FIELDS = {"revision_label", "effective_date", "expiry_date", "classification", "evidence_sha256"}


class Conflict(ServiceError):
    status_code = 409


# ---------- who may do what ----------

def _dept(s: Session, doc: Document) -> Department | None:
    d = s.get(Department, doc.owning_department_id)
    return d if d is not None and d.active else None


def is_process_owner(s: Session, user: User, doc: Document) -> bool:
    d = _dept(s, doc)
    return user.active and d is not None and d.head_user_id == user.id


def is_author(s: Session, user: User, doc_or_dept_id: Document | int) -> bool:
    if not user.active:
        return False
    if holds_org_admin(s, user.id) or user.role == Role.MA.value:
        return True
    dept_id = doc_or_dept_id.owning_department_id if isinstance(doc_or_dept_id, Document) else doc_or_dept_id
    d = s.get(Department, dept_id)
    return d is not None and d.active and d.head_user_id == user.id


def is_qualified_approver(s: Session, user: User, doc: Document) -> bool:
    return user.active and (user.role == Role.MA.value or is_process_owner(s, user, doc))


def contributors(s: Session, r: DocumentRevision) -> set[int]:
    ids = {r.created_by_id} | ({r.submitted_by_id} if r.submitted_by_id else set())
    ids |= set(s.scalars(select(AuditEvent.actor_id).where(
        AuditEvent.entity == "document_revision", AuditEvent.entity_id == r.id,
        AuditEvent.action.in_(CONTRIBUTOR_ACTIONS), AuditEvent.actor_id.is_not(None))))
    return ids


def has_delegation(s: Session, user_id: int) -> bool:
    return s.scalar(select(Delegation.id).where(or_(Delegation.from_user_id == user_id,
                                                    Delegation.to_user_id == user_id)).limit(1)) is not None


# ---------- reads (R-93, R-44) ----------

def can_read_document(access: ACC.AccessSet, doc: Document) -> bool:
    return ACC.decide(access, ACC.document_resource(doc))


def can_read_revision(s: Session, user: User, access: ACC.AccessSet, doc: Document, r: DocumentRevision) -> bool:
    if not ACC.decide(access, ACC.document_resource(doc, r)):
        return False
    if r.status != "draft":
        return True
    return user.id in contributors(s, r) or is_author(s, user, doc) or is_qualified_approver(s, user, doc)


def require_document(s: Session, user: User, document_id: int) -> Document:
    doc = s.get(Document, document_id)
    if doc is None or not can_read_document(ACC.effective_access(s, user), doc):
        raise NotFound(DOCUMENT_NOT_FOUND)
    return doc


def require_revision(s: Session, user: User, revision_id: int) -> tuple[Document, DocumentRevision]:
    r = s.get(DocumentRevision, revision_id)
    doc = s.get(Document, r.document_id) if r is not None else None
    if r is None or doc is None or not can_read_revision(s, user, ACC.effective_access(s, user), doc, r):
        raise NotFound(REVISION_NOT_FOUND)
    return doc, r


def readable_documents(s: Session, user: User) -> list[Document]:
    access = ACC.effective_access(s, user)
    return [d for d in s.scalars(select(Document).order_by(Document.id)) if can_read_document(access, d)]


def readable_revisions(s: Session, user: User, doc: Document) -> list[DocumentRevision]:
    access = ACC.effective_access(s, user)
    rows = s.scalars(select(DocumentRevision).where(DocumentRevision.document_id == doc.id)
                     .order_by(DocumentRevision.id))
    return [r for r in rows if can_read_revision(s, user, access, doc, r)]


# ---------- the in-effect rule (R-87) ----------

def in_effect_revision(s: Session, doc: Document, on: date) -> DocumentRevision | None:
    if doc.status != "active":
        return None
    candidates = list(s.scalars(select(DocumentRevision).where(
        DocumentRevision.document_id == doc.id, DocumentRevision.status.in_(("approved", "superseded")),
        DocumentRevision.effective_date <= on)))
    if not candidates:
        return None
    latest = max(candidates, key=lambda r: (r.effective_date, r.id))     # a later revision displaces an earlier one
    return latest if latest.expiry_date is None or latest.expiry_date > on else None


def in_effect_revision_ids(s: Session, on: date) -> dict[int, int]:
    """Document id -> the id of its revision in effect on ``on`` (documents with none are left out)."""
    out = {}
    for doc in s.scalars(select(Document).order_by(Document.id)):
        r = in_effect_revision(s, doc, on)
        if r is not None:
            out[doc.id] = r.id
    return out


# ---------- rows ----------

def document_row(s: Session, doc: Document, on: date, visible: list[DocumentRevision] | None = None) -> dict:
    current = in_effect_revision(s, doc, on)
    shown = current if current is not None and (visible is None or current in visible) else None
    return {"id": doc.id, "doc_ref": doc.doc_ref, "title": doc.title,
            "owning_department_id": doc.owning_department_id, "classification": doc.classification,
            "status": doc.status, "created_by_id": doc.created_by_id, "created_at": doc.created_at,
            "obsoleted_at": doc.obsoleted_at, "in_effect_on": on,
            "in_effect_revision_id": shown.id if shown else None}


def revision_row(r: DocumentRevision) -> dict:
    return {"id": r.id, "document_id": r.document_id, "revision_label": r.revision_label, "status": r.status,
            "submitted": r.status == "draft" and r.submitted_digest is not None,
            "effective_date": r.effective_date, "expiry_date": r.expiry_date, "classification": r.classification,
            "evidence_sha256": r.evidence_sha256, "mime_type": r.mime_type, "digest": r.submitted_digest,
            "submitted_by_id": r.submitted_by_id, "submitted_at": r.submitted_at,
            "superseded_by_revision_id": r.superseded_by_revision_id, "created_by_id": r.created_by_id,
            "created_at": r.created_at}


def obsoletion_row(o: DocumentObsoletion) -> dict:
    return {"id": o.id, "document_id": o.document_id, "revision_id": o.revision_id, "reason": o.reason,
            "proposed_by_id": o.proposed_by_id, "proposed_at": o.proposed_at, "digest": o.digest,
            "approver_id": o.approver_id, "approved_at": o.approved_at,
            "status": "approved" if o.approved_at else "proposed"}


# ---------- validation ----------

def _text(value, name: str, limit: int) -> str:
    v = value.strip() if isinstance(value, str) else ""
    if not v or len(v) > limit:
        raise RuleViolation(f"{name} must be 1 to {limit} characters")
    return v


def _classification(value) -> str:
    if value not in ACC.LEVELS:
        raise RuleViolation(f"classification must be one of {', '.join(ACC.LEVELS)}")
    return value


def _evidence(s: Session, value) -> EvidenceObject:
    row = s.get(EvidenceObject, value) if isinstance(value, str) and HEX64.fullmatch(value) else None
    if row is None:
        raise RuleViolation("evidence_sha256 must name an original already in the evidence store")
    return row


def _check_dates(r: DocumentRevision) -> None:
    if r.expiry_date is not None and (r.effective_date is None or r.expiry_date <= r.effective_date):
        raise RuleViolation("expiry_date must be later than effective_date")


def _check_classification(doc: Document, value: str) -> None:
    if ACC.LEVELS.index(value) < ACC.LEVELS.index(doc.classification):
        raise RuleViolation(f"a revision's classification must be {doc.classification} or stricter")


def digest_of(doc: Document, r: DocumentRevision) -> str:
    if r.effective_date is None:
        raise RuleViolation("effective_date is required to submit")
    return revision_digest(doc_ref=doc.doc_ref, title=doc.title, revision_label=r.revision_label,
                           effective_date=r.effective_date, expiry_date=r.expiry_date,
                           classification=r.classification, evidence_sha256=r.evidence_sha256)


def _locked_revision(s: Session, revision_id: int) -> tuple[Document, DocumentRevision]:
    r = s.get(DocumentRevision, revision_id, with_for_update=True, populate_existing=True)
    if r is None:
        raise NotFound(REVISION_NOT_FOUND)
    doc = s.get(Document, r.document_id)
    assert doc is not None
    return doc, r


# ---------- documents and drafts ----------

def create_document(s: Session, actor: User, *, doc_ref, title, owning_department_id, classification) -> Document:
    dept = s.get(Department, owning_department_id) if isinstance(owning_department_id, int) else None
    if dept is None or not dept.active:
        raise RuleViolation("owning_department_id must name an active department")
    if not is_author(s, actor, dept.id):
        raise Forbidden("requires an author: an org admin, the quality representative (MA) or the head of the "
                        "owning department")
    ref = _text(doc_ref, "doc_ref", 64)
    if s.scalar(select(Document.id).where(Document.doc_ref == ref)) is not None:
        raise Conflict("doc_ref is already in use")
    doc = Document(doc_ref=ref, title=_text(title, "title", 200), owning_department_id=dept.id,
                   classification=_classification(classification), status="active", created_by_id=actor.id)
    s.add(doc)
    s.flush()
    log(s, actor, "document.created", "document", doc.id, owning_department_id=dept.id,
        classification=doc.classification)
    return doc


def create_revision(s: Session, actor: User, document_id: int, *, revision_label, evidence_sha256, classification,
                    effective_date: date | None = None, expiry_date: date | None = None) -> DocumentRevision:
    doc = s.get(Document, document_id, with_for_update=True, populate_existing=True)
    if doc is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    if not is_author(s, actor, doc):
        raise Forbidden("requires an author for the document's department")
    if doc.status != "active":
        raise Conflict("the document is obsolete; no new revision can be created")
    label = _text(revision_label, "revision_label", 32)
    if s.scalar(select(DocumentRevision.id).where(DocumentRevision.document_id == doc.id,
                                                  DocumentRevision.revision_label == label)) is not None:
        raise Conflict("revision_label is already used for this document")
    cls = _classification(classification)
    _check_classification(doc, cls)
    ev = _evidence(s, evidence_sha256)
    r = DocumentRevision(document_id=doc.id, revision_label=label, status="draft", effective_date=effective_date,
                         expiry_date=expiry_date, classification=cls, evidence_sha256=ev.sha256, mime_type=ev.mime,
                         created_by_id=actor.id)
    _check_dates(r)
    s.add(r)
    s.flush()
    log(s, actor, "document.revision.created", "document_revision", r.id, document_id=doc.id)
    return r


def update_revision(s: Session, actor: User, revision_id: int, changes: dict) -> DocumentRevision:
    doc, r = _locked_revision(s, revision_id)
    if not is_author(s, actor, doc):
        raise Forbidden("requires an author for the document's department")
    if r.status != "draft" or r.submitted_digest is not None:
        raise Conflict("only a draft that is not submitted can be edited")
    unknown = set(changes) - DRAFT_FIELDS
    if unknown:
        raise RuleViolation(f"cannot change {', '.join(sorted(unknown))}")
    if "revision_label" in changes:
        label = _text(changes["revision_label"], "revision_label", 32)
        if label != r.revision_label and s.scalar(select(DocumentRevision.id).where(
                DocumentRevision.document_id == doc.id, DocumentRevision.revision_label == label)) is not None:
            raise Conflict("revision_label is already used for this document")
        r.revision_label = label
    if "classification" in changes:
        r.classification = _classification(changes["classification"])
        _check_classification(doc, r.classification)
    if "evidence_sha256" in changes:
        ev = _evidence(s, changes["evidence_sha256"])
        r.evidence_sha256, r.mime_type = ev.sha256, ev.mime
    if "effective_date" in changes:
        r.effective_date = changes["effective_date"]
    if "expiry_date" in changes:
        r.expiry_date = changes["expiry_date"]
    _check_dates(r)
    log(s, actor, "document.revision.updated", "document_revision", r.id, fields=sorted(changes))
    return r


def submit_revision(s: Session, actor: User, revision_id: int) -> DocumentRevision:
    doc, r = _locked_revision(s, revision_id)
    if not is_author(s, actor, doc):
        raise Forbidden("requires an author for the document's department")
    if r.status != "draft" or r.submitted_digest is not None:
        raise Conflict("only a draft that is not submitted can be submitted")
    if doc.status != "active":
        raise Conflict("the document is obsolete")
    r.submitted_digest = digest_of(doc, r)
    r.submitted_by_id, r.submitted_at = actor.id, utcnow()
    log(s, actor, "document.revision.submitted", "document_revision", r.id, digest=r.submitted_digest)
    return r


def withdraw_revision(s: Session, actor: User, revision_id: int) -> DocumentRevision:
    doc, r = _locked_revision(s, revision_id)
    if actor.id not in contributors(s, r):
        raise Forbidden("only a contributor to the revision can withdraw it")
    if r.status != "draft" or r.submitted_digest is None:
        raise Conflict("only a submitted draft can be withdrawn")
    r.submitted_digest, r.submitted_by_id, r.submitted_at = None, None, None
    log(s, actor, "document.revision.withdrawn", "document_revision", r.id)
    return r


# ---------- approval (R-86) ----------

def _refuse(status: int, message: str, actor: User, r: DocumentRevision, reason: str) -> AuditedRefusal:
    return AuditedRefusal(status, message, actor=actor, action="document.revision.approval_refused",
                          entity="document_revision", entity_id=r.id, reason=reason, public_reason=True)


def _check_approver(s: Session, actor: User, doc: Document, r: DocumentRevision) -> None:
    if not is_qualified_approver(s, actor, doc):
        raise _refuse(403, "only the quality representative (MA) or the head of the owning department may approve "
                           "or reject", actor, r, "not_qualified")
    if actor.id in contributors(s, r):
        raise _refuse(403, "self-approval is refused: you contributed to this revision", actor, r, "self")
    if has_delegation(s, actor.id):
        raise _refuse(403, "a person with a delegation cannot approve in MVP-2", actor, r, "delegation")


def _submitted(r: DocumentRevision) -> None:
    if r.status != "draft" or r.submitted_digest is None:
        raise Conflict("only a submitted draft can be approved or rejected")


def approve_revision(s: Session, actor: User, revision_id: int, *, digest: str) -> DocumentRevision:
    doc, r = _locked_revision(s, revision_id)
    _submitted(r)
    _check_approver(s, actor, doc, r)
    if digest != r.submitted_digest or digest_of(doc, r) != r.submitted_digest:
        raise _refuse(409, "the digest does not match the submitted revision; review the current revision and "
                           "confirm its digest", actor, r, "digest_mismatch")
    if doc.status != "active":
        raise Conflict("the document is obsolete")
    current = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                      DocumentRevision.status == "approved").with_for_update())
    assert r.effective_date is not None                          # digest_of refused a missing date
    if current is not None and current.effective_date is not None and current.effective_date > r.effective_date:
        raise Conflict(f"revision {current.revision_label} is approved with a later effective date; an older "
                       "revision cannot replace it")
    s.add(DocumentRevisionApproval(revision_id=r.id, digest=r.submitted_digest, approver_id=actor.id,
                                   effective_date=r.effective_date))
    r.status = "approved"
    s.flush()                                                    # the new revision is approved before the old moves
    if current is not None:
        current.status, current.superseded_by_revision_id = "superseded", r.id
        log(s, actor, "document.revision.superseded", "document_revision", current.id, by_revision_id=r.id)
        _flag_skills(s, actor, current.id, "source_superseded")
    log(s, actor, "document.revision.approved", "document_revision", r.id, digest=r.submitted_digest,
        effective_date=r.effective_date)
    return r


def reject_revision(s: Session, actor: User, revision_id: int, reason) -> DocumentRevision:
    doc, r = _locked_revision(s, revision_id)
    _submitted(r)
    _check_approver(s, actor, doc, r)
    text = _text(reason, "reason", 500)
    r.submitted_digest, r.submitted_by_id, r.submitted_at = None, None, None
    log(s, actor, "document.revision.rejected", "document_revision", r.id, reason=text)
    return r


def _flag_skills(s: Session, actor: User, revision_id: int, reason: str) -> None:
    """A superseded or obsolete revision flags the skill versions sourced from it for review (R-92); the skill
    versions are not changed. Imported here, not at the top: the skill registry reads this module."""
    from ..skills.service import flag_source_revision

    flag_source_revision(s, actor, revision_id, reason)


# ---------- obsoletion (R-86) ----------

def _current_approved(s: Session, doc: Document) -> DocumentRevision | None:
    return s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                   DocumentRevision.status == "approved"))


def _obsoletion_digest_now(s: Session, doc: Document, o: DocumentObsoletion) -> str | None:
    r = s.get(DocumentRevision, o.revision_id)
    if r is None or r.status != "approved" or r.submitted_digest is None:
        return None
    return obsoletion_digest(doc_ref=doc.doc_ref, revision_label=r.revision_label,
                             revision_digest=r.submitted_digest, reason=o.reason)


def propose_obsoletion(s: Session, actor: User, document_id: int, reason) -> DocumentObsoletion:
    doc = s.get(Document, document_id, with_for_update=True, populate_existing=True)
    if doc is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    if not is_process_owner(s, actor, doc):
        raise Forbidden("only the document's process owner (the owning department's head) may propose obsoletion")
    if doc.status != "active":
        raise Conflict("the document is already obsolete")
    if s.scalar(select(DocumentObsoletion.id).where(DocumentObsoletion.document_id == doc.id)) is not None:
        raise Conflict("an obsoletion is already proposed for this document")
    current = _current_approved(s, doc)
    if current is None or current.submitted_digest is None:
        raise Conflict("the document has no approved revision to obsolete")
    text = _text(reason, "reason", 500)
    o = DocumentObsoletion(document_id=doc.id, revision_id=current.id, reason=text, proposed_by_id=actor.id,
                           digest=obsoletion_digest(doc_ref=doc.doc_ref, revision_label=current.revision_label,
                                                    revision_digest=current.submitted_digest, reason=text))
    s.add(o)
    s.flush()
    log(s, actor, "document.obsoletion.proposed", "document", doc.id, obsoletion_id=o.id, digest=o.digest)
    return o


def _refuse_obsoletion(status: int, message: str, actor: User, doc: Document, reason: str) -> AuditedRefusal:
    return AuditedRefusal(status, message, actor=actor, action="document.obsoletion.approval_refused",
                          entity="document", entity_id=doc.id, reason=reason, public_reason=True)


def approve_obsoletion(s: Session, actor: User, document_id: int, *, digest: str) -> DocumentObsoletion:
    doc = s.get(Document, document_id, with_for_update=True, populate_existing=True)
    if doc is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    o = s.scalar(select(DocumentObsoletion).where(DocumentObsoletion.document_id == doc.id).with_for_update())
    if o is None or o.approved_at is not None:
        raise Conflict("there is no proposed obsoletion to approve for this document")
    if not is_qualified_approver(s, actor, doc):
        raise _refuse_obsoletion(403, "only the quality representative (MA) or the head of the owning department "
                                      "may approve an obsoletion", actor, doc, "not_qualified")
    if actor.id == o.proposed_by_id:
        raise _refuse_obsoletion(403, "self-approval is refused: you proposed this obsoletion", actor, doc, "self")
    if has_delegation(s, actor.id):
        raise _refuse_obsoletion(403, "a person with a delegation cannot approve in MVP-2", actor, doc,
                                 "delegation")
    if digest != o.digest or _obsoletion_digest_now(s, doc, o) != o.digest:
        raise _refuse_obsoletion(409, "the digest does not match the proposed obsoletion; review it and confirm its "
                                      "digest", actor, doc, "digest_mismatch")
    stamp = utcnow()
    o.approver_id, o.approved_at = actor.id, stamp
    r = s.get(DocumentRevision, o.revision_id)
    assert r is not None
    r.status = "obsolete"
    doc.status, doc.obsoleted_at = "obsolete", stamp
    _flag_skills(s, actor, r.id, "source_obsolete")
    log(s, actor, "document.obsoletion.approved", "document", doc.id, obsoletion_id=o.id, digest=o.digest,
        revision_id=r.id)
    return o


def obsoletion_of(s: Session, doc: Document) -> DocumentObsoletion | None:
    return s.scalar(select(DocumentObsoletion).where(DocumentObsoletion.document_id == doc.id))
