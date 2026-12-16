"""The fictional controlled-document corpus FXD-01 to FXD-07 (ADR 0009 (h); R-95) and the fixture document grants
(R-93, R-96). Synthetic only (``fixture-org.example``); the text is written for the fixture and copies no real document.

``load_documents`` writes the documents, revisions, approvals and the FXD-07 obsoletion directly (they are the
starting state, not a run of the approval flow), with every digest computed by ``qms_os.documents.digest``. Given an
evidence store, every original is stored in it (``synthetic=True``, R-54), the DOCX originals (FXD-02, FXD-06, built
by ``fixture_docx``) included: the evidence store's MIME allow-list gained DOCX in MVP-2 slice 3 (R-94).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence.contract import EvidenceStore
from ..models import (
    Department,
    Document,
    DocumentGrant,
    DocumentObsoletion,
    DocumentRevision,
    DocumentRevisionApproval,
    User,
)
from . import fixture_docx
from .digest import obsoletion_digest, revision_digest

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
NOTE = "Synthetic fixture for fixture-org.example; not a real document."
GRANTS = {"VIEWER": "public", "AUDITOR": "internal", "AUDITEE": "internal", "MA": "confidential",  # R-93
          "MD": "confidential"}                                                                     # R-96
OBSOLETED_AT = datetime(2026, 10, 1, tzinfo=UTC)


def _md(title: str, section: str, heading: str, sentence: str) -> bytes:
    return (f"# {title}\n\n{NOTE}\n\n## {section.split('.')[0]} {heading.split(' ', 1)[0]}\n\n"
            f"### {section} {heading}\n\n{sentence}\n").encode()


def _txt(title: str, section: str, heading: str, sentence: str) -> bytes:
    return f"{title}\n\n{NOTE}\n\n{section} {heading}\n\n{sentence}\n".encode()


@dataclass(frozen=True)
class Rev:
    label: str
    status: str                     # draft | approved | superseded | obsolete
    effective: date
    data: bytes
    mime: str
    expiry: date | None = None


@dataclass(frozen=True)
class Doc:
    ref: str
    title: str
    dept: str
    classification: str
    revisions: tuple[Rev, ...]
    obsolete: bool = False


def _fxd01(label: str, months: int) -> bytes:
    return _md("Document control procedure (fixture)", "4.2", "Review of documents",
               f"Controlled documents are reviewed at least every {months} months by their owner.")


def _fxd04(days: int) -> bytes:
    return _md("Corrective action procedure (fixture)", "7.1", "Effectiveness check",
               f"The effectiveness of a corrective action is checked within {days} days of its completion.")


CORPUS: tuple[Doc, ...] = (
    Doc("FXD-01", "Document control procedure", "qa", "internal", (
        Rev("A", "superseded", date(2025, 1, 1), _fxd01("A", 36), "text/markdown"),
        Rev("B", "approved", date(2026, 3, 1), _fxd01("B", 24), "text/markdown"),
        Rev("C", "draft", date(2027, 3, 1), _fxd01("C", 12), "text/markdown"))),
    Doc("FXD-02", "Internal audit procedure", "qa", "internal", (
        Rev("2", "approved", date(2026, 2, 1), fixture_docx.fxd02(), DOCX),)),
    Doc("FXD-03", "Supplier evaluation instruction", "qa", "internal", (
        Rev("1", "approved", date(2025, 6, 1), _txt(
            "Supplier evaluation instruction (fixture)", "3", "Re-evaluation",
            "Approved suppliers are re-evaluated yearly by the purchasing function."), "text/plain",
            expiry=date(2026, 6, 30)),)),
    Doc("FXD-04", "Corrective action procedure", "qa", "internal", (
        Rev("2", "superseded", date(2025, 9, 1), _fxd04(90), "text/markdown"),
        Rev("3", "approved", date(2027, 1, 1), _fxd04(60), "text/markdown"))),
    Doc("FXD-05", "Quality policy statement", "qa", "public", (
        Rev("1", "approved", date(2026, 1, 15), _txt(
            "Quality policy statement (fixture)", "1", "Commitment",
            "The organisation commits to meeting customer requirements and to continually improving its quality "
            "management system."), "text/plain"),)),
    Doc("FXD-06", "Project Alder cost baseline", "eng", "confidential", (
        Rev("1", "approved", date(2026, 4, 1), fixture_docx.fxd06(), DOCX),)),
    Doc("FXD-07", "Calibration register guideline", "qa", "internal", (
        Rev("1", "obsolete", date(2026, 5, 1), _md(
            "Calibration register guideline (fixture)", "2.1", "Calibration interval",
            "Gauges are calibrated every 6 months."), "text/markdown"),), obsolete=True),
)
OBSOLETION_REASON = "Replaced by the calibration records in the asset register (fixture)."


def load_documents(s: Session, store: EvidenceStore | None = None) -> dict[str, Document]:
    """Load the document grants and FXD-01 to FXD-07 into a database that holds the base fixture
    (``qms_os.fixtures.load``)."""
    for role, ceiling in GRANTS.items():
        s.add(DocumentGrant(role=role, max_classification=ceiling))
    return load_corpus(s, store, CORPUS)


def load_corpus(s: Session, store: EvidenceStore | None, corpus: tuple[Doc, ...]) -> dict[str, Document]:
    """Load fixture documents, each written by the head of its department and approved by ``ma``."""
    from ..evidence.service import store_object

    depts = {d.code: d for d in s.scalars(select(Department))}
    users = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
    approver = users["ma"]
    out: dict[str, Document] = {}
    for spec in corpus:
        author = s.get(User, depts[spec.dept].head_user_id)
        assert author is not None
        doc = Document(doc_ref=spec.ref, title=spec.title, owning_department_id=depts[spec.dept].id,
                       classification=spec.classification, status="active", created_by_id=author.id)
        s.add(doc)
        s.flush()
        rows: list[DocumentRevision] = []
        for rv in spec.revisions:
            sha = hashlib.sha256(rv.data).hexdigest()
            if store is not None:
                store_object(s, store, data=rv.data, mime=rv.mime, owner_id=author.id,
                             classification=spec.classification, synthetic=True)
            digest = None
            if rv.status != "draft":
                digest = revision_digest(doc_ref=spec.ref, title=spec.title, revision_label=rv.label,
                                         effective_date=rv.effective, expiry_date=rv.expiry,
                                         classification=spec.classification, evidence_sha256=sha)
            r = DocumentRevision(document_id=doc.id, revision_label=rv.label, status="draft",
                                 effective_date=rv.effective, expiry_date=rv.expiry,
                                 classification=spec.classification, evidence_sha256=sha, mime_type=rv.mime,
                                 submitted_digest=digest, submitted_by_id=author.id if digest else None,
                                 created_by_id=author.id)
            s.add(r)
            s.flush()
            if digest is not None:
                s.add(DocumentRevisionApproval(revision_id=r.id, digest=digest, approver_id=approver.id,
                                               effective_date=rv.effective))
                r.status = "approved"
            rows.append(r)
        s.flush()
        approved = [r for r in rows if r.status == "approved"]
        for r, rv in zip(rows, spec.revisions, strict=True):         # supersede in order of effective date
            if rv.status == "superseded":
                later = min((a for a in approved if a.effective_date and r.effective_date
                             and a.effective_date > r.effective_date), key=lambda a: a.effective_date or date.max)
                r.status, r.superseded_by_revision_id = "superseded", later.id
        s.flush()
        if spec.obsolete:
            current = approved[0]
            assert current.submitted_digest is not None
            s.add(DocumentObsoletion(
                document_id=doc.id, revision_id=current.id, reason=OBSOLETION_REASON, proposed_by_id=author.id,
                proposed_at=OBSOLETED_AT, approver_id=approver.id, approved_at=OBSOLETED_AT,
                digest=obsoletion_digest(doc_ref=spec.ref, revision_label=current.revision_label,
                                         revision_digest=current.submitted_digest, reason=OBSOLETION_REASON)))
            current.status = "obsolete"
            doc.status, doc.obsoleted_at = "obsolete", OBSOLETED_AT
        s.flush()
        out[spec.ref] = doc
    return out
