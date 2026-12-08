"""The retrieval adapter interface (MVP-2 slice 3; ADR 0009 (a), (c); R-83, R-88).

QMS OS decides what may be searched: the caller computes ``allowed_revision_ids`` (in effect, or historical when
asked for, and within the asker's document grant) before every search, and an adapter filters by that set **before**
it ranks. An adapter never decides access; a hit outside the set is a contract violation that the retrieval service
drops and audits (``retrieval.adapter_violation``). ``remove_revision`` removes index entries only: chunks and
originals are never deleted (R-52, R-85).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ChunkLocator:
    """Where a passage is (R-88): ``sha256`` is the SHA-256 of ``revision_text[char_start:char_end]`` (UTF-8)."""
    chunk_id: int
    document_id: int
    doc_ref: str
    revision_id: int
    revision_label: str
    section: str | None
    page: int | None
    char_start: int
    char_end: int
    sha256: str


@dataclass(frozen=True)
class IndexableChunk:
    locator: ChunkLocator
    text: str = field(repr=False)


@dataclass(frozen=True)
class IndexableRevision:
    revision_id: int
    ingester_version: str
    chunks: tuple[IndexableChunk, ...]


@dataclass(frozen=True)
class IndexReceipt:
    adapter_id: str
    revision_id: int
    chunk_count: int


@dataclass(frozen=True)
class RetrievalQuery:
    text: str = field(repr=False)
    allowed_revision_ids: frozenset[int] = frozenset()   # computed by QMS OS; the adapter never decides access
    limit: int = 5


@dataclass(frozen=True)
class RetrievalHit:
    chunk: ChunkLocator
    score: float
    adapter_id: str


@dataclass(frozen=True)
class AdapterHealth:
    adapter_id: str
    integration_mode: str
    ok: bool
    detail: str = ""


class RetrievalAdapter(Protocol):
    adapter_id: str                  # "pg-fts", "reference" (later "weknora")
    integration_mode: str            # simulated | test | live (CLAUDE.md)

    def index_revision(self, revision: IndexableRevision) -> IndexReceipt: ...
    def remove_revision(self, revision_id: int) -> None: ...
    def search(self, query: RetrievalQuery) -> list[RetrievalHit]: ...
    def health(self) -> AdapterHealth: ...
