"""Ingestion, chunk locators and grant-filtered retrieval (MVP-2 slice 3; ADR 0009 (a), (c); R-83, R-87, R-88, R-93,
R-94, R-96). Synthetic fixtures only (FXD-01 to FXD-07); application clock 2026-12-01 (ADR 0009 (h)).

Every revision is ingested and indexed, drafts included, so that the tests show the filter, not an empty index,
keeps a revision out. The adapter tests run on the ``reference`` adapter everywhere and on ``pg-fts`` on PostgreSQL
(``scripts\\run-pg-tests.bat``); only the PostgreSQL run is exit evidence (R-83)."""
from __future__ import annotations

import io
import random
import zipfile
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from qms_os.db import make_sessionmaker
from qms_os.documents import fixture_docx
from qms_os.documents.fixtures import CORPUS, DOCX, load_documents
from qms_os.evidence import local as L
from qms_os.evidence import service as EV
from qms_os.models import (
    AuditEvent,
    Document,
    DocumentChunk,
    DocumentGrant,
    DocumentIngestion,
    DocumentRevision,
    User,
)
from qms_os.retrieval import ingest as IG
from qms_os.retrieval import parsers as P
from qms_os.retrieval import service as RS
from qms_os.retrieval.adapters import PgFtsAdapter, ReferenceAdapter
from qms_os.retrieval.contract import RetrievalHit, RetrievalQuery
from qms_os.services import access as ACC
from qms_os.services.common import RuleViolation
from qms_os.timeutil import utcnow

TODAY = date(2026, 12, 1)
ADAPTERS = ["reference", "pg-fts"]


