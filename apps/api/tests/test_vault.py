"""Vault export (MVP-4 slice 9; ADR 0011 (h); R-133 A, R-149). Mode ``test``; synthetic corpus FXD-01 to FXD-07.

Exit criterion of the slice (ADR 0011, *Slices*, row 9), test by test:
- "An agent's vault holds notes only for revisions it may read":
  ``test_a_vault_holds_a_note_for_each_approved_revision_its_agent_may_read_and_no_other``,
  ``test_an_agent_gets_nothing_of_a_revision_only_another_role_may_read``,
  ``test_a_role_change_takes_the_past_roles_revisions_away_at_once_and_from_the_folder``,
  ``test_a_revoked_grant_an_inactive_person_or_a_revoked_agent_empties_the_vault``,
  ``test_the_existing_read_check_is_the_only_one``.
- "each with revision id, SHA-256, classification and the derived label":
  ``test_each_note_carries_its_revision_id_sha256_classification_and_the_derived_label``.
- "rebuilding gives identical bytes": ``test_rebuilding_gives_identical_bytes``.
- "a hand-edited note comes back as a proposal only": ``test_a_hand_edited_note_comes_back_as_a_proposal_only``,
  ``test_an_edit_that_may_not_come_back_is_refused_and_its_text_kept_nowhere``,
  ``test_a_proposal_is_decided_once_by_a_qualified_person_who_is_not_the_vaults_person``,
  ``test_an_approved_edit_is_shown_labelled_in_that_vault_only_and_changes_no_document``.
- "a superseded revision's note is marked superseded":
  ``test_a_superseded_revisions_note_is_marked_superseded_on_the_next_export``.

The Admin's task: no past role's or other role's revisions (the two tests above); excluded content left out
(``test_excluded_content_is_left_out_of_the_export``, ``test_an_original_that_cannot_be_shown_whole_is_left_out``).
"""
from __future__ import annotations

import ast
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from test_auth_routes import _routes
from test_mail_sync import API, _imports

from qms_os.auth.keys import git_work_tree_of
from qms_os.auth.testing import TestIdentityProvider
from qms_os.db import Base, create_all, make_engine, make_sessionmaker
from qms_os.documents import service as DOC
from qms_os.documents.digest import revision_digest
from qms_os.documents.fixtures import load_documents
from qms_os.evidence import local as L
from qms_os.evidence.service import store_object
from qms_os.fixtures import load
from qms_os.mail import fixtures as MF
from qms_os.main import create_app
from qms_os.memory import rules as RL
from qms_os.models import (
    AgentProfile,
    AuditEvent,
    Delegation,
    Document,
    DocumentGrant,
    DocumentRevision,
    EvidenceObject,
    User,
    VaultNote,
    VaultNoteProposal,
)
from qms_os.services import access as ACC
from qms_os.services.common import Forbidden, NotFound
from qms_os.vault import folder as FO
from qms_os.vault import notes as N
from qms_os.vault import service as V
from qms_os.vault.__main__ import main as vault_cli

ROOT = "/api/v1/vault/proposals"
PERSON = "qa_auditor"                        # AUDITOR: reads up to internal
CONFIDENTIAL = "Alder"                       # a word of the only confidential document's title (FXD-06)
APPROVED_INTERNAL = {"FXD-01 B", "FXD-02 2", "FXD-03 1", "FXD-04 3", "FXD-05 1"}
DOC_TABLES = ("documents", "document_revisions", "document_revision_approvals", "document_obsoletions",
              "document_grants", "document_chunks", "evidence_objects", "memory_items", "memory_lesson_proposals")


