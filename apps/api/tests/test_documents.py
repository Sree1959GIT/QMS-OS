"""Controlled documents (MVP-2 slices 1 and 2; ADR 0009 (b), (g); R-85 to R-87, R-93): the fixture corpus FXD-01 to
FXD-07, per-role document reads with a denied read that leaks nothing, the in-effect rule, digest-bound revision
approval with supersession, and obsoletion by a different approver. Synthetic fixtures only; application clock
2026-12-01 (ADR 0009 (h))."""
from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from qms_os.auth.testing import TestIdentityProvider
from qms_os.db import make_sessionmaker
from qms_os.documents import digest as DG
from qms_os.documents import fixture_docx
from qms_os.documents import service as DS
from qms_os.documents.fixtures import CORPUS, load_documents
from qms_os.evidence import local as L
from qms_os.evidence import service as EV
from qms_os.main import create_app
from qms_os.models import (
    AuditEvent,
    Document,
    DocumentObsoletion,
    DocumentRevision,
    DocumentRevisionApproval,
    EvidenceObject,
    User,
)

DOCS = "/api/v1/documents"
TODAY = date(2026, 12, 1)
ALL = {f"FXD-0{n}" for n in range(1, 8)}


@pytest.fixture
def dx(engine, clock, tmp_path, monkeypatch):
    if L.git_work_tree_of(tmp_path) is not None:          # workstation only; see tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    clock.d = TODAY
    maker = make_sessionmaker(engine)
    with maker() as s:
        load_documents(s, store)
        s.commit()
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        docs = {d.doc_ref: d.id for d in s.scalars(select(Document))}
        revs = {(d.doc_ref, r.revision_label): r.id for d, r in s.execute(
            select(Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=store)
    client = TestClient(app)

    class Dx:
        users, doc, rev = ids, docs, revs
        session = maker
        http = client

        def as_(self, who):
            from conftest import _As
            return _As(client, {TestIdentityProvider.header: str(ids[who])})

        def put(self, data: bytes, mime="text/markdown", classification="internal", owner="qa_head") -> str:
            with maker() as s:
                row, _ = EV.store_object(s, store, data=data, mime=mime, owner_id=ids[owner],
                                         classification=classification, synthetic=True)
                s.commit()
                return row.sha256

        def events(self, action: str) -> list[AuditEvent]:
            with maker() as s:
                return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))

        def revision(self, rid: int) -> DocumentRevision:
            with maker() as s:
                r = s.get(DocumentRevision, rid)
                assert r is not None
                s.expunge(r)
                return r

    return Dx()


def _draft(dx, label="D", effective="2027-02-01", author="qa_head", ref="FXD-01") -> dict:
    sha = dx.put(f"# Document control procedure (fixture)\n\nRevision {label}, synthetic.\n".encode())
    r = dx.as_(author).post(f"{DOCS}/{dx.doc[ref]}/revisions", {
        "revision_label": label, "evidence_sha256": sha, "classification": "internal", "effective_date": effective})
    assert r.status_code == 200, r.text
    return r.json()


def _submitted(dx, **kw) -> dict:
    d = _draft(dx, **kw)
    r = dx.as_(kw.get("author", "qa_head")).post(f"{DOCS}/revisions/{d['id']}/submit")
    assert r.status_code == 200, r.text
    assert r.json()["submitted"] is True and r.json()["status"] == "draft"
    return r.json()


def _approve(dx, who, rev: dict, digest: str | None = None):
    return dx.as_(who).post(f"{DOCS}/revisions/{rev['id']}/approve", {"digest": digest or rev["digest"]})


# ---------- the fixture corpus ----------

