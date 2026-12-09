"""Extractive cited answers and the golden question set G1 to G17 (MVP-2; ADR 0009 (c), (d), (h); R-88, R-89, R-95,
R-99). Synthetic fixtures only (FXD-01 to FXD-07); application clock 2026-12-01 (G8: 2027-01-02).

The golden set runs on the ``reference`` adapter everywhere and on ``pg-fts`` on PostgreSQL
(``scripts\\run-pg-tests.bat``, ``tests/test_postgres.py``); only the PostgreSQL run is exit evidence (R-83). Every
revision is ingested and indexed, drafts included, so the tests show the filter and the re-check, not an empty
index, keep a revision out."""
from __future__ import annotations

import functools
import random
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from qms_os.answers import golden as GS
from qms_os.answers import service as A
from qms_os.answers import terms as T
from qms_os.auth.testing import TestIdentityProvider
from qms_os.db import create_all, make_engine, make_sessionmaker
from qms_os.documents.fixtures import load_documents
from qms_os.evidence import local as L
from qms_os.fixtures import load
from qms_os.main import create_app
from qms_os.models import AuditEvent, Document, DocumentRevision, ModelEgressLog, User
from qms_os.providers.gateway import ProviderGateway
from qms_os.retrieval import ingest as IG
from qms_os.retrieval import service as RS
from qms_os.retrieval.adapters import PgFtsAdapter, ReferenceAdapter
from qms_os.retrieval.contract import RetrievalHit, RetrievalQuery

TODAY = GS.TODAY
ADAPTERS = ["reference", "pg-fts"]
ANSWERS = "/api/v1/answers"


def _store(tmp_path, monkeypatch, name="store"):
    if L.git_work_tree_of(tmp_path) is not None:          # workstation only; see tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    return L.LocalContentStore(L.init_store(tmp_path / name, "test"), qms_mode="test")


def _index_all(s, a):
    for rid in s.scalars(select(DocumentRevision.id).order_by(DocumentRevision.id)):
        a.index_revision(IG.indexable(s, rid))
    return a


