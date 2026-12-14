"""Memory banks (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148). Mode ``test`` (the ``reference`` store); synthetic people
only. Memory is working knowledge, never QMS authority: nothing here grants, approves or sends, and no formal answer
reads or cites it (``answers`` and ``retrieval`` do not import this package: ``tests/test_memory.py``).

**Banks.** QMS OS serves one organisation (no tenant table), so the tenant is the fixed ``TENANT``. A person's bank is
named by the id the server derives from the tenant, the person and the person's current QMS role
(``bank_id_of``): a role change gives another bank, and the old one stays, unread, until the role comes back. An agent
works in the bank of the person it assists, capped at its ceiling (R-48). One shared bank (``SHARED_BANK``) holds
reviewed cross-team lessons. **The bank a request names is never trusted**: every call names one, and the service
compares it with the caller's own; the caller's own bank is read and written; the shared bank is read, and written
only through a reviewed lesson proposal (``review_required``); **any other id is the 404 of a missing bank, with no
content, whoever asks and whatever the id** (audited as ``memory.refused``, reason ``other_bank``). The store is handed
only the bank id derived here, and returns only items within it (``store.py``).

**Writing** (``write``): the person, signed in, or their active agent (service only; no agent route) adds an item to
their own bank: a ``preference``, ``lesson`` or ``reference`` (a reference names its source), 1 to 1000 characters, a
classification (an agent's at most its ceiling), and optionally a source: an approved document revision the writer can
read, or a confirmed, current voice transcript of the person's own. **Excluded classes are refused by rule** and
audited without the text: a mail original as source (``raw_mail``), an unconfirmed transcript
(``unverified_transcript``), and text the rules ``memory-rules/1`` place in ``raw_mail``, ``credential``,
``privileged_legal`` or ``candidate_cv`` (``rules.py``).

**Correction, expiry and restore** (``correct``, ``expire``, ``restore``): only the person, signed in, on their own
bank; an agent writes new items only. Each carries the digest and version of the item as read and is checked in this
order: the bank, the item within it (else the 404 of a missing item), ``digest_mismatch``, ``stale_version``,
``wrong_state`` (correcting or expiring an expired item, restoring an active one), then the fields. Each raises the
version by one and writes one ``memory_item_versions`` row; **nothing is deleted** (D-14): a corrected item's old
versions stay, and only the current text of an active item is recalled.

**The shared bank** changes only through a **lesson proposal** (``propose_lesson``): to ``add`` a lesson, or to
``correct``, ``expire`` or ``restore`` one (naming the lesson and the digest read). Any signed-in person or their
agent proposes; a person with the reviewer role (``MA``, a candidate until R-4), signed in with a fresh step-up (the
route), not the proposer (``self``), approves or rejects the exact proposal (its digest); approval writes the shared
bank in the same transaction, recorded with the reviewer and the proposal. A shared lesson is ``public`` or
``internal``.

**Reads** (R-44): a person's bank is read by that person and their active agent (capped at its ceiling); the shared
bank by every signed-in person and their agents (capped); a lesson proposal by its proposer and the reviewers.
Everyone else gets the 404 of a missing bank, item or proposal. The audit trail never holds an item's text.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..documents import service as DOC
from ..models import (
    MEMORY_KINDS,
    AgentProfile,
    AuditEvent,
    Document,
    DocumentRevision,
    MemoryItem,
    MemoryItemVersion,
    MemoryLessonProposal,
    User,
    VoiceEvent,
    VoiceTranscript,
)
from ..rules.findings import Role
from ..services import access as ACC
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps
from . import rules as RL
from .store import ACTIVE, EXPIRED, MemoryStore, ReferenceStore

RECORD_SCHEMA = "memory-item/1"
LESSON_SCHEMA = "memory-lesson/1"
BANK_SCHEMA = "b1"
TENANT = "local"                                    # one organisation per deployment; no tenant table (R-148)
SHARED_BANK = f"{BANK_SCHEMA}.{TENANT}.shared-lessons"
ENTITY, LESSON_ENTITY = "memory_item", "memory_lesson"
TEXT_LIMIT = 1000
REVIEWER_ROLE = Role.MA                              # candidate until R-4 (as D-04 and D-15)
SHARED_CLASSES = ("public", "internal")
LESSON_ACTIONS = ("add", "correct", "expire", "restore")
PROPOSED, APPROVED, REJECTED = "proposed", "approved", "rejected"
BANK_NOT_FOUND = "memory bank not found"
ITEM_NOT_FOUND = "memory item not found"
LESSON_NOT_FOUND = "lesson proposal not found"
SOURCE_REFUSED = ("the source must be an approved document revision you can read, or a confirmed, current voice "
                  "transcript of your own")
BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
PAST = {"write": "written", "correct": "corrected", "expire": "expired", "restore": "restored"}
_STORE: MemoryStore = ReferenceStore()
_STORE_NAME = "reference"


@dataclass(frozen=True)
class Caller:
    """Who calls: the person, or an active agent of the person (``agent``)."""
    person: User
    agent: AgentProfile | None = None

    @property
    def kind(self) -> str:
        return "agent" if self.agent is not None else "person"

    @property
    def ceiling(self) -> str:
        return self.agent.max_classification if self.agent is not None else ACC.LEVELS[-1]


# ---------- callers and banks ----------

def _caller(s: Session, who) -> Caller:
    if isinstance(who, AgentProfile):
        person = s.get(User, who.person_id)
        if who.revoked_at is not None or person is None or not person.active:
            raise Forbidden("this agent is revoked or its person is inactive: it has no memory")
        return Caller(person, who)
    if s.info.get("actor_kind") != "human" or not isinstance(who, User) or not who.active:
        raise Forbidden("only a signed-in person or their agent has a memory bank")
    return Caller(who)


def _person_only(s: Session, who) -> Caller:
    c = _caller(s, who)
    if c.agent is not None:
        raise Forbidden("an agent writes new items only: correcting, expiring and restoring are its person's")
    return c


def bank_id_of(person: User) -> str:
    """The bank of ``person`` in their current role: derived here, never taken from a request."""
    return f"{BANK_SCHEMA}.{TENANT}.p{person.id}.{str(person.role).lower()}"


def banks(s: Session, who) -> list[dict]:
    c = _caller(s, who)
    return [{"bank_id": bank_id_of(c.person), "kind": "own", "role": c.person.role, "store": _STORE_NAME,
             "integration_mode": "test"},
            {"bank_id": SHARED_BANK, "kind": "shared", "role": None, "store": _STORE_NAME,
             "integration_mode": "test"}]


def _refusal(status: int, message: str, c: Caller, entity: str, entity_id: int | None, attempted: str, reason: str,
             *, public: bool) -> AuditedRefusal:
    r = AuditedRefusal(status, message, actor=c.person, action=f"{'memory' if entity == ENTITY else entity}.refused",
                       entity=entity, entity_id=entity_id, reason=reason, public_reason=public)
    r.detail["attempted"] = attempted
    r.detail["by"] = c.kind
    if c.agent is not None:
        r.detail["agent_id"] = c.agent.id
    return r


def _bank(c: Caller, named, attempted: str, *, write: bool) -> str:
    """The bank the call may use: the caller's own, or the shared bank to read; anything else is refused."""
    own = bank_id_of(c.person)
    if isinstance(named, str) and named == own:
        return own
    if isinstance(named, str) and named == SHARED_BANK:
        if write:
            raise _refusal(403, "the shared lessons bank is written only through a reviewed lesson proposal", c,
                           ENTITY, None, attempted, "review_required", public=True)
        return SHARED_BANK
    raise _refusal(404, BANK_NOT_FOUND, c, ENTITY, None, attempted, "other_bank", public=False)