@pytest.fixture
def rx(engine, tmp_path, monkeypatch):
    if L.git_work_tree_of(tmp_path) is not None:          # workstation only; see tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    maker = make_sessionmaker(engine)
    with maker() as s:
        load_documents(s, store)
        s.flush()
        for rid in s.scalars(select(DocumentRevision.id).order_by(DocumentRevision.id)):
            IG.ingest_revision(s, store, rid)
        s.commit()
        users = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        revs = {(d.doc_ref, r.revision_label): r.id for d, r in s.execute(
            select(Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}

    class Rx:
        session = maker
        rev = revs
        ref_of = {v: k for k, v in revs.items()}

        def __init__(self):
            self.store = store

        def access(self, s, who: str) -> ACC.AccessSet:
            return ACC.effective_access(s, s.get(User, users[who]))

        def adapter(self, s, name: str):
            if name == "pg-fts" and s.get_bind().dialect.name != "postgresql":
                pytest.skip("pg-fts runs on PostgreSQL only (scripts\\run-pg-tests.bat)")
            a = PgFtsAdapter(s) if name == "pg-fts" else ReferenceAdapter()
            for rid in sorted(revs.values()):
                a.index_revision(IG.indexable(s, rid))
            return a

        def found(self, result: RS.SearchResult) -> list[tuple[str, str]]:
            return [self.ref_of[h.chunk.revision_id] for h in result.hits]

    return Rx()


def _docx_with(document_xml: str | None = None, extra: dict[str, bytes] | None = None,
               content_types: str | None = None) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(fixture_docx.fxd02()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "word/document.xml" and document_xml is not None:
                data = document_xml.encode()
            if info.filename == "[Content_Types].xml" and content_types is not None:
                data = content_types.encode()
            z.writestr(info.filename, data)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


# ---------- parsers and refusals (R-94) ----------

def test_docx_text_drops_tracked_deletions_keeps_insertions_and_reads_table_cells():
    fxd02 = P.parse_docx(fixture_docx.fxd02()).text
    assert "10 working days" in fxd02 and "15" not in fxd02            # G16: the w:del text is never in the text
    assert "An auditor does not audit their own department." in fxd02
    fxd06 = P.parse_docx(fixture_docx.fxd06())
    assert "Contingency reserve\n8 % of the baseline" in fxd06.text     # G17: cells row by row, one line each
    assert [fxd06.text[p.start:p.end] for p in fxd06.paragraphs if p.heading] == ["1 Scope", "2 Reserves"]


@pytest.mark.parametrize("data, reason", [
    (_docx_with('<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaa">]><w:document xmlns:w="x"/>'), "doctype"),
    (_docx_with(extra={"word/vbaProject.bin": b"\x00macro"}), "macro_enabled"),
    (_docx_with(content_types=fixture_docx.CONTENT_TYPES.replace(
        "wordprocessingml.document.main+xml", "ms-word.document.macroEnabled.main+xml")), "macro_enabled"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512, "password_protected"),
    (b"PK\x03\x04" + b"\x00" * (10 * 1024 * 1024), "too_large"),
    (b"not a zip at all", "not_docx"),
], ids=["doctype", "vba-project", "macro-content-type", "password-ole", "over-10-MiB", "not-zip"])
def test_a_refused_docx_is_refused_before_parsing_and_by_the_evidence_store(engine, tmp_path, monkeypatch, data,
                                                                             reason):
    with pytest.raises(P.ParseRefused) as e:
        P.parse_docx(data)
    assert e.value.reason == reason
    if L.git_work_tree_of(tmp_path) is not None:
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    with make_sessionmaker(engine)() as s:
        owner = s.scalar(select(User.id).where(User.role == "MA"))
        with pytest.raises(RuleViolation):
            EV.store_object(s, store, data=data, mime=DOCX, owner_id=owner, classification="internal",
                            synthetic=True)
    assert list(store.iter_hashes()) == []


def test_an_oversized_document_xml_is_refused(monkeypatch):
    monkeypatch.setattr(P, "MAX_DOCUMENT_XML", 64)
    with pytest.raises(P.ParseRefused) as e:
        P.docx_preflight(fixture_docx.fxd02())
    assert e.value.reason == "too_large"


def test_other_types_are_refused_for_ingestion():
    for mime in ("application/pdf", "application/json", "image/png", "text/html"):
        with pytest.raises(P.ParseRefused) as e:
            P.parse(b"x", mime)
        assert e.value.reason == "unsupported_type"
    assert set(P.MIME_TYPES) == {"text/plain", "text/markdown", DOCX}


# ---------- ingestion and locators (R-88) ----------

def test_ingesting_the_same_original_twice_gives_identical_chunks(rx):
    with rx.session() as s:
        before = [(c.id, c.ordinal, c.char_start, c.char_end, c.sha256) for c in s.scalars(select(DocumentChunk))]
        ingestions = s.scalars(select(DocumentIngestion)).all()
        for rid in rx.rev.values():
            IG.ingest_revision(s, rx.store, rid)
        s.flush()
        after = [(c.id, c.ordinal, c.char_start, c.char_end, c.sha256) for c in s.scalars(select(DocumentChunk))]
        assert before == after and len(s.scalars(select(DocumentIngestion)).all()) == len(ingestions)
    for spec in CORPUS:
        for rv in spec.revisions:
            assert IG.chunk(P.parse(rv.data, rv.mime)) == IG.chunk(P.parse(rv.data, rv.mime))


def test_each_locator_sha256_matches_its_chunk_text_at_its_span(rx):
    with rx.session() as s:
        for rid in rx.rev.values():
            ing = s.scalar(select(DocumentIngestion).where(DocumentIngestion.revision_id == rid))
            text = IG.revision_text(s, rx.store, rid)
            assert IG.sha256_text(text) == ing.text_sha256 and len(text) == ing.text_length
            chunks = IG.indexable(s, rid).chunks
            assert len(chunks) == ing.chunk_count > 0
            for c in chunks:
                loc = c.locator
                assert text[loc.char_start:loc.char_end] == c.text
                assert IG.sha256_text(c.text) == loc.sha256 and loc.page is None
                assert len(c.text) <= IG.MAX_CHUNK_CHARS


def test_no_chunk_crosses_a_heading_and_long_paragraphs_are_cut_at_the_limit():
    for spec in CORPUS:
        for rv in spec.revisions:
            parsed = P.parse(rv.data, rv.mime)
            starts = [p.start for p in parsed.paragraphs if p.heading]
            for c in IG.chunk(parsed):
                assert not [h for h in starts if c.char_start < h < c.char_end]
    long = ("# 1 Long section\n\n" + " ".join(["word"] * 700) + "\n\n## 2 Next\n\nShort.\n").encode()
    chunks = IG.chunk(P.parse_markdown(long))
    assert all(len(c.text) <= IG.MAX_CHUNK_CHARS for c in chunks)
    assert [c.section for c in chunks] == ["1 Long section"] * 4 + ["2 Next"]
    assert chunks[-1].text == "## 2 Next\n\nShort."


def test_chunks_are_immutable(rx):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    for sql in ("update document_chunks set text = 'x'", "delete from document_chunks",
                "update document_ingestions set chunk_count = 0", "delete from document_ingestions"):
        with rx.session() as s, pytest.raises(DBAPIError):
            s.execute(text(sql))
            s.flush()


def test_g16_the_deleted_15_working_days_is_never_indexed_and_g17_the_table_cell_is(rx):
    with rx.session() as s:
        texts = {c.text for c in s.scalars(select(DocumentChunk).where(
            DocumentChunk.revision_id == rx.rev["FXD-02", "2"]))}
        assert not [t for t in texts if "15" in t] and [t for t in texts if "10 working days" in t]
        cell = s.scalar(select(DocumentChunk).where(DocumentChunk.revision_id == rx.rev["FXD-06", "1"],
                                                    DocumentChunk.section == "2 Reserves"))
        assert "Contingency reserve" in cell.text and "8 % of the baseline" in cell.text


@pytest.mark.parametrize("name", ADAPTERS)
def test_g16_g17_through_the_adapters(rx, name):
    with rx.session() as s:
        a, ma = rx.adapter(s, name), rx.access(s, "ma")
        assert RS.search(s, a, ma, "15", on=TODAY).hits == ()
        report = RS.search(s, a, ma, "working days", on=TODAY).hits
        assert [(rx.ref_of[h.chunk.revision_id], h.chunk.section) for h in report] == [
            (("FXD-02", "2"), "6.3 Audit report")]
        cell = RS.search(s, a, ma, "contingency reserve", on=TODAY).hits
        assert [(rx.ref_of[h.chunk.revision_id], h.chunk.section) for h in cell] == [(("FXD-06", "1"), "2 Reserves")]


# ---------- the approved revision filter and historical search (R-87) ----------

@pytest.mark.parametrize("name", ADAPTERS)
def test_only_approved_in_effect_revisions_are_retrievable_by_default(rx, name):
    with rx.session() as s:
        a, ma = rx.adapter(s, name), rx.access(s, "ma")
        assert {rx.ref_of[r] for r in RS.allowed_revision_ids(s, ma, on=TODAY)} == {
            ("FXD-01", "B"), ("FXD-02", "2"), ("FXD-04", "2"), ("FXD-05", "1"), ("FXD-06", "1")}
        review = RS.search(s, a, ma, "reviewed months", on=TODAY)
        assert review.revision_filter == "approved_in_effect" and review.notice is None
        assert rx.found(review) == [("FXD-01", "B")]                        # never A (superseded) or C (draft)
        assert all(not h.historical and RS.label(h) is None for h in review.hits)
        assert rx.found(RS.search(s, a, ma, "effectiveness checked", on=TODAY)) == [("FXD-04", "2")]   # not 3 yet
        assert rx.found(RS.search(s, a, ma, "effectiveness checked", on=date(2027, 1, 2))) == [("FXD-04", "3")]
        assert RS.search(s, a, ma, "suppliers yearly", on=TODAY).hits == ()            # FXD-03 expired
        assert RS.search(s, a, ma, "gauges calibrated", on=TODAY).hits == ()           # FXD-07 obsolete


@pytest.mark.parametrize("name", ADAPTERS)
def test_historical_search_is_explicit_and_labelled(rx, name):
    with rx.session() as s:
        a, auditor = rx.adapter(s, name), rx.access(s, "eng_auditor")
        old = RS.search(s, a, auditor, "reviewed months", on=TODAY, historical=True, as_of=date(2025, 6, 1))
        assert old.revision_filter == "historical" and old.notice == RS.HISTORICAL_LINE
        assert rx.found(old) == [("FXD-01", "A")]
        assert [RS.label(h) for h in old.hits] == ["historical, superseded 2026-03-01"]
        every = RS.search(s, a, auditor, "reviewed months", on=TODAY, historical=True)
        assert sorted(rx.found(every)) == [("FXD-01", "A"), ("FXD-01", "B")]     # never the draft C
        gauges = RS.search(s, a, auditor, "gauges calibrated", on=TODAY, historical=True)
        assert rx.found(gauges) == [("FXD-07", "1")]
        assert [RS.label(h) for h in gauges.hits] == ["historical, obsolete 2026-10-01"]
        with pytest.raises(ValueError):
            RS.search(s, a, auditor, "reviewed months", on=TODAY, as_of=date(2025, 6, 1))


def test_a_superseded_revision_never_appears_in_default_results_on_any_date(rx):
    """On random dates: at most one revision per document is allowed, never a draft, and never a revision whose
    successor is already in effect (FXD-04 rev 2 carries status ``superseded`` but still answers until rev 3's
    effective date, 2027-01-01: the in-effect rule, R-87)."""
    rng = random.Random(20261201)
    with rx.session() as s:
        ma = rx.access(s, "ma")
        revisions = {r.id: r for r in s.scalars(select(DocumentRevision))}
        for _ in range(60):
            on = date(2024, 6, 1) + timedelta(days=rng.randrange(0, 1400))
            allowed = [revisions[i] for i in RS.allowed_revision_ids(s, ma, on=on)]
            assert len({r.document_id for r in allowed}) == len(allowed)
            for r in allowed:
                assert r.status in ("approved", "superseded") and r.effective_date <= on
                if r.superseded_by_revision_id is not None:
                    assert revisions[r.superseded_by_revision_id].effective_date > on


# ---------- grants: can_read before ranking, no leak (R-93, R-96, R-44) ----------

@pytest.mark.parametrize("name", ADAPTERS)
def test_can_read_filters_before_ranking(rx, name):
    """A query every document matches, limit 1: VIEWER (public only) still gets FXD-05. Had the adapter ranked first
    and the filter run after, the single best hit would be another document and VIEWER would get nothing."""
    seen: list[RetrievalQuery] = []
    with rx.session() as s:
        inner, viewer = rx.adapter(s, name), rx.access(s, "viewer")

        class Spy:
            adapter_id, integration_mode = inner.adapter_id, inner.integration_mode

            def search(self, q):
                seen.append(q)
                return inner.search(q)
        top = RS.search(s, Spy(), viewer, "fixture", on=TODAY, limit=1)
        assert rx.found(top) == [("FXD-05", "1")]
        assert {rx.ref_of[r] for r in seen[0].allowed_revision_ids} == {("FXD-05", "1")}
        unfiltered = inner.search(replace(seen[0], allowed_revision_ids=frozenset(rx.rev.values())))
        assert [h.chunk.revision_id for h in unfiltered] != [rx.rev["FXD-05", "1"]]


def _assert_denied_document_leaks_nothing(rx, s, a) -> None:
    auditor = rx.access(s, "eng_auditor")
    denied = RS.search(s, a, auditor, "Project Alder contingency reserve", on=TODAY)
    unknown = RS.search(s, a, auditor, "office walls colour", on=TODAY)
    assert denied == unknown == RS.SearchResult("approved_in_effect", ())    # no hit, count, title, snippet or score
    assert rx.rev["FXD-06", "1"] not in RS.allowed_revision_ids(s, auditor, on=TODAY)
    viewer = rx.access(s, "viewer")
    assert RS.search(s, a, viewer, "reviewed months", on=TODAY) == unknown     # G12: internal above public
    assert RS.search(s, a, viewer, "reviewed months", on=TODAY, historical=True).hits == ()


@pytest.mark.parametrize("name", ADAPTERS)
def test_a_denied_document_leaks_nothing(rx, name):
    with rx.session() as s:
        a = rx.adapter(s, name)
        _assert_denied_document_leaks_nothing(rx, s, a)
        s.flush()
        assert s.scalars(select(AuditEvent).where(AuditEvent.action == "retrieval.adapter_violation")).all() == []


@pytest.mark.parametrize("name", ADAPTERS)
def test_mutation_removing_the_can_read_filter_is_caught(rx, name, monkeypatch):
    """With ``can_read`` replaced by "always allowed", the denial test above must fail."""
    with rx.session() as s:
        a = rx.adapter(s, name)
        monkeypatch.setattr(RS, "can_read", lambda access, doc, r: True)
        with pytest.raises(AssertionError):
            _assert_denied_document_leaks_nothing(rx, s, a)


@pytest.mark.parametrize("name", ADAPTERS)
def test_md_reads_documents_and_a_role_without_a_grant_cannot(rx, name):
    with rx.session() as s:
        a = rx.adapter(s, name)
        md = rx.access(s, "md")
        assert md.ceilings["document"] == ("confidential", "all")              # R-96
        assert rx.found(RS.search(s, a, md, "contingency reserve", on=TODAY)) == [("FXD-06", "1")]
        assert rx.found(RS.search(s, a, md, "reviewed months", on=TODAY)) == [("FXD-01", "B")]
        for g in s.scalars(select(DocumentGrant).where(DocumentGrant.role == "MD")):
            g.revoked_at = utcnow()
        s.flush()
        md = rx.access(s, "md")
        assert "document" not in md.ceilings
        assert RS.allowed_revision_ids(s, md, on=TODAY) == frozenset()
        assert RS.search(s, a, md, "contingency reserve", on=TODAY).hits == ()
        assert RS.search(s, a, md, "reviewed months", on=TODAY, historical=True).hits == ()


def test_a_hit_outside_the_allowed_set_is_dropped_and_audited(rx):
    with rx.session() as s:
        inner, auditor = rx.adapter(s, "reference"), rx.access(s, "eng_auditor")
        secret = IG.indexable(s, rx.rev["FXD-06", "1"]).chunks[0].locator
        draft = IG.indexable(s, rx.rev["FXD-01", "C"]).chunks[-1].locator

        class Rogue:                                      # ignores allowed_revision_ids (a test double)
            adapter_id, integration_mode = "rogue", "test"

            def search(self, q):
                return [RetrievalHit(secret, 9.0, "rogue"), RetrievalHit(draft, 8.0, "rogue"),
                        *inner.search(q)]
        result = RS.search(s, Rogue(), auditor, "reviewed months", on=TODAY)
        assert rx.found(result) == [("FXD-01", "B")]
        s.flush()
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "retrieval.adapter_violation")
                           .order_by(AuditEvent.id)).all()
        assert [e.detail for e in events] == [{"adapter_id": "rogue", "chunk_id": secret.chunk_id},
                                              {"adapter_id": "rogue", "chunk_id": draft.chunk_id}]


@pytest.mark.parametrize("name", ADAPTERS)
def test_remove_revision_removes_index_entries_only(rx, name):
    with rx.session() as s:
        a, ma = rx.adapter(s, name), rx.access(s, "ma")
        rid = rx.rev["FXD-01", "B"]
        a.remove_revision(rid)
        s.flush()
        assert RS.search(s, a, ma, "reviewed months", on=TODAY).hits == ()
        assert IG.stored_chunks(s, rid) and s.get(DocumentRevision, rid).status == "approved"
        a.index_revision(IG.indexable(s, rid))
        assert rx.found(RS.search(s, a, ma, "reviewed months", on=TODAY)) == [("FXD-01", "B")]
        health = a.health()
        assert health.ok and health.integration_mode == "test" and health.adapter_id == name
