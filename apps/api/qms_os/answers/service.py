"""The extractive cited-answer service ``extractive/1`` (MVP-2; ADR 0009 (c), (d); R-88, R-89; selection tuned in
slice 4, R-99). No model provider is called: answers quote stored revision text verbatim.

1. **Authorise and retrieve.** ``retrieval.service.search`` computes ``allowed_revision_ids`` from the asker's
   ``AccessSet`` (a person's, or an agent's, the stricter ceiling, R-48) and the in-effect rule (or explicit
   historical search) *before* the adapter is called, drops and audits any hit outside that set
   (``retrieval.adapter_violation``), and returns locators. Retrieval always runs, so a denied asker gets no early
   return before it (ADR 0009 (h)).
2. **Re-check every citation** against the database before it is used (``verify``): the revision is not a draft; by
   default it is the revision in effect on the date (approved or superseded-but-not-yet-displaced, its document
   active, effective, not expired); in historical search it is approved, superseded or obsolete (with ``as_of``:
   the one in effect then); the asker may read it at the stricter of document and revision classification; and the
   stored chunk still has the locator's span and SHA-256, its text hashes to it, and, when the evidence store is
   given, the revision text re-derived from the original hashes to it too. A failure drops the hit and records
   ``answer.citation_blocked`` (chunk id and reason code only).
3. **Select.** Only chunks that can carry an exact citation are quoted: a section with a number, or a page (R-88's
   format has no other form), so a title or front-matter chunk is never quoted. Each sentence unit
   (``answers/terms.py``) is scored by the number of the question's folded content terms it contains. A sentence
   passes when it holds at least ``min_terms`` of them and at least ``min_share`` of all of them. The best sentence
   of each document is kept (ties: more terms in its section heading, then the earlier revision id and position),
   and at most ``max_sources`` documents, best first.
4. **Compose** the written response from a fixed template (the quote verbatim, then its citation; a "Sources" list)
   and the spoken summary from its own template, which never repeats a quote.
5. **No authorised source.** When nothing passes, the reply is exactly ``NO_AUTHORISED_SOURCE``, the same text and the
   same response body whether nothing matched, the document is above the asker's ceiling, or only a draft, expired,
   obsolete or future revision matched (R-44).
6. **Audit** ``answer.given`` or ``answer.no_authorised_source`` with the cited chunk ids and the adapter id; never the
   question, a quote or a denied document id.

Integration mode ``test`` (the provider contract's ``IntegrationMode``): the adapters and fixtures are test-mode, and
nothing is ``live``. Each citation carries its revision's classification, which is the data class (``DataClass``) a
later model call built from it would have to state (ADR 0009 (g)).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..documents.service import in_effect_revision
from ..evidence.contract import EvidenceStore
from ..models import Document, DocumentChunk, DocumentRevision, User
from ..providers.contract import DataClass, IntegrationMode
from ..retrieval import service as RS
from ..retrieval.contract import ChunkLocator, RetrievalAdapter
from ..retrieval.ingest import revision_text, sha256_text
from ..services import access as ACC
from ..services.common import log
from . import terms as T

GENERATED_BY = "extractive/1"
INTEGRATION_MODE = IntegrationMode.TEST
NO_AUTHORISED_SOURCE = ("No authorised source answers this question. I searched only the approved documents in effect "
                        "today that you may read. Ask the document owner or the quality representative.")
NO_AUTHORISED_SOURCE_SPOKEN = "I found no approved document you may read that answers this."
SECTION_NUMBER = re.compile(r"\d+(?:\.\d+)*")
BLOCK_REASONS = ("draft", "not_in_effect", "not_historical", "above_ceiling", "hash_mismatch", "missing")


@dataclass(frozen=True)
class Selection:
    """Tuned in MVP-2 slice 4 against G1 to G17 (R-99, Accepted 2026-12-09); ADR 0009's provisional values were 2
    terms and 50 %. ``retrieval_limit`` is ADR 0009 (d)'s limit 5."""
    min_terms: int = 2
    min_share: Fraction = Fraction(1, 3)
    max_sources: int = 2
    retrieval_limit: int = 5


