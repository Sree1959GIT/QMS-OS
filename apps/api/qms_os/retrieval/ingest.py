"""Ingestion: original -> revision text -> chunks with locators (MVP-2 slice 3; ADR 0009 (c); R-88, R-94).

The original is read from the evidence store, which checks its SHA-256 first (R-53). The parser gives the revision
text (NFC, LF) and its paragraphs. Chunks are split at headings, then at paragraph ends, up to ``MAX_CHUNK_CHARS``
characters (provisional, tuned in slice 4, R-88). A chunk never crosses a heading: a heading always starts a new
chunk and is its first line. A paragraph longer than the limit is cut at the last whitespace before it (or hard at
the limit). Each chunk's span is half-open, in code points, and its SHA-256 is that of exactly the spanned text.

Ingestion is deterministic and idempotent: the same original and ``INGESTER_VERSION`` give the same chunks, and
ingesting a revision again returns the stored rows (checked equal) instead of writing new ones. Rows are immutable;
a new ingester version writes new rows.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence.contract import EvidenceStore
from ..models import Document, DocumentChunk, DocumentIngestion, DocumentRevision
from ..services.common import RuleViolation, log
from .contract import ChunkLocator, IndexableChunk, IndexableRevision
from .parsers import Paragraph, Parsed, parse

INGESTER_VERSION = "ingest/1"
MAX_CHUNK_CHARS = 1200             # provisional (Admin, 2026-12-08; R-88): tuned in slice 4


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    section: str | None
    char_start: int
    char_end: int
    text: str
    sha256: str


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cut(text: str, p: Paragraph, limit: int) -> list[tuple[int, int]]:
    """Split one over-long paragraph into spans of at most ``limit`` characters, at whitespace where possible."""
    spans: list[tuple[int, int]] = []
    start = p.start
    while p.end - start > limit:
        window = text[start:start + limit]
        cut = max(window.rfind(" "), window.rfind("\n"), window.rfind("\t"))
        end = start + cut if cut > 0 else start + limit
        spans.append((start, end))
        start = end
        while start < p.end and text[start].isspace():
            start += 1
    if start < p.end:
        spans.append((start, p.end))
    return spans


def chunk(parsed: Parsed, limit: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    text = parsed.text
    groups: list[tuple[str | None, list[tuple[int, int]]]] = []     # (section, paragraph spans) per chunk
    section: str | None = None
    for p in parsed.paragraphs:
        if p.heading is not None:
            section = p.heading
            groups.append((section, [(p.start, p.end)]))
            continue
        for span in _cut(text, p, limit):
            if groups and groups[-1][0] == section and span[1] - groups[-1][1][0][0] <= limit:
                groups[-1][1].append(span)
            else:
                groups.append((section, [span]))
    out = []
    for n, (sec, spans) in enumerate(groups):
        start, end = spans[0][0], spans[-1][1]
        body = text[start:end]
        out.append(Chunk(n, sec, start, end, body, sha256_text(body)))
    return out


def _check_same(stored: list[DocumentChunk], fresh: list[Chunk]) -> None:
    got = [(c.ordinal, c.section, c.char_start, c.char_end, c.sha256) for c in stored]
    want = [(c.ordinal, c.section, c.char_start, c.char_end, c.sha256) for c in fresh]
    if got != want:
        raise RuleViolation("stored chunks differ from a fresh ingestion with the same ingester version")


def ingest_revision(s: Session, store: EvidenceStore, revision_id: int) -> DocumentIngestion:
    """Ingest one revision's original; returns the ingestion row (existing or new)."""
    r = s.get(DocumentRevision, revision_id)
    if r is None:
        raise RuleViolation("revision not found")
    parsed = parse(store.read(r.evidence_sha256), r.mime_type)       # read() checks the SHA-256 (R-53)
    chunks = chunk(parsed)
    text_sha = sha256_text(parsed.text)
    existing = s.scalar(select(DocumentIngestion).where(DocumentIngestion.revision_id == r.id,
                                                        DocumentIngestion.ingester_version == INGESTER_VERSION))
    if existing is not None:
        if existing.text_sha256 != text_sha:
            raise RuleViolation("the revision text differs from the stored ingestion")
        _check_same(stored_chunks(s, r.id), chunks)
        return existing
    row = DocumentIngestion(revision_id=r.id, ingester_version=INGESTER_VERSION, text_sha256=text_sha,
                            text_length=len(parsed.text), chunk_count=len(chunks))
    s.add(row)
    for c in chunks:
        s.add(DocumentChunk(revision_id=r.id, ingester_version=INGESTER_VERSION, ordinal=c.ordinal,
                            section=c.section, page=None, char_start=c.char_start, char_end=c.char_end,
                            text=c.text, sha256=c.sha256))
    s.flush()
    log(s, None, "document.revision.ingested", "document_revision", r.id, ingester_version=INGESTER_VERSION,
        chunk_count=len(chunks), text_sha256=text_sha)
    return row


def revision_text(s: Session, store: EvidenceStore, revision_id: int) -> str:
    """The revision text, re-derived from the original (for checking spans)."""
    r = s.get(DocumentRevision, revision_id)
    assert r is not None
    return parse(store.read(r.evidence_sha256), r.mime_type).text


def stored_chunks(s: Session, revision_id: int, version: str = INGESTER_VERSION) -> list[DocumentChunk]:
    return list(s.scalars(select(DocumentChunk).where(DocumentChunk.revision_id == revision_id,
                                                      DocumentChunk.ingester_version == version)
                          .order_by(DocumentChunk.ordinal)))


def indexable(s: Session, revision_id: int, version: str = INGESTER_VERSION) -> IndexableRevision:
    r = s.get(DocumentRevision, revision_id)
    assert r is not None
    doc = s.get(Document, r.document_id)
    assert doc is not None
    return IndexableRevision(r.id, version, tuple(
        IndexableChunk(locator_of(c, doc, r), c.text) for c in stored_chunks(s, r.id, version)))


def locator_of(c: DocumentChunk, doc: Document, r: DocumentRevision) -> ChunkLocator:
    return ChunkLocator(c.id, doc.id, doc.doc_ref, r.id, r.revision_label, c.section, c.page, c.char_start,
                        c.char_end, c.sha256)