def test_fixture_corpus_loads_with_the_adr_statuses_and_reproducible_docx(dx):
    with dx.session() as s:
        docs = {d.doc_ref: d for d in s.scalars(select(Document))}
        assert set(docs) == ALL
        assert {k: d.classification for k, d in docs.items()} == {
            "FXD-01": "internal", "FXD-02": "internal", "FXD-03": "internal", "FXD-04": "internal",
            "FXD-05": "public", "FXD-06": "confidential", "FXD-07": "internal"}
        assert {k for k, d in docs.items() if d.status == "obsolete"} == {"FXD-07"}
        status = {(d.doc_ref, r.revision_label): r.status for d, r in s.execute(
            select(Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}
        assert status == {("FXD-01", "A"): "superseded", ("FXD-01", "B"): "approved", ("FXD-01", "C"): "draft",
                          ("FXD-02", "2"): "approved", ("FXD-03", "1"): "approved", ("FXD-04", "2"): "superseded",
                          ("FXD-04", "3"): "approved", ("FXD-05", "1"): "approved", ("FXD-06", "1"): "approved",
                          ("FXD-07", "1"): "obsolete"}
        for r in s.scalars(select(DocumentRevision).where(DocumentRevision.status != "draft")):
            d = s.get(Document, r.document_id)
            assert r.submitted_digest == DS.digest_of(d, r)                  # every approval is digest-bound
            assert s.scalar(select(DocumentRevisionApproval.digest).where(
                DocumentRevisionApproval.revision_id == r.id)) == r.submitted_digest
        a, b = s.get(DocumentRevision, dx.rev["FXD-01", "A"]), s.get(DocumentRevision, dx.rev["FXD-01", "B"])
        assert a.superseded_by_revision_id == b.id
        o = s.scalar(select(DocumentObsoletion))
        assert o.document_id == docs["FXD-07"].id and o.proposed_by_id != o.approver_id
        # text originals are in the evidence store; the DOCX originals are referenced by hash (DOCX MIME: slice 3)
        stored = set(s.scalars(select(EvidenceObject.sha256)))
        for spec in CORPUS:
            for rv in spec.revisions:
                assert (hashlib.sha256(rv.data).hexdigest() in stored) is (rv.mime in ("text/plain", "text/markdown"))
    for build in (fixture_docx.fxd02, fixture_docx.fxd06):
        assert build() == build() and build().startswith(b"PK\x03\x04")


def test_docx_fixtures_hold_the_tracked_deletion_and_the_table_cell():
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(fixture_docx.fxd02())) as z:
        xml = z.read("word/document.xml").decode()
    assert "<w:del " in xml and "15 working days" in xml and "<w:ins " in xml and "10 working days" in xml
    assert 'w:val="Heading2"' in xml and "5.1 Auditor independence" in xml and "<!DOCTYPE" not in xml
    with zipfile.ZipFile(io.BytesIO(fixture_docx.fxd06())) as z:
        xml = z.read("word/document.xml").decode()
    assert "<w:tbl>" in xml and "Contingency reserve" in xml and "8 % of the baseline" in xml


# ---------- reads (R-93, R-44) ----------

@pytest.mark.parametrize("who, expected", [
    ("viewer", {"FXD-05"}),                                       # VIEWER: public
    ("eng_auditor", ALL - {"FXD-06"}),                            # AUDITOR: internal
    ("qa_head", ALL - {"FXD-06"}),                                # department heads (AUDITEE): internal
    ("eng_head", ALL - {"FXD-06"}),                               # its own department's confidential one too: no
    ("ma", ALL),                                                  # MA: confidential
    ("md", set()),                                                # no document grant: nothing
])
def test_each_role_reads_exactly_the_documents_at_or_below_its_ceiling(dx, who, expected):
    r = dx.as_(who).get(DOCS)
    assert r.status_code == 200 and isinstance(r.json(), list)
    assert {d["doc_ref"] for d in r.json()} == expected
    for ref in ALL:
        assert dx.as_(who).get(f"{DOCS}/{dx.doc[ref]}").status_code == (200 if ref in expected else 404)


def test_a_denied_read_leaks_no_title_count_or_existence(dx):
    missing = 10 ** 6
    for who, ref, label in (("viewer", "FXD-01", "B"), ("eng_auditor", "FXD-06", "1"), ("md", "FXD-05", "1")):
        u = dx.as_(who)
        denied, absent = u.get(f"{DOCS}/{dx.doc[ref]}"), u.get(f"{DOCS}/{missing}")
        assert (denied.status_code, denied.json()) == (absent.status_code, absent.json()) == (
            404, {"detail": "document not found"})
        rd, ra = u.get(f"{DOCS}/revisions/{dx.rev[ref, label]}"), u.get(f"{DOCS}/revisions/{missing}")
        assert (rd.status_code, rd.json()) == (ra.status_code, ra.json()) == (
            404, {"detail": "document revision not found"})
        for path in (f"{DOCS}/{{}}/revisions", f"{DOCS}/{{}}/obsoletion"):
            body = {"revision_label": "Z", "evidence_sha256": "0" * 64, "classification": "confidential"} \
                if path.endswith("revisions") else {"reason": "x"}
            a, b = u.post(path.format(dx.doc[ref]), body), u.post(path.format(missing), body)
            assert (a.status_code, a.json()) == (b.status_code, b.json()) == (404, {"detail": "document not found"})
        listing = u.get(DOCS).text
        title = next(spec.title for spec in CORPUS if spec.ref == ref)
        assert ref not in listing and title not in listing
    # the list is a bare list of readable rows: no total or count that would reveal hidden documents
    assert all(set(row) == {"id", "doc_ref", "title", "owning_department_id", "classification", "status",
                            "created_by_id", "created_at", "obsoleted_at", "in_effect_on", "in_effect_revision_id"}
               for row in dx.as_("viewer").get(DOCS).json())


def test_a_draft_revision_is_read_only_by_contributors_authors_and_approvers(dx):
    c = dx.rev["FXD-01", "C"]
    assert dx.as_("qa_head").get(f"{DOCS}/revisions/{c}").status_code == 200        # author and process owner
    assert dx.as_("ma").get(f"{DOCS}/revisions/{c}").status_code == 200             # qualified approver
    assert dx.as_("eng_auditor").get(f"{DOCS}/revisions/{c}").status_code == 404    # grant reader, not a party
    shown = {r["revision_label"] for r in dx.as_("eng_auditor").get(f"{DOCS}/{dx.doc['FXD-01']}").json()["revisions"]}
    assert shown == {"A", "B"}


def test_document_routes_need_a_signed_in_human(dx):
    assert dx.http.get(DOCS).status_code == 401
    assert dx.http.get(f"{DOCS}/{dx.doc['FXD-05']}").status_code == 401


# ---------- the in-effect rule (R-87) ----------

def _in_effect(dx, on: date) -> dict[str, str]:
    with dx.session() as s:
        out = {}
        for doc in s.scalars(select(Document)):
            r = DS.in_effect_revision(s, doc, on)
            if r is not None:
                out[doc.doc_ref] = r.revision_label
        return out


def test_in_effect_rule_on_the_adr_dates(dx):
    assert _in_effect(dx, TODAY) == {"FXD-01": "B", "FXD-02": "2", "FXD-04": "2", "FXD-05": "1", "FXD-06": "1"}
    assert _in_effect(dx, date(2027, 1, 2)) == {"FXD-01": "B", "FXD-02": "2", "FXD-04": "3", "FXD-05": "1",
                                                "FXD-06": "1"}
    assert _in_effect(dx, date(2025, 6, 1)) == {"FXD-01": "A", "FXD-03": "1"}
    row = next(d for d in dx.as_("ma").get(DOCS).json() if d["doc_ref"] == "FXD-04")
    assert row["in_effect_revision_id"] == dx.rev["FXD-04", "2"]          # rev 3 is approved but not yet in effect
    row = next(d for d in dx.as_("ma").get(DOCS, params={"on": "2027-01-02"}).json() if d["doc_ref"] == "FXD-04")
    assert row["in_effect_revision_id"] == dx.rev["FXD-04", "3"]


def test_at_most_one_revision_per_document_is_in_effect_on_any_date(dx):
    """The ADR's conjunctive rule, evaluated literally per revision, against ``in_effect_revision``."""
    rnd = random.Random(20261201)
    with dx.session() as s:
        docs = list(s.scalars(select(Document)))
        revs = list(s.scalars(select(DocumentRevision)))
        for _ in range(300):
            d = date(2024, 6, 1) + timedelta(days=rnd.randrange(0, 1300))
            for doc in docs:
                mine = [r for r in revs if r.document_id == doc.id]
                literal = [r for r in mine if r.status in ("approved", "superseded") and doc.status == "active"
                           and r.effective_date <= d and (r.expiry_date is None or r.expiry_date > d)
                           and not any(o.status in ("approved", "superseded") and o.effective_date <= d
                                       and (o.effective_date, o.id) > (r.effective_date, r.id) for o in mine)]
                assert len(literal) <= 1
                found = DS.in_effect_revision(s, doc, d)
                assert [found] == literal if literal else found is None, (doc.doc_ref, d)


# ---------- digest-bound revision approval (R-86) ----------

def test_digest_is_canonical_and_covers_every_field():
    base = dict(doc_ref="FXD-09", title="Révision", revision_label="A", effective_date=date(2027, 1, 1),
                expiry_date=None, classification="internal", evidence_sha256="a" * 64)
    d = DG.revision_digest(**base)
    assert DG.revision_digest(**(base | {"title": "Révision"})) == d               # NFC-normalised
    for k, v in (("doc_ref", "FXD-10"), ("title", "Other"), ("revision_label", "B"),
                 ("effective_date", date(2027, 1, 2)), ("expiry_date", date(2028, 1, 1)),
                 ("classification", "confidential"), ("evidence_sha256", "b" * 64)):
        assert DG.revision_digest(**(base | {k: v})) != d, k


def test_self_approval_is_refused_and_audited(dx):
    for author in ("qa_head", "ma"):                         # both are qualified approvers of a quality document
        rev = _submitted(dx, label=f"S-{author}", author=author)
        r = _approve(dx, author, rev)
        assert r.status_code == 403
        assert dx.revision(rev["id"]).status == "draft"
        refused = [e for e in dx.events("document.revision.approval_refused") if e.entity_id == rev["id"]]
        assert len(refused) == 1 and refused[0].detail.get("reason") == "self"


def test_a_stale_digest_is_refused_and_audited(dx):
    rev = _submitted(dx)
    first = rev["digest"]
    qa = dx.as_("qa_head")
    assert qa.post(f"{DOCS}/revisions/{rev['id']}/withdraw").status_code == 200
    assert qa.patch(f"{DOCS}/revisions/{rev['id']}", {"effective_date": "2027-02-02"}).status_code == 200
    second = qa.post(f"{DOCS}/revisions/{rev['id']}/submit").json()["digest"]
    assert second != first
    r = _approve(dx, "ma", rev, digest=first)
    assert r.status_code == 409
    assert dx.events("document.revision.approval_refused")[-1].detail.get("reason") == "digest_mismatch"
    assert dx.revision(rev["id"]).status == "draft"
    assert _approve(dx, "ma", rev, digest=second).status_code == 200


def test_a_revision_changed_after_submission_is_refused_even_with_the_stored_digest(dx):
    rev = _submitted(dx)
    with dx.session() as s:                                  # a draft row is not frozen: simulate a stray change
        s.execute(text("update document_revisions set effective_date = :d where id = :i"),
                  {"d": "2027-03-03", "i": rev["id"]})
        s.commit()
    r = _approve(dx, "ma", rev)
    assert r.status_code == 409
    assert dx.events("document.revision.approval_refused")[-1].detail.get("reason") == "digest_mismatch"
    assert dx.revision(rev["id"]).status == "draft"


def test_a_submitted_draft_cannot_be_edited(dx):
    rev = _submitted(dx)
    r = dx.as_("qa_head").patch(f"{DOCS}/revisions/{rev['id']}", {"effective_date": "2027-05-05"})
    assert r.status_code == 409


def test_superseding_approves_the_new_revision_and_supersedes_the_old_atomically(dx):
    rev = _submitted(dx, effective="2027-02-01")
    r = _approve(dx, "ma", rev)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    b = dx.revision(dx.rev["FXD-01", "B"])
    assert b.status == "superseded" and b.superseded_by_revision_id == rev["id"]
    with dx.session() as s:
        assert s.scalar(select(DocumentRevisionApproval.digest).where(
            DocumentRevisionApproval.revision_id == rev["id"])) == rev["digest"]
        assert len(list(s.scalars(select(DocumentRevision).where(
            DocumentRevision.document_id == dx.doc["FXD-01"], DocumentRevision.status == "approved")))) == 1
    assert _in_effect(dx, TODAY)["FXD-01"] == "B"                       # the new one answers from its date only
    assert _in_effect(dx, date(2027, 2, 1))["FXD-01"] == "D"
    assert [e.entity_id for e in dx.events("document.revision.superseded")] == [b.id]


def test_a_failure_after_superseding_leaves_both_revisions_unchanged(dx, monkeypatch):
    rev = _submitted(dx, effective="2027-02-01")
    real = DS.log

    def failing(s, actor, action, *a, **kw):
        if action == "document.revision.approved":
            raise RuntimeError("simulated failure after the supersession")
        return real(s, actor, action, *a, **kw)

    monkeypatch.setattr(DS, "log", failing)
    with pytest.raises(RuntimeError):
        _approve(dx, "ma", rev)
    assert dx.revision(dx.rev["FXD-01", "B"]).status == "approved"
    assert dx.revision(dx.rev["FXD-01", "B"]).superseded_by_revision_id is None
    assert dx.revision(rev["id"]).status == "draft"
    with dx.session() as s:
        assert s.scalar(select(DocumentRevisionApproval.id).where(
            DocumentRevisionApproval.revision_id == rev["id"])) is None


def test_an_older_revision_cannot_replace_a_newer_approved_one(dx):
    rev = _submitted(dx, effective="2026-01-01")                      # earlier than rev B (2026-03-01)
    assert _approve(dx, "ma", rev).status_code == 409
    assert dx.revision(dx.rev["FXD-01", "B"]).status == "approved"


def test_rejection_returns_the_draft_and_is_audited(dx):
    rev = _submitted(dx)
    r = dx.as_("ma").post(f"{DOCS}/revisions/{rev['id']}/reject", {"reason": "Synthetic reason (fixture)"})
    assert r.status_code == 200 and r.json()["submitted"] is False
    assert dx.events("document.revision.rejected")[-1].entity_id == rev["id"]


def test_a_draft_must_reference_an_original_in_the_evidence_store(dx):
    r = dx.as_("qa_head").post(f"{DOCS}/{dx.doc['FXD-01']}/revisions", {
        "revision_label": "X", "evidence_sha256": "f" * 64, "classification": "internal"})
    assert r.status_code == 422
    r = dx.as_("qa_head").post(f"{DOCS}/{dx.doc['FXD-01']}/revisions", {
        "revision_label": "X", "evidence_sha256": dx.put(b"# x (fixture)\n"), "classification": "public"})
    assert r.status_code == 422                                       # looser than the document's classification


# ---------- obsoletion (R-86) ----------

def test_obsoletion_needs_a_different_qualified_approver(dx):
    fxd05 = dx.doc["FXD-05"]
    assert dx.as_("ma").post(f"{DOCS}/{fxd05}/obsoletion", {"reason": "x"}).status_code == 403   # not the owner
    p = dx.as_("qa_head").post(f"{DOCS}/{fxd05}/obsoletion", {"reason": "Withdrawn (fixture)"})
    assert p.status_code == 200, p.text
    digest = p.json()["digest"]
    assert dx.as_("qa_head").post(f"{DOCS}/{fxd05}/obsoletion", {"reason": "again"}).status_code == 409

    r = dx.as_("qa_head").post(f"{DOCS}/{fxd05}/obsoletion/approve", {"digest": digest})
    assert r.status_code == 403
    r = dx.as_("eng_head").post(f"{DOCS}/{fxd05}/obsoletion/approve", {"digest": digest})
    assert r.status_code == 403
    r = dx.as_("ma").post(f"{DOCS}/{fxd05}/obsoletion/approve", {"digest": "0" * 64})
    assert r.status_code == 409
    assert [e.detail.get("reason") for e in dx.events("document.obsoletion.approval_refused")] == [
        "self", "not_qualified", "digest_mismatch"]
    assert dx.as_("ma").get(f"{DOCS}/{fxd05}").json()["status"] == "active"
    assert "FXD-05" in _in_effect(dx, TODAY)                          # still in effect until approved

    r = dx.as_("ma").post(f"{DOCS}/{fxd05}/obsoletion/approve", {"digest": digest})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    doc = dx.as_("ma").get(f"{DOCS}/{fxd05}").json()
    assert doc["status"] == "obsolete" and doc["in_effect_revision_id"] is None
    assert dx.revision(dx.rev["FXD-05", "1"]).status == "obsolete"
    assert "FXD-05" not in _in_effect(dx, TODAY)
    assert dx.as_("ma").post(f"{DOCS}/{fxd05}/obsoletion/approve", {"digest": digest}).status_code == 409
    assert dx.as_("qa_head").post(f"{DOCS}/{fxd05}/revisions", {
        "revision_label": "2", "evidence_sha256": dx.put(b"x (fixture)\n", mime="text/plain",
                                                         classification="public"),
        "classification": "public"}).status_code == 409


# ---------- database triggers (R-85, R-86) ----------

@pytest.mark.parametrize("sql", [
    "update document_revisions set effective_date = '2020-01-01' where id = :b",
    "update document_revisions set status = 'draft' where id = :b",
    "update document_revisions set evidence_sha256 = '{}' where id = :b".format("c" * 64),
    "delete from document_revisions where id = :c",
    "update document_revision_approvals set digest = '{}' where revision_id = :b".format("d" * 64),
    "delete from document_revision_approvals where revision_id = :b",
    "update document_obsoletions set reason = 'changed'",
    "delete from document_obsoletions",
    "update documents set title = 'Changed' where id = :doc",
    "delete from documents where id = :doc",
])
def test_triggers_refuse_changes_to_approved_records(dx, sql):
    params = {"b": dx.rev["FXD-01", "B"], "c": dx.rev["FXD-01", "C"], "doc": dx.doc["FXD-01"]}
    with dx.session() as s:
        with pytest.raises(DBAPIError):
            s.execute(text(sql), {k: v for k, v in params.items() if f":{k}" in sql})
            s.flush()
        s.rollback()


def test_triggers_allow_draft_edits_and_the_lifecycle_transitions(dx):
    with dx.session() as s:
        s.execute(text("update document_revisions set revision_label = 'C2' where id = :c"),
                  {"c": dx.rev["FXD-01", "C"]})
        s.commit()
    assert dx.revision(dx.rev["FXD-01", "C"]).revision_label == "C2"
