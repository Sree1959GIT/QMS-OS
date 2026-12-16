"""Vault export (MVP-4 slice 9; ADR 0011 (h); R-133 A, R-149). Mode ``test``; synthetic fixtures only. A vault is a
derived copy for one agent, never QMS authority: no answer, retrieval, channel, memory or approval reads one.

**Whose vault.** A vault id is derived here from the agent and its person's current QMS role (``vault_id_of``): a role
change gives another, empty vault, and the next export removes the notes of the old one.

**What it holds** (``export``). A note for every approved revision the agent may read, and for a superseded or obsolete
one only if this vault already held its note, now marked. **Whether the agent may read a revision is decided by the
existing check alone**: ``documents.service.can_read_revision`` on ``services.access.agent_access`` (R-93, R-48); this
module adds no rule of its own. A revision it may not read gives no note, count or reason, and a successor it may not
read is not named. A readable revision is left out, with its reason, when its text falls in an excluded class
(``memory-rules/1``, R-148), or its original is not a parsable text, is missing or fails its SHA-256.

**Reading back** (``read_back``). A note whose bytes are not those exported was edited by hand. It becomes a
``VaultNoteProposal`` holding only what changed, or is refused (no longer readable, an excluded class, too large, not
plain text), audited without the text; it changes no document, revision, grant or memory. ``export`` never overwrites
an edit that has not been read back, except to remove a note the agent may no longer have.

**Review** (``approve``, ``reject``). A signed-in person with a fresh step-up (the route) who is a qualified approver
of the document (R-56), not the vault's person (``self``) and without a delegation confirms the exact digest. An
approved delta is shown, labelled, below the revision text in that one vault from its next export.

**The agent's reads** (``read_notes``, service only, no agent route): each note is checked again at the time of
reading, so a role change, a revoked grant or a revoked agent counts at once, before any export.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..documents import service as DOC
from ..evidence.contract import MAIL, EvidenceStore, IntegrityFailure, ObjectMissing
from ..memory.rules import excluded_class
from ..models import AgentProfile, Document, DocumentRevision, User, VaultNote, VaultNoteProposal
from ..retrieval.ingest import revision_text
from ..retrieval.parsers import ParseRefused
from ..services import access as ACC
from ..services.common import AuditedRefusal, Forbidden, NotFound, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps
from . import notes as N
from .folder import VaultFolder

DELTA_SCHEMA = "vault-note-delta/1"
ENTITY = "vault_note"
PROPOSED, APPROVED, REJECTED = "proposed", "approved", "rejected"
ONCE_APPROVED = ("approved", "superseded", "obsolete")
NOT_FOUND = "vault note proposal not found"


@dataclass
class ExportResult:
    agent_id: int
    vault_id: str
    written: list[int] = field(default_factory=list)               # revision ids
    unchanged: list[int] = field(default_factory=list)
    removed: list[tuple[str, int]] = field(default_factory=list)   # (vault id, revision id)
    left_out: list[tuple[int, str]] = field(default_factory=list)  # (readable revision id, reason)
    held: list[int] = field(default_factory=list)                  # edited since the export and not read back
    other_files: list[str] = field(default_factory=list)           # not ours: never read, served or touched


@dataclass(frozen=True)
class EditResult:
    vault_id: str
    revision_id: int
    outcome: str                                                   # proposed | unchanged | refused
    reason: str | None = None
    proposal_id: int | None = None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def vault_id_of(agent: AgentProfile, person: User) -> str:
    return f"v1.local.a{agent.id}.{str(person.role).lower()}"


# ---------- what the agent may have ----------

class _Reader:
    """The existing read check, asked for one agent: its person's grants, capped at its ceiling, nothing once the
    agent is revoked or the person inactive."""

    def __init__(self, s: Session, agent: AgentProfile):
        person = s.get(User, agent.person_id)
        assert person is not None
        self.s, self.person, self.access = s, person, ACC.agent_access(s, agent)
        self.vault_id = vault_id_of(agent, person)

    def document_of(self, r: DocumentRevision | None) -> Document | None:
        """The revision's document if the agent may read the revision, else None."""
        doc = self.s.get(Document, r.document_id) if r is not None else None
        if r is None or doc is None or not DOC.can_read_revision(self.s, self.person, self.access, doc, r):
            return None
        return doc