def _visible(c: Caller, classification: str) -> bool:
    return ACC.LEVELS.index(classification) <= ACC.LEVELS.index(c.ceiling)


# ---------- the record ----------

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_of(kind: str | None, ref: str | None) -> dict | None:
    return None if kind is None else {"kind": kind, "ref": ref}


def content(item: MemoryItem) -> dict:
    return {"schema": RECORD_SCHEMA, "item_id": item.id, "bank_id": item.bank_id, "version": item.version,
            "status": item.status, "kind": item.kind, "classification": item.classification, "text": item.text,
            "source": source_of(item.source_kind, item.source_ref)}


def canonical(item: MemoryItem) -> str:
    return dumps(_normalise(content(item)))


def digest(item: MemoryItem) -> str:
    return _sha(canonical(item))


def item_row(item: MemoryItem) -> dict:
    return {**{k: v for k, v in content(item).items() if k not in ("schema", "item_id")}, "id": item.id,
            "digest": digest(item), "created_at": item.created_at, "updated_at": item.updated_at,
            "store": _STORE_NAME, "integration_mode": "test"}


def version_row(v: MemoryItemVersion) -> dict:
    return {"id": v.id, "item_id": v.item_id, "action": v.action, "expected_version": v.expected_version,
            "version": v.version, "actor_kind": v.actor_kind, "person_id": v.person_id, "agent_id": v.agent_id,
            "lesson_id": v.lesson_id, "confirmed_digest": v.confirmed_digest, "digest": v.digest,
            "content": json.loads(v.content_json), "at": v.at}