@pytest.fixture
def ax(engine, tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    maker = make_sessionmaker(engine)
    with maker() as s:
        load_documents(s, store)
        s.flush()
        for rid in s.scalars(select(DocumentRevision.id).order_by(DocumentRevision.id)):
            IG.ingest_revision(s, store, rid)
        GS.ensure_agents(s)
        s.commit()
        revs = {(d.doc_ref, r.revision_label): r.id for d, r in s.execute(
            select(Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}

    class Ax:
        session = maker
        rev = revs
        ref_of = {v: k for k, v in revs.items()}

        def __init__(self):
            self.store = store

        def adapter(self, s, name: str):
            if name == "pg-fts" and s.get_bind().dialect.name != "postgresql":
                pytest.skip("pg-fts runs on PostgreSQL only (scripts\\run-pg-tests.bat)")
            return _index_all(s, PgFtsAdapter(s) if name == "pg-fts" else ReferenceAdapter())

        def ask(self, s, a, gid_or_golden, **kw) -> A.Answer:
            g = GS.BY_ID[gid_or_golden] if isinstance(gid_or_golden, str) else gid_or_golden
            access, person, agent_id = GS.access_for(s, g.asker)
            return A.answer(s, a, access, g.question, actor=person, on=kw.pop("on", g.clock),
                            historical=g.historical, as_of=g.as_of, store=self.store, agent_id=agent_id, **kw)

        def events(self, s, action):
            return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))

    return Ax()


# ---------- the golden set (R-95) ----------

@pytest.mark.parametrize("name", ADAPTERS)
@pytest.mark.parametrize("gid", [g.gid for g in GS.GOLDEN])
def test_golden_question(ax, name, gid):
    with ax.session() as s:
        o = GS.run(s, ax.adapter(s, name), GS.BY_ID[gid], store=ax.store)
        assert o.problems == (), o.got


@pytest.mark.parametrize("name", ADAPTERS)
def test_the_whole_golden_set_passes_with_the_tuned_selection(ax, name):
    with ax.session() as s:
        outcomes = GS.evaluate(s, ax.adapter(s, name), store=ax.store)
        assert {o.gid: o.problems for o in outcomes if not o.passed} == {}
        assert len(outcomes) == 17


@pytest.mark.parametrize("name", ADAPTERS)
def test_exact_citations_quote_the_revision_text_at_the_span_with_a_matching_hash(ax, name):
    with ax.session() as s:
        a = ax.adapter(s, name)
        for gid in ("G1", "G4", "G5", "G9", "G10", "G16", "G17"):
            ans = ax.ask(s, a, gid)
            assert ans.policy_status == "answered" and ans.revision_filter == "approved_in_effect"
            for c in ans.citations:
                text = IG.revision_text(s, ax.store, c.locator.revision_id)
                assert text[c.quote_start:c.quote_end] == c.quote
                assert IG.sha256_text(c.quote) == c.quote_sha256
                assert IG.sha256_text(text[c.locator.char_start:c.locator.char_end]) == c.locator.sha256
                assert c.text in ans.written_response and f'"{c.quote}" {c.text}' in ans.written_response
                assert c.quote not in ans.spoken_summary
            assert ans.spoken_summary != ans.written_response
            assert ans.written_response.endswith(
                f"Sources:\n- {c.title}, revision {c.locator.revision_label}, effective {c.effective_date}")


def test_the_written_citation_format_is_exact():
    loc = A.ChunkLocator(1, 2, "FXD-01", 3, "B", "4.2 Review of documents", None, 0, 10, "0" * 64)
    assert A.citation_text(loc, 1184, 1391, "3f9a0c1d2b7e" + "0" * 52) == \
        "[FXD-01 rev B, §4.2, chars 1184–1391, sha256:3f9a0c1d2b7e]"
    assert A.citation_text(replace(loc, page=3), 1, 2, "a" * 64, "historical, superseded 2026-03-01") == \
        "[FXD-01 rev B, §4.2, p. 3, chars 1–2, sha256:aaaaaaaaaaaa; historical, superseded 2026-03-01]"
    assert A.citation_text(replace(loc, section=None, page=7), 1, 2, "b" * 64) == \
        "[FXD-01 rev B, p. 7, chars 1–2, sha256:bbbbbbbbbbbb]"
    assert not A.citable(replace(loc, section="Document control procedure (fixture)"))   # no number, no page
    assert not A.citable(replace(loc, section=None))


# ---------- the revision filter and historical search ----------

@pytest.mark.parametrize("name", ADAPTERS)
def test_g2_historical_search_is_labelled_and_opens_with_the_fixed_line(ax, name):
    with ax.session() as s:
        ans = ax.ask(s, ax.adapter(s, name), "G2")
        assert ans.revision_filter == "historical"
        assert ans.written_response.startswith(RS.HISTORICAL_LINE + "\n\n")
        (c,) = ans.citations
        assert c.historical and c.label == "historical, superseded 2026-03-01" and c.revision_status == "superseded"
        assert "approved" not in ans.spoken_summary and "superseded" in ans.spoken_summary


@pytest.mark.parametrize("name", ADAPTERS)
def test_answers_cite_only_the_revision_in_effect_on_random_dates(ax, name):
    """At most one revision per document is ever cited by default, and it is the one in effect on the date."""
    rng = random.Random(20261201)
    days = [date(2024, 6, 1) + timedelta(days=rng.randrange(0, 4 * 365)) for _ in range(25)]
    with ax.session() as s:
        a = ax.adapter(s, name)
        for d in days:
            for gid in ("G1", "G7"):
                ans = ax.ask(s, a, gid, on=d)
                assert len({c.locator.document_id for c in ans.citations}) == len(ans.citations)
                for c in ans.citations:
                    doc = s.get(Document, c.locator.document_id)
                    current = RS.in_effect_revision(s, doc, d)
                    assert current is not None and current.id == c.locator.revision_id, (gid, d)


class LeakyAdapter:
    """A test double that ignores ``allowed_revision_ids`` and returns every chunk of the given revisions."""
    adapter_id = "leaky"
    integration_mode = "test"

    def __init__(self, s, revision_ids, tamper=None):
        self.hits = [RetrievalHit(c.locator if tamper is None else tamper(c.locator), 1.0, self.adapter_id)
                     for rid in revision_ids for c in IG.indexable(s, rid).chunks]

    def search(self, query: RetrievalQuery):
        return list(self.hits)


FORBIDDEN = {                                     # for the auditor on 2026-12-01
    ("FXD-01", "A"): "superseded and displaced by rev B",
    ("FXD-01", "C"): "draft",
    ("FXD-03", "1"): "expired 2026-06-30",
    ("FXD-04", "3"): "approved, effective 2027-01-01 (future)",
    ("FXD-06", "1"): "confidential, above the auditor's internal ceiling",
    ("FXD-07", "1"): "obsolete",
}


def _all_revision_ids(s, *_a, **_k):
    return frozenset(s.scalars(select(DocumentRevision.id)))


def test_an_adapter_returning_forbidden_revisions_never_gets_them_cited(ax):
    with ax.session() as s:
        leaky = LeakyAdapter(s, [ax.rev[k] for k in FORBIDDEN])
        for g in GS.GOLDEN:
            if g.asker == GS.AUDITOR and not g.historical:
                ans = ax.ask(s, leaky, g)
                assert ans.citations == () and ans.written_response == A.NO_AUTHORISED_SOURCE, g.gid
        assert ax.events(s, "retrieval.adapter_violation")


def test_the_recheck_blocks_draft_superseded_obsolete_expired_future_and_above_ceiling(ax, monkeypatch):
    """If the allowed set were wrong (here: every revision), the per-citation re-check still refuses each one."""
    monkeypatch.setattr(RS, "allowed_revision_ids", _all_revision_ids)
    with ax.session() as s:
        leaky = LeakyAdapter(s, [ax.rev[k] for k in FORBIDDEN])
        questions = ["How often must controlled documents be reviewed?", "How often are suppliers re-evaluated?",
                     "Within how many days is corrective-action effectiveness checked?",
                     "What is the Project Alder contingency reserve?", "How often are gauges calibrated?"]
        access, person, _ = GS.access_for(s, GS.AUDITOR)
        for q in questions:
            ans = A.answer(s, leaky, access, q, actor=person, on=TODAY, store=ax.store)
            assert ans.citations == (), q
        reasons = {e.detail["reason"] for e in ax.events(s, "answer.citation_blocked")}
        assert reasons == {"not_in_effect", "above_ceiling"}          # superseded, expired, future, obsolete; FXD-06
        draft_chunks = {c.locator.chunk_id for c in IG.indexable(s, ax.rev[("FXD-01", "C")]).chunks}
        dropped = {e.detail["chunk_id"] for e in ax.events(s, "retrieval.adapter_violation")}
        assert dropped == draft_chunks         # a draft is also refused by the retrieval service's own status check


def test_mutation_removing_the_recheck_is_caught(ax, monkeypatch):
    """With a wrong allowed set and no re-check, a forbidden revision is cited: the re-check is what stops it."""
    monkeypatch.setattr(RS, "allowed_revision_ids", _all_revision_ids)
    monkeypatch.setattr(A, "verify", lambda s, hit, *a, **k: (None, s.get(A.DocumentChunk, hit.chunk.chunk_id)))
    with ax.session() as s:
        o = GS.run(s, ax.adapter(s, "reference"), GS.BY_ID["G11"], store=ax.store)
        assert not o.passed and o.got and "FXD-06" in o.got[0]
        o = GS.run(s, ax.adapter(s, "reference"), GS.BY_ID["G1"], store=ax.store)
        assert not o.passed                                       # rev A (superseded) or C (draft) is cited


def test_mutation_removing_the_effective_date_check_is_caught(ax, monkeypatch):
    def ignores_effective_date(s, doc, on):
        rows = list(s.scalars(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                             DocumentRevision.status.in_(("approved", "superseded")))))
        return max(rows, key=lambda r: (r.effective_date, r.id)) if rows and doc.status == "active" else None
    import qms_os.retrieval.service as RSmod
    monkeypatch.setattr(RSmod, "in_effect_revision", ignores_effective_date)
    monkeypatch.setattr(A, "in_effect_revision", ignores_effective_date)
    with ax.session() as s:
        o = GS.run(s, ax.adapter(s, "reference"), GS.BY_ID["G7"], store=ax.store)
        assert not o.passed and "FXD-04 rev 3" in o.got[0]       # the future revision is cited: caught