def _rows(s: Session, agent_id: int) -> list[VaultNote]:
    return list(s.scalars(select(VaultNote).where(VaultNote.agent_id == agent_id)
                          .order_by(VaultNote.vault_id, VaultNote.revision_id)))


def _text(s: Session, store: EvidenceStore, doc: Document, r: DocumentRevision) -> tuple[str | None, str]:
    """(revision text, "") or (None, why the note is left out)."""
    if r.mime_type == MAIL:
        return None, "raw_mail"
    try:
        text = revision_text(s, store, r.id)                       # checks the original's SHA-256 (R-53)
    except ParseRefused:
        return None, "unsupported_type"
    except ObjectMissing:
        return None, "original_missing"
    except IntegrityFailure:
        return None, "integrity_failed"
    reason = excluded_class("\n".join((doc.title, doc.doc_ref, r.revision_label, text)))
    return (None, reason) if reason is not None else (text, "")


def _deltas(s: Session, vault_id: str, revision_id: int) -> tuple[N.Delta, ...]:
    rows = s.scalars(select(VaultNoteProposal).where(
        VaultNoteProposal.vault_id == vault_id, VaultNoteProposal.revision_id == revision_id,
        VaultNoteProposal.status == APPROVED).order_by(VaultNoteProposal.id))
    return tuple(N.Delta(p.id, p.decided_by_id, p.decided_at.date(), p.digest, p.delta) for p in rows
                 if p.decided_by_id is not None and p.decided_at is not None)


def _build(s: Session, store: EvidenceStore, reader: _Reader,
           rows: list[VaultNote]) -> tuple[dict[int, bytes], list[tuple[int, str]]]:
    """The notes the agent's vault must hold now (revision id -> bytes), and the readable revisions left out."""
    held_before = {n.revision_id for n in rows if n.vault_id == reader.vault_id}
    out: dict[int, bytes] = {}
    left_out: list[tuple[int, str]] = []
    for r in s.scalars(select(DocumentRevision).where(DocumentRevision.status.in_(ONCE_APPROVED))
                       .order_by(DocumentRevision.id)):
        if r.status != "approved" and r.id not in held_before:
            continue
        doc = reader.document_of(r)
        if doc is None:
            continue
        text, reason = _text(s, store, doc, r)
        if text is None:
            left_out.append((r.id, reason))
            continue
        nxt = s.get(DocumentRevision, r.superseded_by_revision_id) if r.superseded_by_revision_id else None
        out[r.id] = N.render(N.Note(
            revision_id=r.id, doc_ref=doc.doc_ref, title=doc.title, revision_label=r.revision_label, status=r.status,
            effective_date=r.effective_date, expiry_date=r.expiry_date,
            classification=ACC.document_resource(doc, r).classification, sha256=r.evidence_sha256,
            text_sha256=_sha(text.encode("utf-8")), text=text,
            successor=(nxt.id, nxt.effective_date) if nxt is not None and reader.document_of(nxt) is not None else None,
            deltas=_deltas(s, reader.vault_id, r.id)))
    return out, left_out


def _locked(s: Session, agent_id: int) -> AgentProfile:
    agent = s.get(AgentProfile, agent_id, with_for_update=True, populate_existing=True)
    if agent is None:
        raise NotFound("agent not found")
    return agent


def _is_edit(row: VaultNote, data: bytes, current: bytes | None) -> bool:
    """Not what was exported, nor an edit already dealt with, nor what an export now writes (files written by an
    export whose transaction was lost)."""
    return _sha(data) not in (row.note_sha256, row.handled_sha256) and data != current


# ---------- export ----------