def lesson_content(p: MemoryLessonProposal) -> dict:
    return {"schema": LESSON_SCHEMA, "action": p.action, "item_id": p.item_id, "item_digest": p.item_digest,
            "text": p.text, "classification": p.classification, "source": source_of(p.source_kind, p.source_ref),
            "proposer_kind": p.proposer_kind, "proposed_by_id": p.proposed_by_id, "agent_id": p.agent_id}


def lesson_digest(p: MemoryLessonProposal) -> str:
    return _sha(dumps(_normalise(lesson_content(p))))


def lesson_row(p: MemoryLessonProposal) -> dict:
    return {**{k: v for k, v in lesson_content(p).items() if k != "schema"}, "id": p.id, "digest": p.digest,
            "status": p.status, "decided_by_id": p.decided_by_id, "decided_at": p.decided_at,
            "created_at": p.created_at, "integration_mode": "test"}


# ---------- reads ----------

def recall(s: Session, who, bank, *, store: MemoryStore | None = None) -> list[MemoryItem]:
    """What memory offers the caller from the bank named: the current version of every active item it may see."""
    c = _caller(s, who)
    b = _bank(c, bank, "recall", write=False)
    return [i for i in (store or _STORE).items(s, b, active_only=True) if _visible(c, i.classification)]


def items(s: Session, who, bank, *, store: MemoryStore | None = None) -> list[MemoryItem]:
    """Every item of the bank named that the caller may see, active or expired (to correct or restore it)."""
    c = _caller(s, who)
    b = _bank(c, bank, "list", write=False)
    return [i for i in (store or _STORE).items(s, b, active_only=False) if _visible(c, i.classification)]


def require_item(s: Session, who, bank, item_id, *, store: MemoryStore | None = None) -> MemoryItem:
    c = _caller(s, who)
    b = _bank(c, bank, "read", write=False)
    item = (store or _STORE).item(s, b, item_id)
    if item is None or not _visible(c, item.classification):
        raise NotFound(ITEM_NOT_FOUND)
    return item


def versions(s: Session, who, bank, item_id, *, store: MemoryStore | None = None) -> list[MemoryItemVersion]:
    item = require_item(s, who, bank, item_id, store=store)
    return (store or _STORE).versions(s, item.bank_id, item.id)


# ---------- the fields ----------

def _text(value) -> str:
    v = unicodedata.normalize("NFC", value).strip() if isinstance(value, str) else ""
    if not v or len(v) > TEXT_LIMIT:
        raise RuleViolation(f"text must be 1 to {TEXT_LIMIT} characters")
    if any((unicodedata.category(ch) == "Cc" and ch not in "\n\t") or ch in BIDI_CONTROLS for ch in v):
        raise RuleViolation("text may not hold control characters other than line feed and tab, nor bidirectional "
                            "controls")
    return v