def test_mutation_removing_the_draft_exclusion_is_caught(ax, monkeypatch):
    """Drafts added to the allowed set are still refused twice: by the retrieval service's status check (audited
    ``retrieval.adapter_violation``) and by the answer re-check (``verify`` gives reason ``draft``)."""
    original = RS.allowed_revision_ids

    def with_drafts(s, access, **kw):
        return original(s, access, **kw) | frozenset(s.scalars(select(DocumentRevision.id).where(
            DocumentRevision.status == "draft")))
    monkeypatch.setattr(RS, "allowed_revision_ids", with_drafts)
    draft = ax.rev[("FXD-01", "C")]
    with ax.session() as s:
        o = GS.run(s, ax.adapter(s, "reference"), GS.BY_ID["G3"], store=ax.store)
        assert o.passed and "rev C" not in "".join(o.got)
        draft_chunks = {c.locator.chunk_id for c in IG.indexable(s, draft).chunks}
        assert {e.detail["chunk_id"] for e in ax.events(s, "retrieval.adapter_violation")} & draft_chunks
        hit = RS.Hit(IG.indexable(s, draft).chunks[-1].locator, 1.0, "reference", False, "draft", None, None)
        access, _, _ = GS.access_for(s, GS.MA)
        assert A.verify(s, hit, access, on=TODAY, historical=False, as_of=None)[0] == "draft"
        assert A.verify(s, hit, access, on=TODAY, historical=True, as_of=None)[0] == "draft"