class Vlt:
    """The fixture organisation, the document corpus in an evidence store, and a vaults folder."""

    def __init__(self, engine, clock, tmp_path):
        self.tmp, self.maker = tmp_path, make_sessionmaker(engine)
        self.store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
        self.folder = self.new_folder("vaults")
        with self.maker() as s:
            load_documents(s, self.store)
            s.commit()
            self.ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
            self.rev = {f"{d.doc_ref} {r.revision_label}": r.id for d, r in s.execute(select(
                Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}
        self.client = TestClient(create_app(engine=engine, today=clock, mode="test", evidence_store=self.store,
                                            identity_provider=TestIdentityProvider()))

    def new_folder(self, name: str) -> FO.VaultFolder:
        return FO.VaultFolder(FO.init_vaults(self.tmp / name, "test"), qms_mode="test")

    def agent(self, who=PERSON, ceiling="confidential") -> int:
        with self.maker() as s:
            a = AgentProfile(label=f"Fixture agent of {who}", person_id=self.ids[who], max_classification=ceiling,
                             enrolled_by_id=self.ids["md"])
            s.add(a)
            s.commit()
            return a.id

    def export(self, aid: int, folder=None) -> V.ExportResult:
        with self.maker() as s:
            r = V.export(s, self.store, folder or self.folder, aid)
            s.commit()
            return r

    def read_back(self, aid: int) -> list[V.EditResult]:
        with self.maker() as s:
            r = V.read_back(s, self.store, self.folder, aid)
            s.commit()
            return r

    def sync(self, aid: int) -> tuple[list[V.EditResult], V.ExportResult]:
        return self.read_back(aid), self.export(aid)

    def served(self, aid: int) -> dict[int, str]:
        with self.maker() as s:
            return V.read_notes(s, self.folder, s.get(AgentProfile, aid))

    def files(self, folder=None) -> dict[str, bytes]:
        root = (folder or self.folder).root
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
                if p.is_file() and p.name != FO.MARKER}

    def path(self, aid: int, name: str):
        with self.maker() as s:
            a = s.get(AgentProfile, aid)
            return self.folder.path_of(V.vault_id_of(a, s.get(User, a.person_id)), self.rev[name])

    def names(self, revision_ids) -> set[str]:
        ref = {v: k for k, v in self.rev.items()}
        return {ref[i] for i in revision_ids}

    def edit(self, aid: int, name: str, line="Ask the owner before the yearly review (fixture note).") -> bytes:
        p = self.path(aid, name)
        p.write_bytes(p.read_bytes() + line.encode("utf-8") + b"\n")
        return p.read_bytes()

    def change(self, fn) -> None:
        with self.maker() as s:
            fn(s)
            s.commit()

    def set_role(self, who: str, role: str) -> None:
        self.change(lambda s: setattr(s.get(User, self.ids[who]), "role", role))

    def revision(self, *, doc_ref="FXD-90", title="Fixture instruction", label="1", data=b"Plain fixture text.\n",
                 mime="text/plain", classification="internal", effective=date(2026, 6, 1), stored=True) -> int:
        """Another approved synthetic revision, written as the fixture loader writes them; a later revision of the
        same document supersedes its approved one."""
        with self.maker() as s:
            author, sha = self.ids["qa_head"], L.sha256_of(data)
            if stored:
                store_object(s, self.store, data=data, mime=mime, owner_id=author, classification=classification,
                             synthetic=True)
            doc = s.scalar(select(Document).where(Document.doc_ref == doc_ref))
            if doc is None:
                dept = s.get(User, author).department_id
                doc = Document(doc_ref=doc_ref, title=title, owning_department_id=dept, status="active",
                               classification=classification, created_by_id=author)
                s.add(doc)
                s.flush()
            old = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                          DocumentRevision.status == "approved"))
            r = DocumentRevision(document_id=doc.id, revision_label=label, status="draft", effective_date=effective,
                                 classification=classification, evidence_sha256=sha, mime_type=mime,
                                 created_by_id=author, submitted_by_id=author, submitted_digest=revision_digest(
                                     doc_ref=doc.doc_ref, title=doc.title, revision_label=label,
                                     effective_date=effective, expiry_date=None, classification=classification,
                                     evidence_sha256=sha))
            s.add(r)
            s.flush()
            r.status = "approved"
            if old is not None:
                old.status, old.superseded_by_revision_id = "superseded", r.id
            s.commit()
            self.rev[f"{doc_ref} {label}"] = r.id
            return r.id

    def events(self, prefix="vault") -> list[AuditEvent]:
        with self.maker() as s:
            return list(s.scalars(select(AuditEvent).where(AuditEvent.action.like(f"{prefix}%"))
                                  .order_by(AuditEvent.id)))

    def tables(self, names=DOC_TABLES) -> dict[str, list[str]]:
        with self.maker() as s:
            return {t: sorted(repr(tuple(r)) for r in s.execute(select(Base.metadata.tables[t])).all())
                    for t in names}

    def count(self, model) -> int:
        with self.maker() as s:
            return s.scalar(select(func.count()).select_from(model))

    def get(self, who, url=ROOT, **extra):
        return self.client.get(url, headers={TestIdentityProvider.header: str(self.ids[who]), **extra})

    def decide(self, who, pid: int, action="approve", digest=None, **extra):
        if digest is None:
            with self.maker() as s:
                digest = s.get(VaultNoteProposal, pid).digest
        return self.client.post(f"{ROOT}/{pid}/{action}", json={"digest": digest},
                                headers={TestIdentityProvider.header: str(self.ids[who]), **extra})


@pytest.fixture
def vlt(engine, clock, tmp_path, monkeypatch):
    if git_work_tree_of(tmp_path) is not None:                # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
        monkeypatch.setattr(FO, "git_work_tree_of", lambda _p: None)
    return Vlt(engine, clock, tmp_path)


def _front(note: str | bytes) -> dict:
    text = note.decode("utf-8") if isinstance(note, bytes) else note
    lines = text.split("\n")
    assert lines[0] == "---"
    return {k: json.loads(v) for k, v in (line.split(": ", 1) for line in lines[1:lines.index("---", 1)])}


# ---------- the exit: notes only for revisions the agent may read ----------

@pytest.mark.parametrize("who, ceiling, expected", [
    (PERSON, "confidential", APPROVED_INTERNAL),              # capped by the person's grant
    ("ma", "confidential", APPROVED_INTERNAL | {"FXD-06 1"}),
    ("ma", "internal", APPROVED_INTERNAL),                    # capped by the agent's ceiling
    ("ma", "public", {"FXD-05 1"}),
    ("viewer", "confidential", {"FXD-05 1"}),
])
def test_a_vault_holds_a_note_for_each_approved_revision_its_agent_may_read_and_no_other(vlt, who, ceiling, expected):
    aid = vlt.agent(who, ceiling)
    r = vlt.export(aid)
    assert vlt.names(r.written) == expected and not (r.removed or r.left_out or r.held or r.other_files)
    assert set(vlt.files()) == {f"{r.vault_id}/revision-{i}.md" for i in r.written}
    assert r.vault_id == f"v1.local.a{aid}.{ {'qa_auditor': 'auditor'}.get(who, who)}"
    assert vlt.names(vlt.served(aid)) == expected             # drafts, superseded and obsolete revisions are not there
    with vlt.maker() as s:                                    # the existing check agrees, revision by revision
        agent, person = s.get(AgentProfile, aid), s.get(User, vlt.ids[who])
        access = ACC.agent_access(s, agent)
        assert set(r.written) == {
            x.id for x in s.scalars(select(DocumentRevision).where(DocumentRevision.status == "approved"))
            if DOC.can_read_revision(s, person, access, s.get(Document, x.document_id), x)}