def _classification(c: Caller, value, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise RuleViolation(f"classification must be one of {', '.join(allowed)}")
    if not _visible(c, value):
        raise RuleViolation("an agent may not write above its ceiling")
    return value


def _excluded(c: Caller, text, attempted: str, entity: str, entity_id: int | None) -> None:
    """The excluded classes, read on the text as given (before its shape is checked), so that raw mail is refused as
    ``raw_mail`` whatever its line endings."""
    reason = RL.excluded_class(text) if isinstance(text, str) else None
    if reason is not None:
        raise _refusal(422, f"memory may not hold this text: it falls in the excluded class {reason} "
                       f"({RL.RULES})", c, entity, entity_id, attempted, reason, public=True)


def _revision_readable(s: Session, c: Caller, revision_id: int) -> bool:
    r = s.get(DocumentRevision, revision_id)
    doc = s.get(Document, r.document_id) if r is not None else None
    if r is None or doc is None or r.status != "approved":
        return False
    access = ACC.agent_access(s, c.agent) if c.agent is not None else ACC.effective_access(s, c.person)
    return DOC.can_read_revision(s, c.person, access, doc, r)


def _source(s: Session, c: Caller, value, attempted: str, entity: str,
            entity_id: int | None) -> tuple[str | None, str | None]:
    """The source as stored (kind, ref), or a refusal: a mail original is ``raw_mail``, an unconfirmed transcript
    ``unverified_transcript``; a missing and an unreadable source are the same 422."""
    if value is None:
        return None, None
    if not isinstance(value, dict) or set(value) != {"kind", "ref"}:
        raise RuleViolation("source must be {kind, ref} or null")
    kind, ref = value["kind"], value["ref"]
    if kind == "mail_original":                     # raw mail never enters memory, whatever the object
        raise _refusal(422, "memory may not hold a mail original: it falls in the excluded class raw_mail", c, entity,
                       entity_id, attempted, "raw_mail", public=True)
    if not isinstance(ref, str) or not ref.isascii() or not ref.isdigit() or len(ref) > 18:
        raise RuleViolation(SOURCE_REFUSED)
    rid = int(ref)
    if kind == "document_revision":
        if not _revision_readable(s, c, rid):
            raise RuleViolation(SOURCE_REFUSED)
        return kind, str(rid)
    if kind == "voice_transcript":
        t = s.get(VoiceTranscript, rid)
        ev = s.get(VoiceEvent, t.voice_event_id) if t is not None else None
        if t is None or ev is None or ev.person_id != c.person.id or not _visible(c, t.data_class):
            raise RuleViolation(SOURCE_REFUSED)
        latest = s.scalar(select(func.max(VoiceTranscript.version_no)).where(
            VoiceTranscript.voice_event_id == t.voice_event_id))
        if t.status == "unverified":
            raise _refusal(422, "memory may not hold an unconfirmed voice transcript: it falls in the excluded class "
                           "unverified_transcript", c, entity, entity_id, attempted, "unverified_transcript",
                           public=True)
        if t.version_no != latest:
            raise RuleViolation(SOURCE_REFUSED)
        return kind, str(rid)
    raise RuleViolation(SOURCE_REFUSED)


# ---------- writes to a person's own bank ----------

def _audit(s: Session, c: Caller, action: str, entity: str, entity_id: int, **detail) -> None:
    if c.agent is None:
        log(s, c.person, action, entity, entity_id, **detail)
    else:                                   # an agent writes through the service only: recorded as the agent
        s.add(AuditEvent(actor_id=c.person.id, action=action, entity=entity, entity_id=entity_id,
                         detail={**detail, "agent_id": c.agent.id}, actor_kind="agent",
                         channel=s.info.get("channel")))


def _record(s: Session, st: MemoryStore, c: Caller, item: MemoryItem, action: str, expected_version: int,
            confirmed: str | None, lesson: MemoryLessonProposal | None = None) -> MemoryItemVersion:
    text = canonical(item)
    after = _sha(text)
    v = MemoryItemVersion(item_id=item.id, action=action, expected_version=expected_version, version=item.version,
                          actor_kind=c.kind, person_id=c.person.id,
                          agent_id=c.agent.id if c.agent is not None else None,
                          lesson_id=lesson.id if lesson is not None else None, confirmed_digest=confirmed,
                          content_json=text, digest=after)
    st.record(s, item.bank_id, v)
    _audit(s, c, f"{ENTITY}.{PAST[action]}", ENTITY, item.id, by=c.kind,
           bank="shared" if item.bank_id == SHARED_BANK else "own", expected_version=expected_version,
           version=item.version, confirmed_digest=confirmed, digest=after, kind=item.kind,
           classification=item.classification, source_kind=item.source_kind,
           lesson_id=lesson.id if lesson is not None else None)
    return v


def write(s: Session, who, bank, *, kind, text, classification, source=None,
          store: MemoryStore | None = None) -> MemoryItem:
    """The person, or their agent, adds an item to their own bank; it starts ``active`` at version 1."""
    st = store or _STORE
    c = _caller(s, who)
    b = _bank(c, bank, "write", write=True)
    if kind not in MEMORY_KINDS:
        raise RuleViolation(f"kind must be one of {', '.join(MEMORY_KINDS)}")
    _excluded(c, text, "write", ENTITY, None)
    value = _text(text)
    cls = _classification(c, classification, tuple(ACC.LEVELS))
    sk, sr = _source(s, c, source, "write", ENTITY, None)
    if kind == "reference" and sk is None:
        raise RuleViolation("a reference names its source")
    now = utcnow()
    item = st.add(s, b, MemoryItem(bank_id=b, owner_id=c.person.id, version=1, status=ACTIVE, kind=kind,
                                   classification=cls, text=value, source_kind=sk, source_ref=sr, created_at=now,
                                   updated_at=now))
    _record(s, st, c, item, "write", 0, None)
    return item


def _locked(s: Session, st: MemoryStore, c: Caller, b: str, item_id, attempted: str, expected_version,
            given_digest) -> tuple[MemoryItem, str]:
    """The item, locked and read within bank ``b``, after the digest and version checks."""
    item = st.item(s, b, item_id, lock=True)
    if item is None or not _visible(c, item.classification):
        raise NotFound(ITEM_NOT_FOUND)
    confirmed = digest(item)
    if given_digest != confirmed:
        raise _refusal(409, "the item has changed since it was read: read it again", c, ENTITY, item.id, attempted,
                       "digest_mismatch", public=True)
    if type(expected_version) is not int or expected_version != item.version:
        raise _refusal(409, "the expected version is not the item's version", c, ENTITY, item.id, attempted,
                       "stale_version", public=True)
    return item, confirmed


def _state(c: Caller, item: MemoryItem, wanted: str, attempted: str) -> None:
    if item.status != wanted:
        raise _refusal(409, f"the item is {item.status}: it cannot be {PAST[attempted]}", c, ENTITY, item.id,
                       attempted, "wrong_state", public=True)


def correct(s: Session, who, bank, item_id, *, expected_version, digest, text, classification, source=None,
            store: MemoryStore | None = None) -> MemoryItem:
    """The person corrects an active item of their own bank: a new version; the old ones are kept, never recalled."""
    st = store or _STORE
    c = _person_only(s, who)
    b = _bank(c, bank, "correct", write=True)
    item, confirmed = _locked(s, st, c, b, item_id, "correct", expected_version, digest)
    _state(c, item, ACTIVE, "correct")
    _excluded(c, text, "correct", ENTITY, item.id)
    value = _text(text)
    cls = _classification(c, classification, tuple(ACC.LEVELS))
    sk, sr = _source(s, c, source, "correct", ENTITY, item.id)
    if item.kind == "reference" and sk is None:
        raise RuleViolation("a reference names its source")
    item.text, item.classification, item.source_kind, item.source_ref = value, cls, sk, sr
    item.version += 1
    item.updated_at = utcnow()
    s.flush()
    _record(s, st, c, item, "correct", expected_version, confirmed)
    return item


def _set_status(s: Session, st: MemoryStore, c: Caller, item: MemoryItem, action: str, expected_version: int,
                confirmed: str, lesson: MemoryLessonProposal | None = None) -> MemoryItem:
    item.status = EXPIRED if action == "expire" else ACTIVE
    item.version += 1
    item.updated_at = utcnow()
    s.flush()
    _record(s, st, c, item, action, expected_version, confirmed, lesson)
    return item


def expire(s: Session, who, bank, item_id, *, expected_version, digest,
           store: MemoryStore | None = None) -> MemoryItem:
    """The person hides an active item of their own bank from recall; every version is kept."""
    st = store or _STORE
    c = _person_only(s, who)
    b = _bank(c, bank, "expire", write=True)
    item, confirmed = _locked(s, st, c, b, item_id, "expire", expected_version, digest)
    _state(c, item, ACTIVE, "expire")
    return _set_status(s, st, c, item, "expire", expected_version, confirmed)


def restore(s: Session, who, bank, item_id, *, expected_version, digest,
            store: MemoryStore | None = None) -> MemoryItem:
    """The person brings an expired item of their own bank back into recall, as it was."""
    st = store or _STORE
    c = _person_only(s, who)
    b = _bank(c, bank, "restore", write=True)
    item, confirmed = _locked(s, st, c, b, item_id, "restore", expected_version, digest)
    _state(c, item, EXPIRED, "restore")
    return _set_status(s, st, c, item, "restore", expected_version, confirmed)


# ---------- the shared bank: lesson proposals and their review ----------

def is_reviewer(person: User) -> bool:
    return person.active and person.role == REVIEWER_ROLE


def _can_read_lesson(c: Caller, p: MemoryLessonProposal) -> bool:
    if p.classification is not None and not _visible(c, p.classification):
        return False
    return p.proposed_by_id == c.person.id or is_reviewer(c.person)


def require_lesson(s: Session, who, lesson_id) -> MemoryLessonProposal:
    c = _caller(s, who)
    p = s.get(MemoryLessonProposal, lesson_id) if type(lesson_id) is int else None
    if p is None or not _can_read_lesson(c, p):
        raise NotFound(LESSON_NOT_FOUND)
    return p


def lessons(s: Session, who) -> list[MemoryLessonProposal]:
    c = _caller(s, who)
    return [p for p in s.scalars(select(MemoryLessonProposal).order_by(MemoryLessonProposal.id))
            if _can_read_lesson(c, p)]


def propose_lesson(s: Session, who, *, action, item_id=None, item_digest=None, text=None, classification=None,
                   source=None, store: MemoryStore | None = None) -> MemoryLessonProposal:
    """A person, or their agent, proposes a change to the shared bank; nothing is written there until a review."""
    st = store or _STORE
    c = _caller(s, who)
    if action not in LESSON_ACTIONS:
        raise RuleViolation(f"action must be one of {', '.join(LESSON_ACTIONS)}")
    fields: dict = {"item_id": None, "item_digest": None, "text": None, "classification": None,
                    "source_kind": None, "source_ref": None}
    if action != "add":
        item = st.item(s, SHARED_BANK, item_id) if type(item_id) is int else None
        if item is None or not _visible(c, item.classification):
            raise RuleViolation("item_id must name a lesson of the shared bank you can read")
        if item_digest != digest(item):
            raise _refusal(409, "the lesson has changed since it was read: read it again", c, LESSON_ENTITY, None,
                           f"propose_{action}", "digest_mismatch", public=True)
        if item.status != (EXPIRED if action == "restore" else ACTIVE):
            raise _refusal(409, f"the lesson is {item.status}: it cannot be {PAST[action]}", c, LESSON_ENTITY, None,
                           f"propose_{action}", "wrong_state", public=True)
        fields.update(item_id=item.id, item_digest=item_digest)
    if action in ("add", "correct"):
        _excluded(c, text, f"propose_{action}", LESSON_ENTITY, None)
        value = _text(text)
        cls = _classification(c, classification, SHARED_CLASSES)
        sk, sr = _source(s, c, source, f"propose_{action}", LESSON_ENTITY, None)
        fields.update(text=value, classification=cls, source_kind=sk, source_ref=sr)
    elif text is not None or classification is not None or source is not None:
        raise RuleViolation(f"a proposal to {action} a lesson carries no text, classification or source")
    p = MemoryLessonProposal(action=action, proposer_kind=c.kind, proposed_by_id=c.person.id,
                             agent_id=c.agent.id if c.agent is not None else None, status=PROPOSED, **fields)
    p.digest = lesson_digest(p)
    s.add(p)
    s.flush()
    _audit(s, c, f"{LESSON_ENTITY}.proposed", LESSON_ENTITY, p.id, by=c.kind, change=action, item_id=p.item_id,
           digest=p.digest, classification=p.classification)
    return p


def _human(s: Session, actor) -> Caller:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active:
        raise Forbidden("only a signed-in person reviews a lesson proposal; agents and channels cannot")
    return Caller(actor)


def _decidable(s: Session, c: Caller, lesson_id, given_digest, attempted: str) -> MemoryLessonProposal:
    p = (s.get(MemoryLessonProposal, lesson_id, with_for_update=True, populate_existing=True)
         if type(lesson_id) is int else None)
    if p is None or not _can_read_lesson(c, p):
        raise NotFound(LESSON_NOT_FOUND)
    if given_digest != p.digest or lesson_digest(p) != p.digest:
        raise _refusal(409, "the proposal is not the one read: read it again", c, LESSON_ENTITY, p.id, attempted,
                       "digest_mismatch", public=True)
    if p.status != PROPOSED:
        raise _refusal(409, f"the proposal is {p.status}: it is decided once", c, LESSON_ENTITY, p.id, attempted,
                       "wrong_state", public=True)
    if not is_reviewer(c.person):
        raise _refusal(403, "only a lesson reviewer decides a proposal", c, LESSON_ENTITY, p.id, attempted,
                       "not_qualified", public=True)
    if p.proposed_by_id == c.person.id:
        raise _refusal(403, "a proposal is decided by someone other than its proposer", c, LESSON_ENTITY, p.id,
                       attempted, "self", public=True)
    return p


def approve_lesson(s: Session, actor, lesson_id, *, digest: str,
                   store: MemoryStore | None = None) -> MemoryLessonProposal:
    """The reviewer approves the exact proposal read: the shared bank changes in the same transaction."""
    st = store or _STORE
    c = _human(s, actor)
    p = _decidable(s, c, lesson_id, digest, "approve")
    if p.action == "add":
        now = utcnow()
        assert p.text is not None and p.classification is not None
        item = st.add(s, SHARED_BANK, MemoryItem(bank_id=SHARED_BANK, owner_id=None, version=1, status=ACTIVE,
                                                 kind="lesson", classification=p.classification, text=p.text,
                                                 source_kind=p.source_kind, source_ref=p.source_ref, created_at=now,
                                                 updated_at=now))
        _record(s, st, c, item, "write", 0, None, p)
    else:
        assert p.item_id is not None and p.item_digest is not None
        found = st.item(s, SHARED_BANK, p.item_id, lock=True)
        if found is None:
            raise NotFound(ITEM_NOT_FOUND)
        item = found
        if _sha(canonical(item)) != p.item_digest:
            raise _refusal(409, "the lesson has changed since this proposal: propose again", c, LESSON_ENTITY, p.id,
                           "approve", "stale_version", public=True)
        expected = item.version
        if p.action == "correct":
            _state(c, item, ACTIVE, "correct")
            assert p.text is not None and p.classification is not None
            item.text, item.classification = p.text, p.classification
            item.source_kind, item.source_ref = p.source_kind, p.source_ref
            item.version += 1
            item.updated_at = utcnow()
            s.flush()
            _record(s, st, c, item, "correct", expected, p.item_digest, p)
        else:
            _state(c, item, EXPIRED if p.action == "restore" else ACTIVE, p.action)
            _set_status(s, st, c, item, p.action, expected, p.item_digest, p)
    now = utcnow()
    p.status, p.decided_by_id, p.decided_at = APPROVED, c.person.id, now
    s.flush()
    log(s, c.person, f"{LESSON_ENTITY}.approved", LESSON_ENTITY, p.id, change=p.action, item_id=item.id,
        digest=p.digest)
    return p


def reject_lesson(s: Session, actor, lesson_id, *, digest: str) -> MemoryLessonProposal:
    """The reviewer rejects the exact proposal read; the shared bank is unchanged."""
    c = _human(s, actor)
    p = _decidable(s, c, lesson_id, digest, "reject")
    p.status, p.decided_by_id, p.decided_at = REJECTED, c.person.id, utcnow()
    s.flush()
    log(s, c.person, f"{LESSON_ENTITY}.rejected", LESSON_ENTITY, p.id, change=p.action, item_id=p.item_id,
        digest=p.digest)
    return p