# ---------- the re-check of the chunk hash ----------

def test_a_changed_chunk_hash_blocks_the_citation(ax):
    with ax.session() as s:
        b = ax.rev[("FXD-01", "B")]
        flipped = LeakyAdapter(s, [b], tamper=lambda loc: replace(loc, sha256=("0" if loc.sha256[0] != "0" else "1")
                                                                   + loc.sha256[1:]))
        ans = ax.ask(s, flipped, "G1")
        assert ans.citations == () and ans.written_response == A.NO_AUTHORISED_SOURCE
        assert {e.detail["reason"] for e in ax.events(s, "answer.citation_blocked")} == {"hash_mismatch"}
        assert ax.ask(s, LeakyAdapter(s, [b]), "G1").citations[0].text == GS.G01    # the untampered hit is cited


def test_a_shifted_span_blocks_the_citation(ax):
    with ax.session() as s:
        shifted = LeakyAdapter(s, [ax.rev[("FXD-01", "B")]],
                               tamper=lambda loc: replace(loc, char_start=loc.char_start + 1))
        assert ax.ask(s, shifted, "G1").citations == ()


def test_an_original_that_no_longer_matches_the_chunk_blocks_the_citation(ax, monkeypatch):
    """The revision text re-derived from the evidence store must still hash to the chunk's SHA-256."""
    monkeypatch.setattr(A, "revision_text", lambda s, store, rid: IG.revision_text(s, store, rid).replace(
        "24 months", "48 months"))
    with ax.session() as s:
        ans = ax.ask(s, ax.adapter(s, "reference"), "G1")
        assert ans.citations == ()
        assert {e.detail["reason"] for e in ax.events(s, "answer.citation_blocked")} == {"hash_mismatch"}


# ---------- G16 and G17 (DOCX) ----------