def test_an_agent_gets_nothing_of_a_revision_only_another_role_may_read(vlt):
    """MA's agent may read the confidential FXD-06; the auditor's and the viewer's agents may not."""
    ma, auditor, viewer = vlt.agent("ma"), vlt.agent(PERSON), vlt.agent("viewer")
    results = {a: vlt.export(a) for a in (ma, auditor, viewer)}
    secret = vlt.rev["FXD-06 1"]
    assert secret in vlt.served(ma) and CONFIDENTIAL in vlt.served(ma)[secret]
    for a in (auditor, viewer):
        r, notes = results[a], vlt.served(a)
        assert secret not in notes and not any(CONFIDENTIAL in t or "FXD-06" in t for t in notes.values())
        mine = {k: v for k, v in vlt.files().items() if k.startswith(r.vault_id + "/")}
        assert mine and not any(CONFIDENTIAL.encode() in v or b"FXD-06" in v for v in mine.values())
        assert f"{r.vault_id}/revision-{secret}.md" not in mine
        # neither the result nor the audit says that something was withheld
        assert secret not in [*r.written, *r.unchanged, *(i for i, _ in r.left_out)] and r.left_out == []
    for e in vlt.events():
        if e.entity_id != ma:
            assert secret not in e.detail["written"] and e.detail["left_out"] == []
    # a note of MA's vault copied by hand into the auditor's is not served to the auditor's agent
    copy = vlt.path(auditor, "FXD-06 1")
    copy.write_bytes(vlt.path(ma, "FXD-06 1").read_bytes())
    assert secret not in vlt.served(auditor)
    assert vlt.export(auditor).other_files == [f"{results[auditor].vault_id}/{copy.name}"]
    assert secret not in vlt.served(auditor)


def test_a_role_change_takes_the_past_roles_revisions_away_at_once_and_from_the_folder(vlt):
    aid = vlt.agent("ma")
    old = vlt.export(aid)
    assert vlt.rev["FXD-06 1"] in vlt.served(aid)
    vlt.set_role("ma", "VIEWER")
    assert vlt.served(aid) == {}                              # at once, before any export
    new = vlt.export(aid)
    assert new.vault_id == f"v1.local.a{aid}.viewer" != old.vault_id
    assert vlt.names(new.written) == {"FXD-05 1"} == vlt.names(vlt.served(aid))
    assert sorted(new.removed) == sorted((old.vault_id, i) for i in old.written)
    assert set(vlt.files()) == {f"{new.vault_id}/revision-{vlt.rev['FXD-05 1']}.md"}
    assert not (vlt.folder.root / old.vault_id).exists()
    assert vlt.count(VaultNote) == len(old.written) + len(new.written)   # only files go, no record (D-14)
    # a past role's superseded revision does not come along either: the new role's vault never held it
    vlt.set_role("ma", "AUDITOR")
    vlt.export(aid)
    vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", effective=date(2026, 9, 1))
    vlt.set_role("ma", "MD")
    third = vlt.export(aid)
    assert "FXD-01 B" not in vlt.names(third.written) and "FXD-01 D" in vlt.names(third.written)
    vlt.set_role("ma", "AUDITOR")                             # back: that vault held it, so it returns, marked
    back = vlt.export(aid)
    assert "FXD-06 1" not in vlt.names(back.written)
    assert _front(vlt.served(aid)[vlt.rev["FXD-01 B"]])["status"] == "superseded"


@pytest.mark.parametrize("how", ["grant", "person", "agent"])
def test_a_revoked_grant_an_inactive_person_or_a_revoked_agent_empties_the_vault(vlt, how):
    aid = vlt.agent()
    first = vlt.export(aid)

    def cut(s):
        if how == "grant":
            g = s.scalar(select(DocumentGrant).where(DocumentGrant.role == "AUDITOR"))
            g.revoked_at = datetime.fromisoformat("2026-12-01T00:00:00+00:00")
        elif how == "person":
            s.get(User, vlt.ids[PERSON]).active = False
        else:
            a = s.get(AgentProfile, aid)
            a.revoked_at, a.revoked_by_id = datetime.fromisoformat("2026-12-01T00:00:00+00:00"), vlt.ids["md"]
    vlt.change(cut)
    assert vlt.served(aid) == {}
    vlt.edit(aid, "FXD-01 B")                                 # an unread edit does not keep a note
    (edit,), r = vlt.sync(aid)
    assert (edit.outcome, edit.reason) == ("refused", "not_readable")
    assert r.written == r.unchanged == r.held == [] and len(r.removed) == len(first.written)
    assert vlt.files() == {} and vlt.count(VaultNoteProposal) == 0


def test_an_unread_edit_never_keeps_a_note_the_agent_may_no_longer_have(vlt):
    """``export`` alone, without reading back first."""
    aid = vlt.agent("ma")
    vlt.export(aid)
    vlt.edit(aid, "FXD-06 1")
    vlt.edit(aid, "FXD-05 1")
    vlt.change(lambda s: setattr(s.get(AgentProfile, aid), "max_classification", "public"))
    r = vlt.export(aid)
    assert vlt.names(r.held) == {"FXD-05 1"} and "FXD-06 1" in vlt.names(i for _, i in r.removed)
    assert set(vlt.files()) == {f"{r.vault_id}/revision-{vlt.rev['FXD-05 1']}.md"}


def test_the_existing_read_check_is_the_only_one(vlt, monkeypatch):
    aid = vlt.agent("viewer")
    vlt.export(aid)
    real, asked = DOC.can_read_revision, []

    def spy(answer):
        def check(s, user, access, doc, r):
            asked.append((user.id, access.user_id, r.id))
            return real(s, user, access, doc, r) if answer is None else answer
        return check
    monkeypatch.setattr(DOC, "can_read_revision", spy(None))
    vlt.export(aid)
    assert {i for _, _, i in asked} >= {vlt.rev[n] for n in APPROVED_INTERNAL | {"FXD-06 1"}}    # every approved one
    assert {(u, a) for u, a, _ in asked} == {(vlt.ids["viewer"], vlt.ids["viewer"])}
    monkeypatch.setattr(DOC, "can_read_revision", spy(False))
    assert vlt.served(aid) == {} and vlt.export(aid).written == [] and vlt.files() == {}
    monkeypatch.setattr(DOC, "can_read_revision", spy(True))  # nothing else in the module refuses: no second check
    assert vlt.names(vlt.export(aid).written) == APPROVED_INTERNAL | {"FXD-06 1"}
    # and the module compares no classification, grant or role itself
    tree = ast.parse((API / "qms_os" / "vault" / "service.py").read_text(encoding="utf-8"))
    attributes = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not attributes & {"decide", "LEVELS", "ceilings", "max_classification", "can_read_document", "readable"}