DEFAULT_SELECTION = Selection()


@dataclass(frozen=True)
class Citation:
    locator: ChunkLocator           # the chunk: span and SHA-256 of the whole chunk
    title: str
    revision_status: str
    effective_date: date | None
    expiry_date: date | None
    classification: str             # also the DataClass of any later model call built from it
    quote: str                      # exactly revision_text[quote_start:quote_end]
    quote_start: int
    quote_end: int
    quote_sha256: str
    historical: bool
    label: str | None               # "historical, superseded 2026-03-01"; None by default
    text: str                       # the written citation, R-88's exact format

    def body(self) -> dict:
        loc = self.locator
        return {"chunk_id": loc.chunk_id, "document_id": loc.document_id, "doc_ref": loc.doc_ref,
                "revision_id": loc.revision_id, "revision_label": loc.revision_label, "section": loc.section,
                "page": loc.page, "char_start": loc.char_start, "char_end": loc.char_end, "sha256": loc.sha256,
                "title": self.title, "revision_status": self.revision_status,
                "effective_date": self.effective_date.isoformat() if self.effective_date else None,
                "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
                "classification": self.classification, "quote": self.quote, "quote_start": self.quote_start,
                "quote_end": self.quote_end, "quote_sha256": self.quote_sha256, "historical": self.historical,
                "label": self.label, "citation": self.text}


@dataclass(frozen=True)
class Answer:
    written_response: str
    spoken_summary: str
    citations: tuple[Citation, ...]
    policy_status: str              # answered | no_authorised_source
    revision_filter: str            # approved_in_effect | historical
    generated_by: str = GENERATED_BY
    integration_mode: str = INTEGRATION_MODE.value

    def body(self) -> dict:
        """The response body. It holds no request-specific id, so two no-authorised-source replies are byte-equal."""
        return {"written_response": self.written_response, "spoken_summary": self.spoken_summary,
                "citations": [c.body() for c in self.citations], "policy_status": self.policy_status,
                "revision_filter": self.revision_filter, "generated_by": self.generated_by,
                "integration_mode": self.integration_mode}


# ---------- the citation string (R-88) ----------

def section_number(section: str | None) -> str | None:
    m = SECTION_NUMBER.match(section.strip()) if section else None
    return m.group(0) if m else None


def citable(loc: ChunkLocator) -> bool:
    """R-88's citation needs a section number or a page."""
    return section_number(loc.section) is not None or loc.page is not None


def citation_text(loc: ChunkLocator, start: int, end: int, sha256: str, label: str | None = None) -> str:
    n = section_number(loc.section)
    parts = ([f"§{n}"] if n else []) + ([f"p. {loc.page}"] if loc.page is not None else [])
    where = ", ".join(parts)
    tail = f"; {label}" if label else ""
    return f"[{loc.doc_ref} rev {loc.revision_label}, {where}, chars {start}–{end}, sha256:{sha256[:12]}{tail}]"


# ---------- the re-check ----------