@pytest.mark.parametrize("name", ADAPTERS)
def test_g16_never_quotes_the_deleted_15_working_days(ax, name):
    with ax.session() as s:
        ans = ax.ask(s, ax.adapter(s, name), "G16")
        (c,) = ans.citations
        assert "10 working days" in c.quote and "15" not in c.quote
        assert "15 working days" not in ans.written_response and "15 working days" not in ans.spoken_summary
        assert c.text == GS.G05


@pytest.mark.parametrize("name", ADAPTERS)
def test_g17_cites_the_table_cell(ax, name):
    with ax.session() as s:
        ans = ax.ask(s, ax.adapter(s, name), "G17")
        (c,) = ans.citations
        assert c.locator.doc_ref == "FXD-06" and c.locator.section == "2 Reserves" and c.text == GS.G10
        assert "Contingency reserve\n8 % of the baseline" in c.quote
        assert c.classification == "confidential"


# ---------- the no-authorised-source reply ----------

@pytest.mark.parametrize("name", ADAPTERS)
def test_the_no_source_reply_is_identical_for_denied_expired_obsolete_and_missing(ax, name):
    with ax.session() as s:
        a = ax.adapter(s, name)
        bodies = {gid: ax.ask(s, a, gid).body() for gid in ("G6", "G11", "G12", "G13", "G14", "G15")}
        assert all(b == bodies["G15"] for b in bodies.values())
        assert bodies["G15"]["written_response"] == A.NO_AUTHORISED_SOURCE
        assert bodies["G15"]["spoken_summary"] == A.NO_AUTHORISED_SOURCE_SPOKEN
        assert bodies["G15"]["citations"] == [] and bodies["G15"]["policy_status"] == "no_authorised_source"


def test_a_denied_asker_still_runs_retrieval(ax, monkeypatch):
    """No early return before retrieval: the adapter is called for a denied question as for an unknown one."""
    calls = []
    with ax.session() as s:
        a = ax.adapter(s, "reference")
        original = a.search
        monkeypatch.setattr(a, "search", lambda q: calls.append(q.text) or original(q))
        ax.ask(s, a, "G11")
        ax.ask(s, a, "G15")
    assert len(calls) == 2


# ---------- no model provider; audit ----------