# ---------- the exit: what each note carries ----------

def test_each_note_carries_its_revision_id_sha256_classification_and_the_derived_label(vlt):
    aid = vlt.agent("ma")
    notes = {}
    vlt.export(aid)
    for path, data in vlt.files().items():
        front = _front(data)
        assert path.endswith(f"/revision-{front['revision_id']}.md")
        notes[front["revision_id"]] = (front, data.decode("utf-8"))
    with vlt.maker() as s:
        assert set(notes) == set(s.scalars(select(DocumentRevision.id).where(DocumentRevision.status == "approved")))
        for rid, (front, text) in notes.items():
            r = s.get(DocumentRevision, rid)
            doc = s.get(Document, r.document_id)
            body = text.split("\n---\n", 1)[1].strip("\n")
            assert front == {
                "schema": "vault-note/1", "label": "derived", "notice": N.NOTICE, "integration_mode": "test",
                "synthetic": True, "revision_id": rid, "doc_ref": doc.doc_ref, "title": doc.title,
                "revision_label": r.revision_label, "status": "approved",
                "effective_date": r.effective_date.isoformat(),
                "expiry_date": r.expiry_date.isoformat() if r.expiry_date else None,
                "superseded_by_revision_id": None, "classification": r.classification, "sha256": r.evidence_sha256,
                "text_sha256": front["text_sha256"]}
            assert front["sha256"] == L.sha256_of(vlt.store.read(r.evidence_sha256))
            assert body and (front["text_sha256"] in {L.sha256_of(body.encode()), L.sha256_of(f"{body}\n".encode())})


def test_a_title_cannot_break_out_of_the_front_matter(vlt):
    rid = vlt.revision(title='Fixture "quoted"\n---\nclassification: "public"')
    aid = vlt.agent()
    vlt.export(aid)
    front = _front(vlt.served(aid)[rid])
    assert front["classification"] == "internal" and front["title"].startswith('Fixture "quoted"\n---')


# ---------- the exit: identical bytes ----------

def test_rebuilding_gives_identical_bytes(vlt, clock):
    aid = vlt.agent("ma")
    vlt.export(aid)
    vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", effective=date(2026, 9, 1))
    vlt.edit(aid, "FXD-05 1")
    vlt.sync(aid)
    assert vlt.decide("qa_head", 1).status_code == 200        # a reviewed note is rebuilt too
    vlt.export(aid)
    before = vlt.files()
    assert b"SUPERSEDED" in before[f"v1.local.a{aid}.ma/revision-{vlt.rev['FXD-01 B']}.md"]
    assert b"Reviewed working notes" in before[f"v1.local.a{aid}.ma/revision-{vlt.rev['FXD-05 1']}.md"]
    again = vlt.export(aid)
    assert again.written == [] and len(again.unchanged) == len(before) and vlt.files() == before
    clock.d += timedelta(days=400)                            # no date of export anywhere in a note
    for path in list(vlt.folder.root.rglob("revision-*.md")):
        path.unlink()
    assert len(vlt.export(aid).written) == len(before) and vlt.files() == before
    other = vlt.new_folder("rebuilt-elsewhere")
    vlt.export(aid, other)
    assert vlt.files(other) == before


# ---------- the exit: superseded revisions ----------

def test_a_superseded_revisions_note_is_marked_superseded_on_the_next_export(vlt):
    aid = vlt.agent()
    first = vlt.export(aid)
    assert "FXD-01 A" not in vlt.names(first.written)         # superseded before this vault existed: never exported
    old = vlt.rev["FXD-01 B"]
    before = vlt.served(aid)[old]
    new = vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", effective=date(2026, 9, 1))
    r = vlt.export(aid)
    assert r.written == [old, new] and r.removed == []
    front, text = _front(vlt.served(aid)[old]), vlt.served(aid)[old]
    assert (front["status"], front["superseded_by_revision_id"]) == ("superseded", new)
    assert f"> **SUPERSEDED**: this revision is superseded by revision id {new}, effective 2026-09-01." in text
    assert _front(before)["status"] == "approved" and "SUPERSEDED" not in before
    assert _front(vlt.served(aid)[new])["status"] == "approved"
    fresh = vlt.agent("md")                                   # a vault made after the change holds the new one only
    assert old not in vlt.export(fresh).written and new in vlt.served(fresh)


def test_a_successor_the_agent_may_not_read_is_not_named(vlt):
    aid = vlt.agent()
    vlt.export(aid)
    new = vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", classification="confidential",
                       effective=date(2026, 9, 1))
    vlt.export(aid)
    text = vlt.served(aid)[vlt.rev["FXD-01 B"]]
    assert _front(text)["status"] == "superseded" and _front(text)["superseded_by_revision_id"] is None
    assert "> **SUPERSEDED**: this revision is superseded." in text and "2026-09-01" not in text
    assert new not in vlt.served(aid)


def test_an_obsolete_documents_note_is_marked_obsolete(vlt):
    aid = vlt.agent()
    vlt.export(aid)

    def obsolete(s):
        r = s.get(DocumentRevision, vlt.rev["FXD-03 1"])
        doc = s.get(Document, r.document_id)
        r.status, doc.status = "obsolete", "obsolete"
        doc.obsoleted_at = datetime.fromisoformat("2026-12-01T00:00:00+00:00")
    vlt.change(obsolete)
    vlt.export(aid)
    text = vlt.served(aid)[vlt.rev["FXD-03 1"]]
    assert _front(text)["status"] == "obsolete" and "> **OBSOLETE**: this revision is obsolete." in text


# ---------- the Admin's task: excluded content ----------