def export(s: Session, store: EvidenceStore, folder: VaultFolder, agent_id: int) -> ExportResult:
    """Bring the agent's vault folder to exactly the notes it may have now."""
    agent = _locked(s, agent_id)
    reader = _Reader(s, agent)
    rows = _rows(s, agent.id)
    built, left_out = _build(s, store, reader, rows)
    res = ExportResult(agent.id, reader.vault_id, left_out=left_out)
    for row in rows:                                               # first what must go, in this and every old vault
        if row.vault_id == reader.vault_id and row.revision_id in built:
            continue
        if folder.remove(row.vault_id, row.revision_id):
            res.removed.append((row.vault_id, row.revision_id))
    known = {n.revision_id: n for n in rows if n.vault_id == reader.vault_id}
    for rid, data in built.items():
        old, there = known.get(rid), folder.read(reader.vault_id, rid)
        if there is not None and there != data and (old is None or _is_edit(old, there, data)):
            res.held.append(rid)
            continue
        if there != data:
            folder.write(reader.vault_id, rid, data)
        (res.unchanged if there == data else res.written).append(rid)
        row = old or VaultNote(vault_id=reader.vault_id, agent_id=agent.id, revision_id=rid)
        row.note_sha256, row.content, row.handled_sha256 = _sha(data), data.decode("utf-8"), None
        row.exported_at = utcnow()
        s.add(row)
    ours = {folder.name_of(rid) for rid in built}
    for vid in folder.vaults_of(agent.id):
        if vid != reader.vault_id:
            folder.drop_if_empty(vid)
        res.other_files += [f"{vid}/{name}" for name in folder.names(vid)
                            if vid != reader.vault_id or name not in ours]
    s.flush()
    log(s, None, "vault.exported", "agent", agent.id, vault_id=res.vault_id, written=res.written,
        unchanged=res.unchanged, removed=res.removed, left_out=res.left_out, held=res.held,
        other_files=len(res.other_files))
    return res


# ---------- reading hand edits back ----------

def read_back(s: Session, store: EvidenceStore, folder: VaultFolder, agent_id: int) -> list[EditResult]:
    """Turn every hand-edited note of the agent into a proposal, or refuse it. Writes no file."""
    agent = _locked(s, agent_id)
    reader = _Reader(s, agent)
    rows = _rows(s, agent.id)
    built, _ = _build(s, store, reader, rows)
    out = []
    for row in rows:
        data = folder.read(row.vault_id, row.revision_id)
        own = row.vault_id == reader.vault_id
        if data is None or not _is_edit(row, data, built.get(row.revision_id) if own else None):
            continue
        out.append(_one_edit(s, agent, reader, row, data, own))
        row.handled_sha256 = _sha(data)
    s.flush()
    return out


def _one_edit(s: Session, agent: AgentProfile, reader: _Reader, row: VaultNote, data: bytes, own: bool) -> EditResult:
    r = s.get(DocumentRevision, row.revision_id)
    doc = reader.document_of(r) if own else None
    try:
        if r is None or doc is None:
            raise N.EditRefused("not_readable")
        delta = N.delta(row.content.encode("utf-8"), data)
        if not delta:
            return EditResult(row.vault_id, row.revision_id, "unchanged")
        reason = excluded_class(N.added(delta))
        if reason is not None:
            raise N.EditRefused(reason)
    except N.EditRefused as e:
        log(s, None, "vault_note.edit_refused", ENTITY, None, agent_id=agent.id, vault_id=row.vault_id,
            revision_id=row.revision_id, edited_sha256=_sha(data), reason=e.reason)
        return EditResult(row.vault_id, row.revision_id, "refused", e.reason)
    p = VaultNoteProposal(vault_id=row.vault_id, agent_id=agent.id, person_id=agent.person_id, revision_id=r.id,
                          base_sha256=row.note_sha256, edited_sha256=_sha(data), delta=delta,
                          classification=ACC.document_resource(doc, r).classification, status=PROPOSED)
    p.digest = proposal_digest(p)
    same = s.scalar(select(VaultNoteProposal).where(VaultNoteProposal.digest == p.digest,
                                                    VaultNoteProposal.status == PROPOSED))
    if same is not None:                                           # the same edit made again while it waits
        return EditResult(row.vault_id, row.revision_id, "proposed", proposal_id=same.id)
    s.add(p)
    s.flush()
    log(s, None, "vault_note.proposed", ENTITY, p.id, agent_id=agent.id, vault_id=p.vault_id, revision_id=r.id,
        digest=p.digest)
    return EditResult(row.vault_id, row.revision_id, "proposed", proposal_id=p.id)


def proposal_content(p: VaultNoteProposal) -> dict:
    return {"schema": DELTA_SCHEMA, "vault_id": p.vault_id, "agent_id": p.agent_id, "person_id": p.person_id,
            "revision_id": p.revision_id, "base_sha256": p.base_sha256, "edited_sha256": p.edited_sha256,
            "classification": p.classification, "delta": p.delta}


