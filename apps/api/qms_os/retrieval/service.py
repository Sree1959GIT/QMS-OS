"""Grant-filtered retrieval over controlled documents (MVP-2 slice 3; ADR 0009 (a), (b); R-83, R-87, R-93, R-96).

``allowed_revision_ids`` is computed by QMS OS before any adapter is called, from the asker's ``AccessSet``
(``services/access.py``: a person's own, or an agent's, R-48) and the in-effect rule:

- **default**: for each active document, only the revision in effect on the date (``in_effect_revision``), and only
  when ``decide`` allows the document read at the stricter of the document's and the revision's classification;
- **historical** (explicit): approved, superseded and obsolete revisions the asker may read; with ``as_of``, the
  revision that was in effect on that date (the document's later obsoletion ignored). Draft revisions are never
  allowed, historical or not.

The adapter filters by that set before ranking. Every hit is checked again here: a hit outside the set is dropped and
audited as ``retrieval.adapter_violation`` (ids only). A denied document therefore never reaches the caller: no hit,
count, title, snippet or score. Historical hits are labelled with their status and dates. This module returns
locators; quoting and the cited answer are slice 5.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..documents.service import in_effect_revision
from ..models import Document, DocumentRevision
from ..services import access as ACC
from ..services.common import log
from .contract import ChunkLocator, RetrievalAdapter, RetrievalQuery

HISTORICAL_STATUSES = ("approved", "superseded", "obsolete")
HISTORICAL_LINE = "Historical search: these sources may not be in effect today."


@dataclass(frozen=True)
class Hit:
    chunk: ChunkLocator
    score: float
    adapter_id: str
    historical: bool
    revision_status: str
    effective_date: date | None
    expiry_date: date | None
    status_date: date | None = None   # superseded: the successor's effective date; obsolete: the obsoletion date


@dataclass(frozen=True)
class SearchResult:
    revision_filter: str              # approved_in_effect | historical
    hits: tuple[Hit, ...]
    notice: str | None = None         # HISTORICAL_LINE for historical results


def can_read(access: ACC.AccessSet, doc: Document, r: DocumentRevision) -> bool:
    """The grant check for retrieval: the document read at the stricter of document and revision (R-93)."""
    return ACC.decide(access, ACC.document_resource(doc, r))


def _was_in_effect(revisions: list[DocumentRevision], on: date) -> DocumentRevision | None:
    started = [r for r in revisions if r.status in HISTORICAL_STATUSES and r.effective_date is not None
               and r.effective_date <= on]
    if not started:
        return None
    latest = max(started, key=lambda r: (r.effective_date, r.id))
    return latest if latest.expiry_date is None or latest.expiry_date > on else None


def allowed_revision_ids(s: Session, access: ACC.AccessSet, *, on: date, historical: bool = False,
                         as_of: date | None = None) -> frozenset[int]:
    allowed: set[int] = set()
    for doc in s.scalars(select(Document).order_by(Document.id)):
        if not historical:
            candidates = [r] if (r := in_effect_revision(s, doc, on)) is not None else []
        else:
            revisions = list(s.scalars(select(DocumentRevision).where(DocumentRevision.document_id == doc.id)
                                       .order_by(DocumentRevision.id)))
            if as_of is None:
                candidates = [r for r in revisions if r.status in HISTORICAL_STATUSES]
            else:
                candidates = [r] if (r := _was_in_effect(revisions, as_of)) is not None else []
        allowed |= {r.id for r in candidates if r.status != "draft" and can_read(access, doc, r)}
    return frozenset(allowed)


def search(s: Session, adapter: RetrievalAdapter, access: ACC.AccessSet, text: str, *, on: date,
           historical: bool = False, as_of: date | None = None, limit: int = 5) -> SearchResult:
    if as_of is not None and not historical:
        raise ValueError("as_of is only allowed with historical search")
    allowed = allowed_revision_ids(s, access, on=on, historical=historical, as_of=as_of)
    raw = adapter.search(RetrievalQuery(text=text, allowed_revision_ids=allowed, limit=limit))
    hits: list[Hit] = []
    for h in raw:
        r = s.get(DocumentRevision, h.chunk.revision_id)
        if h.chunk.revision_id not in allowed or r is None or r.status == "draft":
            log(s, None, "retrieval.adapter_violation", "document_revision", None, adapter_id=h.adapter_id,
                chunk_id=h.chunk.chunk_id)
            continue
        hits.append(Hit(h.chunk, h.score, h.adapter_id, historical, r.status, r.effective_date, r.expiry_date,
                        _status_date(s, r)))
    return SearchResult("historical" if historical else "approved_in_effect", tuple(hits),
                        HISTORICAL_LINE if historical else None)


def _status_date(s: Session, r: DocumentRevision) -> date | None:
    if r.status == "superseded" and r.superseded_by_revision_id is not None:
        successor = s.get(DocumentRevision, r.superseded_by_revision_id)
        return successor.effective_date if successor is not None else None
    if r.status == "obsolete":
        doc = s.get(Document, r.document_id)
        return doc.obsoleted_at.date() if doc is not None and doc.obsoleted_at is not None else None
    return None


def label(hit: Hit) -> str | None:
    """The historical label of a hit (ADR 0009 (c)), e.g. ``historical, superseded 2026-03-01``; None for a
    default hit."""
    if not hit.historical:
        return None
    return f"historical, {hit.revision_status}" + (f" {hit.status_date}" if hit.status_date else "")