EXCLUDED = [  # credential-shaped strings are built here, so that no key-shaped literal is committed
    ("raw_mail", "From: someone@fixture-org.example\nSubject: Delivery\n\nText of a message."),
    ("raw_mail", "The customer wrote:\n\n> please send the parts"),
    ("credential", "The gauge server pass" + "word: " + "fixture-only"),
    ("credential", "Key " + "a1b2" * 10),
    ("privileged_legal", "This advice is legally privileged."),
    ("candidate_cv", "Attached is the curriculum vitae of a job applicant."),
]


@pytest.mark.parametrize("reason, text", EXCLUDED)
def test_excluded_content_is_left_out_of_the_export(vlt, reason, text):
    marker = "Fixture sentence beside the excluded text."
    rid = vlt.revision(data=f"{marker}\n\n{text}\n".encode(), mime="text/markdown")
    aid = vlt.agent("ma")
    with vlt.maker() as s:                                    # the agent may read it: only the rule keeps it out
        r = s.get(DocumentRevision, rid)
        assert DOC.can_read_revision(s, s.get(User, vlt.ids["ma"]), ACC.agent_access(s, s.get(AgentProfile, aid)),
                                     s.get(Document, r.document_id), r)
    res = vlt.export(aid)
    assert res.left_out == [(rid, reason)] and rid not in res.written
    assert vlt.names(res.written) == APPROVED_INTERNAL | {"FXD-06 1"}                        # the rest is exported
    assert rid not in vlt.served(aid)
    assert not any(marker.encode() in v for v in vlt.files().values())                       # the whole note, no part
    assert vlt.count(VaultNote) == len(res.written)
    (e,) = vlt.events("vault.exported")
    assert e.detail["left_out"] == [[rid, reason]] and marker not in json.dumps(e.detail)


def test_an_excluded_title_is_left_out_and_a_note_that_becomes_excluded_is_removed(vlt, monkeypatch):
    rid = vlt.revision(title="Litigation hold instruction")
    aid = vlt.agent()
    assert vlt.export(aid).left_out == [(rid, "privileged_legal")]
    phrases = {**RL._PHRASES, "candidate_cv": (*RL._PHRASES["candidate_cv"], "quality policy")}
    monkeypatch.setattr(RL, "_PHRASES", phrases)              # a stricter rule later
    r = vlt.export(aid)
    assert r.removed == [(r.vault_id, vlt.rev["FXD-05 1"])] and vlt.rev["FXD-05 1"] not in vlt.served(aid)


def test_an_original_that_cannot_be_shown_whole_is_left_out(vlt):
    pdf = vlt.revision(doc_ref="FXD-91", data=b"%PDF-1.4 fixture", mime="application/pdf")
    mail = vlt.revision(doc_ref="FXD-92", data=MF.message("injection"), mime="message/rfc822")
    gone = vlt.revision(doc_ref="FXD-93", data=b"Never stored (fixture).\n", stored=False)
    bad = vlt.revision(doc_ref="FXD-94", data=b"Stored, then damaged (fixture).\n")
    with vlt.maker() as s:
        p = vlt.store.path_of(s.get(DocumentRevision, bad).evidence_sha256)
    p.chmod(0o600)
    p.write_bytes(b"Something else.\n")
    r = vlt.export(vlt.agent())
    assert r.left_out == [(pdf, "unsupported_type"), (mail, "raw_mail"), (gone, "original_missing"),
                          (bad, "integrity_failed")]
    assert not any(b"Something else" in v for v in vlt.files().values())


# ---------- the exit: a hand edit comes back as a proposal only ----------

def test_a_hand_edited_note_comes_back_as_a_proposal_only(vlt):
    aid = vlt.agent()
    vlt.export(aid)
    original, untouched = vlt.files(), vlt.tables()
    path = vlt.path(aid, "FXD-01 B")
    edited = original[f"{path.parent.name}/{path.name}"].replace(b"24 months", b"6 months") + b"My fixture remark.\n"
    path.write_bytes(edited)
    assert vlt.rev["FXD-01 B"] not in vlt.served(aid)         # an edited note is not served
    held = vlt.export(aid)                                    # and an export alone does not lose the edit
    assert held.held == [vlt.rev["FXD-01 B"]] and path.read_bytes() == edited
    (e,) = vlt.read_back(aid)
    assert (e.outcome, e.revision_id, e.proposal_id) == ("proposed", vlt.rev["FXD-01 B"], 1)
    assert vlt.read_back(aid) == []                           # once
    with vlt.maker() as s:
        p = s.get(VaultNoteProposal, 1)
        assert (p.status, p.person_id, p.agent_id, p.classification) == ("proposed", vlt.ids[PERSON], aid, "internal")
        assert [line for line in p.delta.split("\n") if line[0] in "+-"] == [
            "-Controlled documents are reviewed at least every 24 months by their owner.",
            "+Controlled documents are reviewed at least every 6 months by their owner.", "+My fixture remark."]
        assert (p.base_sha256, p.edited_sha256) == (L.sha256_of(original[f"{path.parent.name}/{path.name}"]),
                                                    L.sha256_of(edited))
    r = vlt.export(aid)                                       # the note is the derived one again
    assert r.written == [vlt.rev["FXD-01 B"]] and vlt.files() == original
    assert vlt.tables() == untouched                          # no document, revision, grant, chunk or memory changed
    path.write_bytes(edited)                                  # the same edit made again while the first one waits
    (e,), _ = vlt.sync(aid)
    assert e.proposal_id == 1 and vlt.count(VaultNoteProposal) == 1 and vlt.files() == original
    proposed = vlt.events("vault_note.proposed")
    assert len(proposed) == 1 and "remark" not in json.dumps(proposed[0].detail)


