"""Controlled-document routes (MVP-2 slices 1 and 2; ADR 0009 (b), (g); R-85 to R-87, R-93). Signed-in humans only
(``current_user``; agents and Telegram principals are refused). Every route reads its target through
``qms_os/documents/service.py`` first: a missing document or revision and one the caller may not read give the same
404 with the same message (R-44), and lists leave unreadable records out without a count. Approving or rejecting a
revision and approving an obsoletion need a fresh step-up. A change response holds the record only if the caller can
still read it; otherwise its id and status. There is no delete route."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..documents import service as D
from ..models import Document, DocumentRevision, User
from ..services import access as ACC
from ..services.common import Forbidden
from .deps import current_user, get_session, step_up_user, today

router = APIRouter(prefix="/api/v1/documents")


class DocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_ref: str = Field(max_length=64)
    title: str = Field(max_length=200)
    owning_department_id: int
    classification: str = Field(max_length=16)


class RevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_label: str = Field(max_length=32)
    evidence_sha256: str = Field(max_length=64)
    classification: str = Field(max_length=16)
    effective_date: date | None = None
    expiry_date: date | None = None


class RevisionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_label: str | None = Field(default=None, max_length=32)
    evidence_sha256: str | None = Field(default=None, max_length=64)
    classification: str | None = Field(default=None, max_length=16)
    effective_date: date | None = None
    expiry_date: date | None = None


class DigestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(min_length=64, max_length=64)


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=500)


def _revision_result(s: Session, u: User, doc: Document, r: DocumentRevision) -> dict:
    if D.can_read_revision(s, u, ACC.effective_access(s, u), doc, r):
        return D.revision_row(r)
    return {"id": r.id, "status": r.status}


# ---------- documents ----------

@router.get("")
def documents(on: date | None = None, u: User = Depends(current_user), s: Session = Depends(get_session),
              d: date = Depends(today)):
    """The documents the caller may read, each with its revision in effect on ``on`` (default: today)."""
    when = on or d
    return [D.document_row(s, doc, when, D.readable_revisions(s, u, doc)) for doc in D.readable_documents(s, u)]


@router.post("")
def create_document(body: DocumentIn, u: User = Depends(current_user), s: Session = Depends(get_session),
                    d: date = Depends(today)):
    doc = D.create_document(s, u, doc_ref=body.doc_ref, title=body.title,
                            owning_department_id=body.owning_department_id, classification=body.classification)
    if not D.can_read_document(ACC.effective_access(s, u), doc):
        # the response would hold a record its creator cannot read: refused and rolled back (as R-79)
        raise Forbidden(f"a document grant reading {doc.classification} documents is needed to create one")
    return D.document_row(s, doc, d)


@router.get("/revisions/{revision_id}")
def revision(revision_id: int, u: User = Depends(current_user), s: Session = Depends(get_session)):
    _, r = D.require_revision(s, u, revision_id)
    return D.revision_row(r)


@router.get("/{document_id}")
def document(document_id: int, on: date | None = None, u: User = Depends(current_user),
             s: Session = Depends(get_session), d: date = Depends(today)):
    doc = D.require_document(s, u, document_id)
    visible = D.readable_revisions(s, u, doc)
    o = D.obsoletion_of(s, doc)
    return D.document_row(s, doc, on or d, visible) | {
        "revisions": [D.revision_row(r) for r in visible],
        "obsoletion": D.obsoletion_row(o) if o is not None else None}


# ---------- revisions ----------

@router.post("/{document_id}/revisions")
def create_revision(document_id: int, body: RevisionIn, u: User = Depends(current_user),
                    s: Session = Depends(get_session)):
    doc = D.require_document(s, u, document_id)
    r = D.create_revision(s, u, doc.id, revision_label=body.revision_label, evidence_sha256=body.evidence_sha256,
                          classification=body.classification, effective_date=body.effective_date,
                          expiry_date=body.expiry_date)
    return _revision_result(s, u, doc, r)


@router.patch("/revisions/{revision_id}")
def update_revision(revision_id: int, body: RevisionChange, u: User = Depends(current_user),
                    s: Session = Depends(get_session)):
    doc, _ = D.require_revision(s, u, revision_id)
    r = D.update_revision(s, u, revision_id, body.model_dump(exclude_unset=True))
    return _revision_result(s, u, doc, r)


@router.post("/revisions/{revision_id}/submit")
def submit_revision(revision_id: int, u: User = Depends(current_user), s: Session = Depends(get_session)):
    doc, _ = D.require_revision(s, u, revision_id)
    return _revision_result(s, u, doc, D.submit_revision(s, u, revision_id))


@router.post("/revisions/{revision_id}/withdraw")
def withdraw_revision(revision_id: int, u: User = Depends(current_user), s: Session = Depends(get_session)):
    doc, _ = D.require_revision(s, u, revision_id)
    return _revision_result(s, u, doc, D.withdraw_revision(s, u, revision_id))


@router.post("/revisions/{revision_id}/approve")
def approve_revision(revision_id: int, body: DigestIn, u: User = Depends(step_up_user),
                     s: Session = Depends(get_session)):
    doc, _ = D.require_revision(s, u, revision_id)
    return _revision_result(s, u, doc, D.approve_revision(s, u, revision_id, digest=body.digest))


@router.post("/revisions/{revision_id}/reject")
def reject_revision(revision_id: int, body: ReasonIn, u: User = Depends(step_up_user),
                    s: Session = Depends(get_session)):
    doc, _ = D.require_revision(s, u, revision_id)
    return _revision_result(s, u, doc, D.reject_revision(s, u, revision_id, body.reason))


# ---------- obsoletion ----------

@router.post("/{document_id}/obsoletion")
def propose_obsoletion(document_id: int, body: ReasonIn, u: User = Depends(current_user),
                       s: Session = Depends(get_session)):
    doc = D.require_document(s, u, document_id)
    return D.obsoletion_row(D.propose_obsoletion(s, u, doc.id, body.reason))


@router.post("/{document_id}/obsoletion/approve")
def approve_obsoletion(document_id: int, body: DigestIn, u: User = Depends(step_up_user),
                       s: Session = Depends(get_session)):
    doc = D.require_document(s, u, document_id)
    return D.obsoletion_row(D.approve_obsoletion(s, u, doc.id, digest=body.digest))