def verify(s: Session, hit: RS.Hit, access: ACC.AccessSet, *, on: date, historical: bool, as_of: date | None,
           store: EvidenceStore | None = None) -> tuple[str | None, DocumentChunk | None]:
    """(None, the stored chunk) when the hit may be cited, else (reason, None); reasons in ``BLOCK_REASONS``."""
    loc = hit.chunk
    r = s.get(DocumentRevision, loc.revision_id)
    doc = s.get(Document, r.document_id) if r is not None else None
    if r is None or doc is None or doc.id != loc.document_id:
        return "missing", None
    if r.status == "draft":
        return "draft", None
    if not historical:
        current = in_effect_revision(s, doc, on)
        if current is None or current.id != r.id:
            return "not_in_effect", None
    elif as_of is not None:
        revisions = list(s.scalars(select(DocumentRevision).where(DocumentRevision.document_id == doc.id)))
        then = RS._was_in_effect(revisions, as_of)
        if then is None or then.id != r.id:
            return "not_historical", None
    elif r.status not in RS.HISTORICAL_STATUSES:
        return "not_historical", None
    if not RS.can_read(access, doc, r):
        return "above_ceiling", None
    c = s.get(DocumentChunk, loc.chunk_id)
    if c is None:
        return "missing", None
    if (c.revision_id, c.char_start, c.char_end, c.section, c.page) != \
            (loc.revision_id, loc.char_start, loc.char_end, loc.section, loc.page):
        return "hash_mismatch", None
    if not (c.sha256 == loc.sha256 == sha256_text(c.text)):
        return "hash_mismatch", None
    if store is not None and sha256_text(revision_text(s, store, r.id)[c.char_start:c.char_end]) != loc.sha256:
        return "hash_mismatch", None
    return None, c


# ---------- selection ----------

@dataclass(frozen=True)
class _Candidate:
    hit: RS.Hit
    title: str
    classification: str
    matches: int
    heading_matches: int
    quote: str
    start: int                      # in the revision text
    end: int

    def key(self) -> tuple:
        return (-self.matches, -self.heading_matches, self.hit.chunk.revision_id, self.start)


def _candidates(s: Session, hit: RS.Hit, chunk: DocumentChunk, wanted: set[str]) -> list[_Candidate]:
    r = s.get(DocumentRevision, hit.chunk.revision_id)
    doc = s.get(Document, hit.chunk.document_id)
    assert r is not None and doc is not None
    cls = ACC.document_resource(doc, r).classification
    heading = len(wanted & T.folded(chunk.section or "")) if chunk.section else 0
    out = []
    for sent in T.sentences(chunk.text, chunk.section):
        m = len(wanted & T.folded(sent.text))
        if m:
            out.append(_Candidate(hit, doc.title, cls, m, heading, sent.text, chunk.char_start + sent.start,
                                  chunk.char_start + sent.end))
    return out


def _passes(c: _Candidate, n_terms: int, sel: Selection) -> bool:
    return c.matches >= sel.min_terms and Fraction(c.matches, n_terms) >= sel.min_share


def select_quotes(cands: list[_Candidate], n_terms: int, sel: Selection) -> list[_Candidate]:
    best: dict[int, _Candidate] = {}
    for c in sorted(cands, key=_Candidate.key):
        if _passes(c, n_terms, sel):
            best.setdefault(c.hit.chunk.document_id, c)        # the best sentence of each document
    return sorted(best.values(), key=_Candidate.key)[:sel.max_sources]


# ---------- composition ----------

def _citation(c: _Candidate) -> Citation:
    sha = sha256_text(c.quote)
    label = RS.label(c.hit)
    return Citation(c.hit.chunk, c.title, c.hit.revision_status, c.hit.effective_date, c.hit.expiry_date,
                    DataClass(c.classification).value, c.quote, c.start, c.end, sha, c.hit.historical, label,
                    citation_text(c.hit.chunk, c.start, c.end, sha, label))


def written_response(citations: list[Citation], historical: bool) -> str:
    lines = [RS.HISTORICAL_LINE, ""] if historical else []
    lines += [f'"{c.quote}" {c.text}' for c in citations]
    lines += ["", "Sources:"]
    lines += [f"- {c.title}, revision {c.locator.revision_label}, effective {c.effective_date}" for c in citations]
    return "\n".join(lines)


def spoken_summary(citations: list[Citation]) -> str:
    return spoken_summary_of([c.body() for c in citations])