def test_line_endings_a_deleted_note_and_a_lost_export_are_not_edits(vlt):
    aid = vlt.agent()
    vlt.export(aid)
    original = vlt.files()
    path = vlt.path(aid, "FXD-01 B")
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
    vlt.path(aid, "FXD-05 1").unlink()
    (e,), _ = vlt.sync(aid)
    assert e.outcome == "unchanged" and vlt.files() == original and vlt.count(VaultNoteProposal) == 0
    vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", effective=date(2026, 9, 1))
    with vlt.maker() as s:                                    # the files are written, the transaction is lost
        V.export(s, vlt.store, vlt.folder, aid)
        s.rollback()
    assert vlt.read_back(aid) == []
    r = vlt.export(aid)
    assert r.held == [] and len(r.unchanged) == len(original) + 1


REFUSED_EDITS = [
    ("raw_mail", b"> quoted from a message\n"), ("credential", ("api_" + "key = fixture\n").encode()),
    ("candidate_cv", b"See the candidate CV.\n"), ("too_large", b"x y\n" * 6000), ("not_text", b"\xff\xfe\x00\n"),
    ("unsafe_text", "reads ‮right to left\n".encode()), ("unsafe_text", b"bell \x07\n"),
]


@pytest.mark.parametrize("reason, text", REFUSED_EDITS)
def test_an_edit_that_may_not_come_back_is_refused_and_its_text_kept_nowhere(vlt, reason, text):
    aid = vlt.agent()
    vlt.export(aid)
    original = vlt.files()
    path = vlt.path(aid, "FXD-01 B")
    path.write_bytes(path.read_bytes() + b"Remark beside it (fixture).\n" + text)
    (e,), r = vlt.sync(aid)
    assert (e.outcome, e.reason, e.proposal_id) == ("refused", reason, None)
    assert r.held == [] and vlt.files() == original
    (ev,) = vlt.events("vault_note.")
    assert ev.action == "vault_note.edit_refused" and ev.detail["reason"] == reason
    assert "Remark beside it" not in json.dumps([x.detail for x in vlt.events()])
    assert vlt.count(VaultNoteProposal) == 0
    assert "Remark beside it" not in json.dumps(vlt.tables(("vault_notes",)))


def test_an_edit_larger_than_the_file_limit_is_refused_before_it_is_compared():
    with pytest.raises(N.EditRefused, match="too_large"):
        N.delta(b"a\n", b"a" * (N.EDIT_MAX_BYTES + 1))


def test_an_edit_in_a_past_roles_vault_never_comes_back(vlt):
    aid = vlt.agent("ma")
    vlt.export(aid)
    vlt.edit(aid, "FXD-05 1")                                 # public: the new role may read the revision too
    vlt.set_role("ma", "VIEWER")
    (e,), r = vlt.sync(aid)
    assert (e.vault_id, e.outcome, e.reason) == (f"v1.local.a{aid}.ma", "refused", "not_readable")
    assert vlt.count(VaultNoteProposal) == 0 and set(vlt.files()) == {
        f"{r.vault_id}/revision-{vlt.rev['FXD-05 1']}.md"}


# ---------- the review ----------

def _proposal(vlt, who=PERSON, name="FXD-01 B") -> tuple[int, int]:
    aid = vlt.agent(who)
    vlt.export(aid)
    vlt.edit(aid, name)
    (e,), _ = vlt.sync(aid)
    assert e.outcome == "proposed"
    return aid, e.proposal_id


def _refused(r, status: int, reason: str):
    assert r.status_code == status, r.text
    assert r.json()["reason"] == reason, r.text


def test_a_proposal_is_read_by_the_vaults_person_and_the_documents_approvers_only(vlt):
    _, pid = _proposal(vlt)
    for who in (PERSON, "ma", "qa_head"):
        assert [p["id"] for p in vlt.get(who).json()] == [pid]
        row = vlt.get(who, f"{ROOT}/{pid}").json()
        assert row["status"] == "proposed" and "yearly review" in row["delta"] and row["integration_mode"] == "test"
    missing = vlt.get("ma", f"{ROOT}/9999")
    assert missing.status_code == 404
    for who in ("eng_head", "eng_pm", "md", "viewer"):        # may read the document (but the viewer), not the edit
        assert vlt.get(who).json() == []
        for r in (vlt.get(who, f"{ROOT}/{pid}"), vlt.decide(who, pid)):
            assert r.status_code == 404 and r.json() == missing.json()
    vlt.change(lambda s: [setattr(g, "max_classification", "public") for g in s.scalars(
        select(DocumentGrant).where(DocumentGrant.role == "MA"))])
    assert vlt.get("ma").json() == [] and vlt.decide("ma", pid).status_code == 404         # the grant still governs


def test_a_proposal_is_decided_once_by_a_qualified_person_who_is_not_the_vaults_person(vlt):
    aid, pid = _proposal(vlt, "ma")
    before = vlt.tables(("vault_note_proposals",))
    _refused(vlt.decide("ma", pid), 403, "self")              # MA is a qualified approver, but it is MA's vault
    _refused(vlt.decide("ma", pid, "reject"), 403, "self")
    _refused(vlt.decide("qa_head", pid, digest="0" * 64), 409, "digest_mismatch")
    assert vlt.decide("qa_head", pid, **{"X-Test-Step-Up": "stale"}).status_code == 401
    for kind in ("agent", "telegram"):
        extra = {"X-Test-Principal-Kind": kind}
        assert vlt.decide("qa_head", pid, **extra).status_code == 403
        assert vlt.get("qa_head", **extra).status_code == 403
    assert vlt.tables(("vault_note_proposals",)) == before
    ok = vlt.decide("qa_head", pid)
    assert ok.status_code == 200 and (ok.json()["status"], ok.json()["decided_by_id"]) == ("approved",
                                                                                           vlt.ids["qa_head"])
    for action in ("approve", "reject"):
        _refused(vlt.decide("qa_head", pid, action), 409, "wrong_state")
    assert [(e.action, e.detail.get("reason"), e.detail.get("attempted")) for e in vlt.events("vault_note.")] == [
        ("vault_note.proposed", None, None), ("vault_note.refused", "self", "approved"),
        ("vault_note.refused", "self", "rejected"), ("vault_note.refused", "digest_mismatch", "approved"),
        ("vault_note.approved", None, None), ("vault_note.refused", "wrong_state", "approved"),
        ("vault_note.refused", "wrong_state", "rejected")]
    with vlt.maker() as s, pytest.raises(Forbidden):          # the service itself needs a human session
        V.approve(s, s.get(User, vlt.ids["qa_head"]), pid, digest="0" * 64)


