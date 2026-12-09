"""The two baseline retrieval adapters (MVP-2 slice 3; ADR 0009 (a); R-83), both integration mode ``test``.

- ``PgFtsAdapter`` (``pg-fts``): PostgreSQL full-text search over ``document_chunks.search_vector`` (a stored
  ``tsvector``, configuration ``simple``, GIN index). It filters ``revision_id = ANY(allowed)`` in the WHERE clause,
  before ranking, queries with ``websearch_to_tsquery('simple', :q)`` and ranks by ``ts_rank_cd``, ties broken by
  revision id, then chunk ordinal. It is the test oracle; only its PostgreSQL run counts as exit evidence.
- ``ReferenceAdapter`` (``reference``): deterministic and in-process, for the SQLite suite. Its index lives in memory.
  It drops chunks outside ``allowed`` before scoring; like ``websearch_to_tsquery`` it needs every term of one
  alternative in a chunk (alternatives separated by the word ``or``, slice 4), and it scores by occurrences of the
  matched terms, with the same tie-break.

Both are ``local``: no network call. Neither decides access.
"""
from __future__ import annotations

import re
from collections import Counter

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session
from sqlalchemy.types import Integer

from ..models import Document, DocumentChunk, DocumentRevision, RetrievalIndexEntry
from ..timeutil import utcnow
from .contract import AdapterHealth, IndexableRevision, IndexReceipt, RetrievalHit, RetrievalQuery
from .ingest import locator_of

TOKEN = re.compile(r"\w+", re.UNICODE)


def terms(text: str) -> list[str]:
    """Lower-cased word tokens (the ``simple`` configuration: no stemming, no stop words)."""
    return [t.lower() for t in TOKEN.findall(text)]


def or_groups(text: str) -> list[list[str]]:
    """The query's alternatives, as ``websearch_to_tsquery`` reads a query of plain words: the word ``or`` separates
    alternatives, and every word of one alternative must occur (MVP-2 slice 4: the answer service sends its content
    terms joined by ``or``)."""
    groups: list[list[str]] = [[]]
    for t in terms(text):
        if t == "or":
            groups.append([])
        else:
            groups[-1].append(t)
    return [g for g in groups if g]


class PgFtsAdapter:
    adapter_id = "pg-fts"
    integration_mode = "test"

    def __init__(self, session: Session):
        if session.get_bind().dialect.name != "postgresql":
            raise RuntimeError("the pg-fts adapter needs PostgreSQL; the SQLite suite uses the reference adapter")
        self.s = session

    def _active(self, revision_id: int) -> RetrievalIndexEntry | None:
        return self.s.scalar(select(RetrievalIndexEntry).where(
            RetrievalIndexEntry.adapter_id == self.adapter_id, RetrievalIndexEntry.revision_id == revision_id,
            RetrievalIndexEntry.removed_at.is_(None)))

    def index_revision(self, revision: IndexableRevision) -> IndexReceipt:
        if self._active(revision.revision_id) is None:
            self.s.add(RetrievalIndexEntry(adapter_id=self.adapter_id, revision_id=revision.revision_id,
                                           ingester_version=revision.ingester_version))
            self.s.flush()
        return IndexReceipt(self.adapter_id, revision.revision_id, len(revision.chunks))

    def remove_revision(self, revision_id: int) -> None:
        entry = self._active(revision_id)
        if entry is not None:
            entry.removed_at = utcnow()
            self.s.flush()

    def search(self, query: RetrievalQuery) -> list[RetrievalHit]:
        allowed = sorted(query.allowed_revision_ids)
        if not allowed or not query.text.strip():
            return []
        stmt = text(
            "SELECT c.id, ts_rank_cd(c.search_vector, q.query) AS score "
            "FROM document_chunks c "
            "JOIN retrieval_index_entries e ON e.revision_id = c.revision_id "
            "AND e.ingester_version = c.ingester_version AND e.adapter_id = :adapter AND e.removed_at IS NULL "
            "CROSS JOIN websearch_to_tsquery('simple', :q) AS q(query) "
            "WHERE c.revision_id = ANY(:allowed) AND c.search_vector @@ q.query "
            "ORDER BY score DESC, c.revision_id, c.ordinal LIMIT :limit"
        ).bindparams(bindparam("allowed", type_=ARRAY(Integer)))
        rows = self.s.execute(stmt, {"adapter": self.adapter_id, "q": query.text, "allowed": allowed,
                                     "limit": query.limit}).all()
        return [RetrievalHit(_locator(self.s, cid), float(score), self.adapter_id) for cid, score in rows]

    def health(self) -> AdapterHealth:
        ok = self.s.execute(text("select to_tsvector('simple', 'ok') @@ websearch_to_tsquery('simple', 'ok')"))
        return AdapterHealth(self.adapter_id, self.integration_mode, bool(ok.scalar()))


def _locator(s: Session, chunk_id: int):
    c = s.get(DocumentChunk, chunk_id)
    assert c is not None
    r = s.get(DocumentRevision, c.revision_id)
    assert r is not None
    doc = s.get(Document, r.document_id)
    assert doc is not None
    return locator_of(c, doc, r)


class ReferenceAdapter:
    adapter_id = "reference"
    integration_mode = "test"

    def __init__(self) -> None:
        self._index: dict[int, IndexableRevision] = {}

    def index_revision(self, revision: IndexableRevision) -> IndexReceipt:
        self._index.setdefault(revision.revision_id, revision)
        return IndexReceipt(self.adapter_id, revision.revision_id, len(revision.chunks))

    def remove_revision(self, revision_id: int) -> None:
        self._index.pop(revision_id, None)

    def search(self, query: RetrievalQuery) -> list[RetrievalHit]:
        groups = or_groups(query.text)
        if not groups:
            return []
        scored = []
        for rid in sorted(query.allowed_revision_ids & self._index.keys()):     # filter before ranking
            for c in self._index[rid].chunks:
                counts = Counter(terms(c.text))
                matched = {t for g in groups if all(counts[t] for t in g) for t in g}
                if matched:
                    score = float(sum(counts[t] for t in matched))
                    scored.append((-score, c.locator.revision_id, c.locator.chunk_id, c.locator, score))
        scored.sort(key=lambda x: x[:3])
        return [RetrievalHit(loc, score, self.adapter_id) for *_, loc, score in scored[:query.limit]]

    def health(self) -> AdapterHealth:
        return AdapterHealth(self.adapter_id, self.integration_mode, True, f"{len(self._index)} revisions")