def test_no_model_provider_is_called(ax, monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("the answer service called a model provider")
    monkeypatch.setattr(ProviderGateway, "call", refuse)
    with ax.session() as s:
        assert all(o.passed for o in GS.evaluate(s, ax.adapter(s, "reference"), store=ax.store))
        assert s.scalar(select(ModelEgressLog.id)) is None
    assert A.INTEGRATION_MODE.value == "test" and A.GENERATED_BY == "extractive/1"


def test_audit_records_ids_only(ax):
    with ax.session() as s:
        a = ax.adapter(s, "reference")
        ax.ask(s, a, "G1")
        ax.ask(s, a, "G11")
        ax.ask(s, a, "G13")
        (given,) = ax.events(s, "answer.given")
        assert given.detail["chunk_ids"] and given.detail["adapter_id"] == "reference"
        nas = ax.events(s, "answer.no_authorised_source")
        assert len(nas) == 2 and nas[1].detail["agent_id"]
        fxd06 = {c.locator.chunk_id for c in IG.indexable(s, ax.rev[("FXD-06", "1")]).chunks}
        for e in (given, *nas):
            flat = repr(e.detail)
            assert "contingency" not in flat.lower() and "reviewed" not in flat and "24 months" not in flat
            assert not fxd06 & set(e.detail.get("chunk_ids", []))
            assert set(e.detail) <= {"adapter_id", "revision_filter", "chunk_ids", "agent_id"}


# ---------- terms and sentence units ----------

def test_sentence_units_follow_the_adr_split_rule():
    md = "### 4.2 Review of documents\n\nControlled documents are reviewed. Twice a year!\nNext line"
    assert [x.text for x in T.sentences(md, "4.2 Review of documents")] == [
        "Controlled documents are reviewed.", "Twice a year!", "Next line"]
    table = "2 Reserves\nItem\nValue\nContingency reserve\n8 % of the baseline"
    assert [x.text for x in T.sentences(table, "2 Reserves")] == [table.split("\n", 1)[1]]   # one unit
    assert [x.text for x in T.sentences("Continued text. More", "4.2 Review of documents")] == [
        "Continued text.", "More"]                                      # a continuation chunk has no heading line


def test_folding_and_the_retrieval_query():
    assert [T.fold(w) for w in ("reviewed", "documents", "commits", "issued", "working", "gauges", "process",
                                "policies", "boxes", "is")] == [
        "review", "document", "commit", "issu", "work", "gauge", "process", "policy", "box", "is"]
    assert T.content_terms("How often must controlled documents be reviewed?") == [
        "often", "controll", "document", "review"]
    assert T.retrieval_query("What is the document review interval?") == "document or review or interval"
    assert T.retrieval_query("What colour are the office walls?") == "colour or office or walls or wall"
    assert T.retrieval_query("or and not the") == ""


def test_the_reference_adapter_reads_or_as_alternatives():
    from qms_os.retrieval.adapters import or_groups
    assert or_groups("alpha or beta gamma OR delta") == [["alpha"], ["beta", "gamma"], ["delta"]]
    assert or_groups("alpha beta") == [["alpha", "beta"]]          # slice 3 keyword queries: every term needed
    assert or_groups("or or") == []


# ---------- tuning evidence (R-99) ----------

RECORDED_THRESHOLD_GRID = {          # (min_terms, min_share) -> failing golden questions; reference adapter, 1,200
    (1, Fraction(1, 4)): (), (1, Fraction(1, 3)): (), (1, Fraction(2, 5)): ("G3", "G17"),
    (1, Fraction(1, 2)): ("G3", "G17"), (1, Fraction(3, 5)): ("G3", "G10", "G17"),
    (1, Fraction(3, 4)): ("G2", "G3", "G9", "G10", "G17"),
    (2, Fraction(1, 4)): (), (2, Fraction(1, 3)): (), (2, Fraction(2, 5)): ("G3", "G17"),
    (2, Fraction(1, 2)): ("G3", "G17"), (2, Fraction(3, 5)): ("G3", "G10", "G17"),
    (2, Fraction(3, 4)): ("G2", "G3", "G9", "G10", "G17"),
    (3, Fraction(1, 4)): ("G2", "G3", "G9", "G10"), (3, Fraction(1, 3)): ("G2", "G3", "G9", "G10"),
    (3, Fraction(2, 5)): ("G2", "G3", "G9", "G10", "G17"), (3, Fraction(1, 2)): ("G2", "G3", "G9", "G10", "G17"),
    (3, Fraction(3, 5)): ("G2", "G3", "G9", "G10", "G17"), (3, Fraction(3, 4)): ("G2", "G3", "G9", "G10", "G17"),
}
RECORDED_MARGINS = {"G1": (3, 4), "G2": (2, 3), "G3": (2, 6), "G4": (4, 4), "G5": (5, 5), "G6": (0, 4),
                    "G7": (5, 5), "G8": (5, 5), "G9": (2, 3), "G10": (2, 4), "G11": (0, 4), "G12": (0, 4),
                    "G13": (0, 4), "G14": (0, 3), "G15": (0, 3), "G16": (5, 6), "G17": (3, 8)}
RECORDED_CHUNK_GRID = {60: ("G1", "G2", "G3", "G5", "G7", "G8", "G9", "G10", "G16", "G17"),
                       100: ("G2", "G3", "G9"), 120: (), 200: (), 1200: (), 2400: ()}


@pytest.mark.parametrize("name", ADAPTERS)
def test_threshold_grid_matches_the_recorded_tuning(ax, name):
    with ax.session() as s:
        a = ax.adapter(s, name)
        assert GS.threshold_grid(s, a, store=ax.store) == RECORDED_THRESHOLD_GRID
        assert GS.share_margins(s, a) == RECORDED_MARGINS
    assert (A.DEFAULT_SELECTION.min_terms, A.DEFAULT_SELECTION.min_share) == (2, Fraction(1, 3))
    assert IG.MAX_CHUNK_CHARS == 1200


def test_chunk_size_grid_matches_the_recorded_tuning(tmp_path, monkeypatch):
    """Each size ingests the corpus afresh into its own in-memory SQLite database (reference adapter)."""
    original = IG.chunk
    engines = []

    def build(size):
        monkeypatch.setattr(IG, "chunk", functools.partial(original, limit=size))
        eng = make_engine("sqlite://")
        create_all(eng)
        engines.append(eng)
        store = _store(tmp_path, monkeypatch, f"store-{size}")
        s = make_sessionmaker(eng)()
        load(s)
        load_documents(s, store)
        s.flush()
        for rid in s.scalars(select(DocumentRevision.id).order_by(DocumentRevision.id)):
            IG.ingest_revision(s, store, rid)
        GS.ensure_agents(s)
        s.flush()
        return s, _index_all(s, ReferenceAdapter()), store
    try:
        assert GS.chunk_size_grid(build, tuple(RECORDED_CHUNK_GRID)) == RECORDED_CHUNK_GRID
    finally:
        for e in engines:
            e.dispose()


# ---------- the answer endpoint ----------

@pytest.fixture
def http(ax, engine, clock):
    clock.d = TODAY
    with ax.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            _index_all(s, PgFtsAdapter(s))                       # pg-fts index entries, committed
            s.commit()
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=ax.store)
    client = TestClient(app)

    class Http:
        def ask(self, who, question, **extra):
            return client.post(ANSWERS, json={"question": question, **extra},
                               headers={TestIdentityProvider.header: str(ids[who])})
        raw = client
    return Http()