def test_a_delegation_a_tampered_proposal_or_a_revision_no_longer_approved_stops_the_approval(vlt):
    _, pid = _proposal(vlt)
    vlt.change(lambda s: s.add(Delegation(from_user_id=vlt.ids["qa_head"], to_user_id=vlt.ids["eng_pm"],
                                          starts_at=datetime(2026, 1, 1, tzinfo=UTC),
                                          ends_at=datetime(2026, 12, 31, tzinfo=UTC))))
    _refused(vlt.decide("qa_head", pid), 403, "delegation")
    with vlt.maker() as s:
        text = s.get(VaultNoteProposal, pid).delta
    vlt.change(lambda s: setattr(s.get(VaultNoteProposal, pid), "delta", text + " changed"))
    _refused(vlt.decide("ma", pid), 409, "digest_mismatch")
    vlt.change(lambda s: setattr(s.get(VaultNoteProposal, pid), "delta", text))
    vlt.revision(doc_ref="FXD-01", label="D", data=b"Later fixture revision.\n", effective=date(2026, 9, 1))
    _refused(vlt.decide("ma", pid), 409, "source_not_approved")
    assert vlt.decide("ma", pid, "reject").json()["status"] == "rejected"


def test_an_approved_edit_is_shown_labelled_in_that_vault_only_and_changes_no_document(vlt):
    aid, pid = _proposal(vlt)
    other = vlt.agent("md")
    vlt.export(other)
    untouched, files = vlt.tables(), vlt.files()
    r = vlt.decide("ma", pid)
    assert r.status_code == 200 and vlt.tables() == untouched and vlt.files() == files    # nothing until an export
    vlt.export(aid)
    vlt.export(other)
    rid = vlt.rev["FXD-01 B"]
    text = vlt.served(aid)[rid]
    before = files[f"v1.local.a{aid}.auditor/revision-{rid}.md"].decode("utf-8")
    assert text.startswith(before)                            # the revision text is untouched; the edit follows it
    tail = text[len(before):]
    assert "## Reviewed working notes (not part of the revision)" in tail
    assert f"Proposal {pid}, approved by person {vlt.ids['ma']} on " in tail and r.json()["digest"] in tail
    assert "    +Ask the owner before the yearly review (fixture note)." in tail
    assert "yearly review" not in vlt.served(other)[rid]
    assert vlt.tables() == untouched
    third, second = _proposal(vlt, "qa_head", "FXD-02 2")     # a rejected edit is shown nowhere
    assert vlt.decide("ma", second, "reject").status_code == 200
    for a in (aid, other, third):
        vlt.export(a)
    assert vlt.rev["FXD-02 2"] in vlt.served(third)
    assert not any(f"Proposal {second}".encode() in v for v in vlt.files().values())


# ---------- R-149: the folder, the command, the modules, the routes, the database ----------

def test_an_edited_note_is_never_served_and_other_files_are_left_alone(vlt):
    aid = vlt.agent()
    r = vlt.export(aid)
    vault = vlt.folder.root / r.vault_id
    (vault / "my notes.md").write_text("A person's own file (fixture).", encoding="utf-8")
    (vault / "revision-999999.md").write_text("Planted (fixture).", encoding="utf-8")
    vlt.edit(aid, "FXD-05 1")
    assert vlt.names(vlt.served(aid)) == APPROVED_INTERNAL - {"FXD-05 1"}
    edits, res = vlt.sync(aid)
    assert len(edits) == 1 and res.other_files == [f"{r.vault_id}/my notes.md", f"{r.vault_id}/revision-999999.md"]
    assert (vault / "my notes.md").read_text(encoding="utf-8") == "A person's own file (fixture)."
    # a file already standing where a first note would go is not overwritten, read back or served
    fresh = vlt.agent("md")
    p = vlt.path(fresh, "FXD-05 1")
    p.parent.mkdir()
    p.write_text("Here before the export (fixture).", encoding="utf-8")
    edits, res = vlt.sync(fresh)
    assert edits == [] and vlt.names(res.held) == {"FXD-05 1"} and vlt.rev["FXD-05 1"] not in vlt.served(fresh)


def test_the_vaults_folder_refuses_operational_mode_git_work_trees_relative_paths_and_links(vlt, tmp_path,
                                                                                            monkeypatch):
    root = vlt.folder.root
    assert vlt.folder.integration_mode == "test"
    for path, mode in ((root, "operational"), ("vaults", "test"), (tmp_path / "none", "test"), (tmp_path, "test")):
        with pytest.raises(FO.VaultRefused):
            FO.VaultFolder(path, qms_mode=mode)
    for path, mode in ((tmp_path / "op", "operational"), ("rel", "test")):
        with pytest.raises(FO.VaultRefused):
            FO.init_vaults(path, mode)
    with pytest.raises(FileExistsError):
        FO.init_vaults(root, "test")
    for bad in ("..", "v1.local.a1.ma/..", "v1.local.a0.ma", "V1.LOCAL.A1.MA", "b1.local.p1.ma", ""):
        with pytest.raises(FO.VaultRefused):
            vlt.folder.path_of(bad, 1)
    monkeypatch.setattr(FO, "git_work_tree_of", lambda _p: tmp_path)
    for call in (lambda: FO.VaultFolder(root, qms_mode="test"), lambda: FO.init_vaults(tmp_path / "in-git", "test")):
        with pytest.raises(FO.VaultRefused, match="Git work tree"):
            call()
    assert not (tmp_path / "in-git").exists()