def proposal_digest(p: VaultNoteProposal) -> str:
    return _sha(dumps(_normalise(proposal_content(p))).encode("utf-8"))


def proposal_row(p: VaultNoteProposal) -> dict:
    return {**{k: v for k, v in proposal_content(p).items() if k != "schema"}, "id": p.id, "digest": p.digest,
            "status": p.status, "decided_by_id": p.decided_by_id, "decided_at": p.decided_at,
            "created_at": p.created_at, "integration_mode": "test"}


# ---------- review ----------

def _may_read(s: Session, user: User, p: VaultNoteProposal) -> bool:
    """The vault's person and the document's qualified approvers, each only while they may read the revision."""
    r = s.get(DocumentRevision, p.revision_id)
    doc = s.get(Document, r.document_id) if r is not None else None
    return (r is not None and doc is not None
            and DOC.can_read_revision(s, user, ACC.effective_access(s, user), doc, r)
            and (p.person_id == user.id or DOC.is_qualified_approver(s, user, doc)))


def proposals(s: Session, user: User) -> list[VaultNoteProposal]:
    return [p for p in s.scalars(select(VaultNoteProposal).order_by(VaultNoteProposal.id)) if _may_read(s, user, p)]


def require_proposal(s: Session, user: User, proposal_id: int) -> VaultNoteProposal:
    p = s.get(VaultNoteProposal, proposal_id)
    if p is None or not _may_read(s, user, p):
        raise NotFound(NOT_FOUND)
    return p


def _decide(s: Session, user: User, proposal_id: int, digest, status: str) -> VaultNoteProposal:
    if s.info.get("actor_kind") != "human" or not user.active:
        raise Forbidden("only a signed-in person reviews a vault note proposal")
    p = require_proposal(s, user, proposal_id)
    s.refresh(p, with_for_update=True)
    r = s.get(DocumentRevision, p.revision_id)
    assert r is not None

    def refuse(code: int, message: str, reason: str) -> AuditedRefusal:
        e = AuditedRefusal(code, message, actor=user, action="vault_note.refused", entity=ENTITY, entity_id=p.id,
                           reason=reason, public_reason=True)
        e.detail["attempted"] = status
        return e

    if p.person_id == user.id:
        raise refuse(403, "an edit in your own agent's vault is reviewed by someone else", "self")
    if DOC.has_delegation(s, user.id):
        raise refuse(403, "a person with a delegation cannot review a vault note proposal", "delegation")
    if digest != p.digest or proposal_digest(p) != p.digest:
        raise refuse(409, "the digest does not match the proposal; read it again and confirm its digest",
                     "digest_mismatch")
    if p.status != PROPOSED:
        raise refuse(409, f"the proposal is already {p.status}", "wrong_state")
    if status == APPROVED and r.status != "approved":
        raise refuse(409, "the revision is no longer approved", "source_not_approved")
    p.status, p.decided_by_id, p.decided_at = status, user.id, utcnow()
    s.flush()
    log(s, user, f"vault_note.{status}", ENTITY, p.id, digest=p.digest, revision_id=p.revision_id,
        vault_id=p.vault_id)
    return p


def approve(s: Session, user: User, proposal_id: int, *, digest) -> VaultNoteProposal:
    return _decide(s, user, proposal_id, digest, APPROVED)


def reject(s: Session, user: User, proposal_id: int, *, digest) -> VaultNoteProposal:
    return _decide(s, user, proposal_id, digest, REJECTED)


# ---------- the agent's own reads ----------

def read_notes(s: Session, folder: VaultFolder, agent: AgentProfile) -> dict[int, str]:
    """The notes the agent gets now (revision id -> text): exported to its current vault, readable to it at this
    moment, and with the bytes that were exported (a hand-edited or planted file is never served)."""
    reader = _Reader(s, agent)
    out = {}
    for row in _rows(s, agent.id):
        if row.vault_id != reader.vault_id or reader.document_of(s.get(DocumentRevision, row.revision_id)) is None:
            continue
        data = folder.read(row.vault_id, row.revision_id)
        if data is not None and _sha(data) == row.note_sha256:
            out[row.revision_id] = data.decode("utf-8")
    return out