def spoken_summary_of(cites: list[dict]) -> str:
    """The spoken-summary template over citation bodies (``Citation.body()``, as a channel response stores them): the
    summary of every answer, and what the voice command "explain" composes again (MVP-3 slice 4; R-109 A)."""
    if len(cites) >= 2:
        return (f"Two documents answer this: {cites[0]['title']} and {cites[1]['title']}. "
                "The written reply quotes both.")
    c = cites[0]
    if c["historical"]:
        return (f"This comes from {c['title']}, revision {c['revision_label']}, which took effect on "
                f"{c['effective_date']} and is now {c['revision_status']}. The written reply has the exact wording.")
    return (f"This comes from {c['title']}, revision {c['revision_label']}, in effect since {c['effective_date']}. "
            "The written reply has the exact wording.")


def no_authorised_source(revision_filter: str) -> Answer:
    return Answer(NO_AUTHORISED_SOURCE, NO_AUTHORISED_SOURCE_SPOKEN, (), "no_authorised_source", revision_filter)


# ---------- the adapter for the API ----------

def default_adapter(s: Session) -> RetrievalAdapter:
    """``pg-fts`` on PostgreSQL (the test oracle, R-83); on SQLite the in-process ``reference`` adapter, loaded with
    every ingested revision at the current ingester version (drafts included: ``allowed_revision_ids`` decides what
    may be searched, never the index)."""
    from ..models import DocumentIngestion
    from ..retrieval.adapters import PgFtsAdapter, ReferenceAdapter
    from ..retrieval.ingest import INGESTER_VERSION, indexable

    if s.get_bind().dialect.name == "postgresql":
        return PgFtsAdapter(s)
    ref = ReferenceAdapter()
    for rid in s.scalars(select(DocumentIngestion.revision_id).where(
            DocumentIngestion.ingester_version == INGESTER_VERSION).order_by(DocumentIngestion.revision_id)):
        ref.index_revision(indexable(s, rid))
    return ref


# ---------- the service ----------

def answer(s: Session, adapter: RetrievalAdapter, access: ACC.AccessSet, question: str, *, actor: User | None,
           on: date, historical: bool = False, as_of: date | None = None, store: EvidenceStore | None = None,
           selection: Selection = DEFAULT_SELECTION, agent_id: int | None = None,
           event_id: str | None = None) -> Answer:
    """``agent_id`` and ``event_id`` (an ``InboundAgentEvent``'s idempotency key, ADR 0009 (d) step 7) are only
    recorded in the audit event."""
    if as_of is not None and not historical:
        raise ValueError("as_of is only allowed with historical search")
    wanted = T.content_terms(question)
    result = RS.search(s, adapter, access, T.retrieval_query(question), on=on, historical=historical, as_of=as_of,
                       limit=selection.retrieval_limit)
    cands: list[_Candidate] = []
    for hit in result.hits:
        reason, chunk = verify(s, hit, access, on=on, historical=historical, as_of=as_of, store=store)
        if reason is not None or chunk is None:
            log(s, actor, "answer.citation_blocked", "document_chunk", hit.chunk.chunk_id, reason=reason,
                adapter_id=hit.adapter_id)
            continue
        if citable(hit.chunk):
            cands.extend(_candidates(s, hit, chunk, set(wanted)))
    kept = select_quotes(cands, len(wanted), selection) if wanted else []
    who: dict = {"agent_id": agent_id} if agent_id is not None else {}
    if event_id is not None:
        who["event_id"] = event_id
    if not kept:
        log(s, actor, "answer.no_authorised_source", "answer", None, adapter_id=adapter.adapter_id,
            revision_filter=result.revision_filter, **who)
        return no_authorised_source(result.revision_filter)
    citations = [_citation(c) for c in kept]
    log(s, actor, "answer.given", "answer", None, adapter_id=adapter.adapter_id,
        revision_filter=result.revision_filter, chunk_ids=[c.locator.chunk_id for c in citations], **who)
    return Answer(written_response(citations, historical), spoken_summary(citations), tuple(citations), "answered",
                  result.revision_filter)