def test_a_linked_vault_or_note_is_not_followed(vlt, tmp_path):
    aid = vlt.agent()
    r = vlt.export(aid)
    outside = tmp_path / "outside.md"
    outside.write_text("Outside the vault (fixture).", encoding="utf-8")
    p = vlt.path(aid, "FXD-05 1")
    p.unlink()
    try:
        p.symlink_to(outside)
    except OSError:
        pytest.skip("this account may not create symbolic links (Windows without developer mode)")
    edits, res = vlt.sync(aid)
    assert edits == [] and res.written == [vlt.rev["FXD-05 1"]] and not p.is_symlink()
    assert outside.read_text(encoding="utf-8") == "Outside the vault (fixture)."
    vault = vlt.folder.root / r.vault_id
    vault.rename(tmp_path / "moved")
    vault.symlink_to(tmp_path / "moved", target_is_directory=True)
    with pytest.raises(FO.VaultRefused, match="link"):
        vlt.export(aid)


def test_cli_initialises_and_syncs_in_test_mode_only(tmp_path, monkeypatch, capsys):
    if git_work_tree_of(tmp_path) is not None:
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
        monkeypatch.setattr(FO, "git_work_tree_of", lambda _p: None)
    url = f"sqlite:///{(tmp_path / 'cli.db').as_posix()}"
    eng = make_engine(url)
    create_all(eng)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    with make_sessionmaker(eng)() as s:
        load(s)
        load_documents(s, store)
        person = s.scalar(select(User).where(User.role == "VIEWER"))
        a = AgentProfile(label="Fixture agent", person_id=person.id, max_classification="public",
                         enrolled_by_id=person.id)
        s.add(a)
        s.commit()
        aid = a.id
    env = {"QMS_MODE": "test", "QMS_DATABASE_URL": url, L.EVIDENCE_ENV: str(tmp_path / "store"),
           FO.VAULT_ENV: str(tmp_path / "vaults")}
    assert vault_cli(["init-vaults", str(tmp_path / "vaults")], env | {"QMS_MODE": "operational"}) == 2
    assert vault_cli(["init-vaults", str(tmp_path / "vaults")], env) == 0
    for name in (FO.VAULT_ENV, L.EVIDENCE_ENV, "QMS_DATABASE_URL"):
        assert vault_cli(["sync", "--all"], {k: v for k, v in env.items() if k != name}) == 2
    assert vault_cli(["sync", "--all"], env | {"QMS_MODE": "operational"}) == 2
    assert vault_cli(["sync", "--agent", "9999"], env) == 2
    capsys.readouterr()
    assert vault_cli(["sync", "--agent", str(aid)], env) == 0
    assert f"agent {aid}: 1 written" in capsys.readouterr().out
    (note,) = (tmp_path / "vaults").rglob("revision-*.md")
    note.write_bytes(note.read_bytes() + b"A fixture remark.\n")
    assert vault_cli(["sync", "--all"], env) == 0
    assert "proposed as proposal 1" in capsys.readouterr().out
    with make_sessionmaker(eng)() as s:
        assert s.get(VaultNoteProposal, 1).status == "proposed"
        assert {(e.actor_id, e.actor_kind, e.channel) for e in s.scalars(select(AuditEvent).where(
            AuditEvent.action.like("vault%")))} == {(None, "operator", "cli")}
    eng.dispose()


def test_nothing_reads_a_vault_but_its_own_routes():
    users = []
    for path in (API / "qms_os").rglob("*.py"):
        rel = path.relative_to(API / "qms_os")
        if rel.parts[0] == "vault":
            continue
        package = ".".join(path.relative_to(API).with_suffix("").parts)
        if any(n == "qms_os.vault" or n.startswith("qms_os.vault.") for n in _imports(path, package)):
            users.append(rel.as_posix())
    assert users == ["api/vault_routes.py"]
    pkg = API / "qms_os" / "vault"
    assert {n for n in _imports(pkg / "notes.py", "qms_os.vault.notes") if n.startswith("qms_os")} == set()


def test_the_vault_routes_are_the_planned_set():
    from qms_os.api import deps
    routes = [r for r in _routes() if "/vault" in r.path]
    assert sorted((sorted(r.methods)[0], r.path, [d.call.__name__ for d in r.dependant.dependencies if d.call in (
        deps.current_user, deps.step_up_user)]) for r in routes) == [
        ("GET", ROOT, ["current_user"]), ("GET", ROOT + "/{proposal_id}", ["current_user"]),
        ("POST", ROOT + "/{proposal_id}/approve", ["step_up_user"]),
        ("POST", ROOT + "/{proposal_id}/reject", ["step_up_user"])]


def test_the_database_keeps_one_note_per_revision_and_the_checks_of_a_proposal(vlt):
    aid, pid = _proposal(vlt)
    with vlt.maker() as s:
        n = s.scalar(select(VaultNote))
        twin = VaultNote(vault_id=n.vault_id, agent_id=aid, revision_id=n.revision_id, note_sha256="a" * 64,
                         content="x", exported_at=n.exported_at)
        s.add(twin)
        with pytest.raises(IntegrityError):
            s.flush()
    now = datetime.fromisoformat("2026-12-01T00:00:00+00:00")
    for bad in ({"status": "applied"}, {"classification": "secret"}, {"digest": "short"}, {"status": "approved"},
                {"status": "approved", "decided_by_id": vlt.ids[PERSON], "decided_at": now},
                {"decided_by_id": vlt.ids["ma"], "decided_at": now}):
        with vlt.maker() as s:
            p = s.get(VaultNoteProposal, pid)
            for k, v in bad.items():
                setattr(p, k, v)
            with pytest.raises(IntegrityError):
                s.flush()


def test_an_unknown_agent_is_not_found_and_the_fixture_stays_synthetic(vlt):
    with pytest.raises(NotFound):
        vlt.export(9999)
    with vlt.maker() as s:
        assert all(s.scalars(select(EvidenceObject.synthetic)))