def test_the_answer_endpoint_answers_g1_with_the_exact_citation(http):
    r = http.ask(GS.AUDITOR, GS.BY_ID["G1"].question)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["policy_status"] == "answered" and body["integration_mode"] == "test"
    assert body["generated_by"] == "extractive/1" and body["revision_filter"] == "approved_in_effect"
    (c,) = body["citations"]
    assert c["citation"] == GS.G01 and c["doc_ref"] == "FXD-01" and c["revision_label"] == "B"
    assert c["quote"] in body["written_response"] and c["quote"] not in body["spoken_summary"]


def test_the_endpoint_no_source_reply_is_byte_identical_for_denied_and_missing(http):
    denied = http.ask(GS.AUDITOR, GS.BY_ID["G11"].question)          # FXD-06 exists, confidential
    missing = http.ask(GS.AUDITOR, GS.BY_ID["G15"].question)         # nothing about it exists
    viewer = http.ask(GS.VIEWER, GS.BY_ID["G12"].question)           # FXD-01 exists, internal
    expired = http.ask(GS.AUDITOR, GS.BY_ID["G6"].question)
    obsolete = http.ask(GS.AUDITOR, GS.BY_ID["G14"].question)
    assert {r.status_code for r in (denied, missing, viewer, expired, obsolete)} == {200}
    assert denied.content == missing.content == viewer.content == expired.content == obsolete.content
    assert denied.json()["written_response"] == A.NO_AUTHORISED_SOURCE


def test_the_endpoint_historical_search_and_its_validation(http):
    r = http.ask(GS.AUDITOR, GS.BY_ID["G2"].question, historical=True, as_of="2025-06-01")
    assert r.status_code == 200 and r.json()["citations"][0]["citation"] == GS.G02
    assert http.ask(GS.AUDITOR, "x", as_of="2025-06-01").status_code == 422          # as_of needs historical
    assert http.ask(GS.AUDITOR, "x" * 501).status_code == 422
    assert http.ask(GS.AUDITOR, "x", principal=1).status_code == 422                 # extra fields refused


def test_the_endpoint_needs_a_signed_in_person(http):
    assert http.raw.post(ANSWERS, json={"question": "How often?"}).status_code == 401
