"""External message drafts and their human review (MVP-4 slice 7; ADR 0011 (k); R-136 A, R-147). Mode ``test``;
synthetic people and ``.example`` addresses only.

**A draft** is the exact message one person would send: from their own address (the sending identity), to 1 to 20
recipients, with a subject, a body, 0 to 10 attachments named by the SHA-256 of evidence objects, and optionally the
mail original it answers (``in_reply_to``). Its **digest** is the SHA-256 of its canonical JSON (sorted keys, NFC, as
R-59) covering the draft's id and version and every one of those fields; any change gives another digest.

**Who writes.** The person themselves (a signed-in human: ``Session.info["actor_kind"] == "human"``) or an active agent
of that person (``AgentProfile``; service only, there is no agent route) may ``create`` and ``revise`` a draft. Only the
person, signed in, may ``approve`` or ``discard`` it; the routes take ``step_up_user`` for both, so agents and channel
principals never reach them, and the check here is the second line. An agent, a mail, a voice event or a Telegram
update never moves a draft past ``draft``: nothing but ``api/draft_routes.py`` imports this module
(``tests/test_drafts.py``).

**An action on a draft** (``revise``, ``approve``, ``discard``) carries the digest and the version of the draft as read,
checked in this order: the draft locked and read (one the caller may not read is the 404 of a missing one), then
``digest_mismatch`` (409: the draft changed since it was read, so a changed draft always needs a new review), then
``stale_version`` (409), then ``wrong_state`` (409: an approved or discarded draft is final), then the fields (422).
Every refusal rolls back and is audited as ``message_draft.refused`` with its reason and the action attempted, never
the message; the reason is in the body. Each action raises the version by one and writes one
``message_draft_actions`` row: who (the person, or the agent), the versions, the digest confirmed, and the draft's
canonical content and digest after it. **Approval** also re-checks that the person can still read every attachment and
the original it answers, and writes the draft's one ``outbox`` row in the same transaction: the exact envelope
approved, its digest and an idempotency key derived from them (``outbox.py`` delivers it).

**Reads** (R-44): a draft is read by the person it is for (and their active agent, through this service); everyone else,
``MA`` included, gets the 404 of a missing draft, and lists leave it out with no count. The audit trail never holds the
recipients, subject, body or attachments' content: digests, versions and counts only.

**A reply to a complaint (MVP-4 slice 11; R-151).** A draft written through ``complaints/journey.py`` is linked to the
complaint it answers. Its person sees the complaint's id with the draft; the id is not in the message, its digest or
the envelope, and a revision keeps the mail original it answers. Everything else is as for any draft.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence.contract import MAIL
from ..models import (
    AgentProfile,
    AuditEvent,
    ComplaintReply,
    EvidenceObject,
    MessageDraft,
    MessageDraftAction,
    OutboxMessage,
    User,
)
from ..services import access as ACC
from ..services import mailbox as MB
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps

RECORD_SCHEMA = "message-draft/1"
KEY_SCHEMA = "outbox/1"
ENTITY = "message_draft"
DRAFT, APPROVED, DISCARDED = "draft", "approved", "discarded"
MAX_RECIPIENTS, MAX_ATTACHMENTS = 20, 10
ADDRESS_LIMIT, SUBJECT_LIMIT, BODY_LIMIT = 200, 300, 20000
NOT_FOUND = "draft not found"
ATTACHMENT_REFUSED = "each attachment must be the SHA-256 of evidence you can read"
REPLY_REFUSED = "in_reply_to must be the SHA-256 of a mail original you can read"
REPLY_KEPT = "a reply to a complaint keeps the mail original it answers"
# one plain address under a reserved .example domain (synthetic only, as R-142): no display name, no list, no comment
ADDRESS_RE = re.compile(r"[a-z0-9._%+-]{1,64}@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+example")
HASH_RE = re.compile(r"[0-9a-f]{64}")
BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
PAST = {"create": "created", "revise": "revised", "approve": "approved", "discard": "discarded"}


@dataclass(frozen=True)
class Author:
    """Who writes a draft: the person, or an agent of the person (``agent``)."""
    person: User
    agent: AgentProfile | None = None

    @property
    def kind(self) -> str:
        return "agent" if self.agent is not None else "person"

    @property
    def reader(self) -> User | AgentProfile:
        return self.agent if self.agent is not None else self.person


# ---------- people ----------

def _person_of(s: Session, reader) -> User | None:
    """The person whose drafts ``reader`` may read: the person themselves, or the person an active agent assists."""
    if isinstance(reader, AgentProfile):
        person = s.get(User, reader.person_id)
        if reader.revoked_at is not None or person is None or not person.active:
            return None
        return person
    if isinstance(reader, User):
        return reader if reader.active else None
    return None


def _author(s: Session, author) -> Author:
    if isinstance(author, AgentProfile):
        person = _person_of(s, author)
        if person is None:
            raise Forbidden("this agent is revoked or its person is inactive: it cannot write a draft")
        return Author(person, author)
    if s.info.get("actor_kind") != "human" or not isinstance(author, User) or not author.active:
        raise Forbidden("only a signed-in person or their agent may write a draft")
    return Author(author)


def _human(s: Session, actor) -> User:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active:
        raise Forbidden("only the signed-in person a draft is for may approve or discard it; agents and channels "
                        "cannot")
    return actor


# ---------- reads ----------

def can_read(s: Session, reader, d: MessageDraft) -> bool:
    person = _person_of(s, reader)
    return person is not None and d.sender_id == person.id


def require(s: Session, reader, draft_id) -> MessageDraft:
    d = s.get(MessageDraft, draft_id) if type(draft_id) is int else None
    if d is None or not can_read(s, reader, d):
        raise NotFound(NOT_FOUND)
    return d


def readable(s: Session, reader) -> list[MessageDraft]:
    person = _person_of(s, reader)
    if person is None:
        return []
    return list(s.scalars(select(MessageDraft).where(MessageDraft.sender_id == person.id).order_by(MessageDraft.id)))


def content(d: MessageDraft) -> dict:
    return {"schema": RECORD_SCHEMA, "draft_id": d.id, "version": d.version, "from": d.from_address,
            "recipients": json.loads(d.recipients), "subject": d.subject, "body": d.body,
            "attachments": json.loads(d.attachments), "in_reply_to": d.in_reply_to}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(d: MessageDraft) -> str:
    """The draft's canonical JSON at its current version: what the person reviews, and the outbox's envelope."""
    return dumps(_normalise(content(d)))


def digest(d: MessageDraft) -> str:
    return _sha(canonical(d))


def idempotency_key(draft_id: int, version: int, envelope_digest: str) -> str:
    """The outbox row's idempotency key: the same approved envelope always gives the same key."""
    return _sha(f"{KEY_SCHEMA}:{draft_id}:{version}:{envelope_digest}")


def outbox_of(s: Session, d: MessageDraft) -> OutboxMessage | None:
    return s.scalar(select(OutboxMessage).where(OutboxMessage.draft_id == d.id))


def complaint_of(s: Session, d: MessageDraft) -> int | None:
    """The complaint this draft is the reply to, if any."""
    return s.scalar(select(ComplaintReply.complaint_id).where(ComplaintReply.draft_id == d.id))


def row(s: Session, d: MessageDraft) -> dict:
    ob = outbox_of(s, d)
    return {**{k: v for k, v in content(d).items() if k not in ("schema", "draft_id")},
            "id": d.id, "status": d.status, "sender_id": d.sender_id, "digest": digest(d),
            "decided_by_id": d.decided_by_id, "decided_at": d.decided_at, "created_at": d.created_at,
            "updated_at": d.updated_at, "integration_mode": "simulated", "complaint_id": complaint_of(s, d),
            "outbox": None if ob is None else {
                "id": ob.id, "status": ob.status, "draft_version": ob.draft_version, "digest": ob.digest,
                "sender_mode": ob.sender_mode, "external_message_id": ob.external_message_id,
                "delivered_at": ob.delivered_at}}


def actions_of(s: Session, d: MessageDraft) -> list[MessageDraftAction]:
    return list(s.scalars(select(MessageDraftAction).where(MessageDraftAction.draft_id == d.id)
                          .order_by(MessageDraftAction.version)))


def action_row(a: MessageDraftAction) -> dict:
    return {"id": a.id, "draft_id": a.draft_id, "action": a.action, "expected_version": a.expected_version,
            "version": a.version, "actor_kind": a.actor_kind, "person_id": a.person_id, "agent_id": a.agent_id,
            "confirmed_digest": a.confirmed_digest, "digest": a.digest, "content": json.loads(a.content_json),
            "at": a.at}


# ---------- the fields ----------

def _address(value) -> str | None:
    if not isinstance(value, str) or len(value) > ADDRESS_LIMIT:
        return None
    v = value.strip().lower()
    return v if ADDRESS_RE.fullmatch(v) else None


def _from(person: User) -> str:
    v = _address(person.email)
    if v is None:
        raise RuleViolation("the sending identity must be your own address under a reserved .example domain")
    return v


def _recipients(value) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_RECIPIENTS:
        raise RuleViolation(f"recipients must be a list of 1 to {MAX_RECIPIENTS} addresses")
    out = [_address(a) for a in value]
    if any(a is None for a in out):
        raise RuleViolation("each recipient must be one plain address under a reserved .example domain (synthetic "
                            "only)")
    if len(set(out)) != len(out):
        raise RuleViolation("each recipient may be given once")
    return sorted(a for a in out if a is not None)


def _subject(value) -> str:
    v = unicodedata.normalize("NFC", value).strip() if isinstance(value, str) else ""
    if not v or len(v) > SUBJECT_LIMIT:
        raise RuleViolation(f"subject must be 1 to {SUBJECT_LIMIT} characters")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in v):
        raise RuleViolation("subject must be one line without control or format characters")
    return v


def _body(value) -> str:
    v = unicodedata.normalize("NFC", value) if isinstance(value, str) else ""
    if not v.strip() or len(v) > BODY_LIMIT:
        raise RuleViolation(f"body must be 1 to {BODY_LIMIT} characters")
    if any((unicodedata.category(ch) == "Cc" and ch not in "\n\t") or ch in BIDI_CONTROLS for ch in v):
        raise RuleViolation("body may not hold control characters other than line feed and tab, nor bidirectional "
                            "controls")
    return v


def _can_read_object(s: Session, author: Author, sha256: str) -> bool:
    """Whether the author may read this evidence object: a mail original through the mailbox scope rule (R-142),
    anything else through the grants (an agent capped at its ceiling), as the evidence routes read it."""
    obj = s.get(EvidenceObject, sha256)
    if obj is None:
        return False
    if obj.mime == MAIL:
        return MB.can_read_original(s, author.reader, sha256)
    access = (ACC.agent_access(s, author.agent) if author.agent is not None
              else ACC.effective_access(s, author.person))
    return ACC.decide(access, ACC.evidence_resource(obj))


def _attachments(s: Session, author: Author, value) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ATTACHMENTS:
        raise RuleViolation(f"attachments must be a list of at most {MAX_ATTACHMENTS} SHA-256 values")
    for h in value:                                     # a missing and an unreadable object are the same refusal
        if not isinstance(h, str) or not HASH_RE.fullmatch(h) or not _can_read_object(s, author, h):
            raise RuleViolation(ATTACHMENT_REFUSED)
    if len(set(value)) != len(value):
        raise RuleViolation("each attachment may be given once")
    return sorted(value)


def _in_reply_to(s: Session, author: Author, value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not HASH_RE.fullmatch(value) \
            or not MB.can_read_original(s, author.reader, value):
        raise RuleViolation(REPLY_REFUSED)
    return value


def _fields(s: Session, author: Author, *, recipients, subject, body, attachments, in_reply_to) -> dict:
    return {"recipients": dumps(_recipients(recipients)), "subject": _subject(subject), "body": _body(body),
            "attachments": dumps(_attachments(s, author, attachments)),
            "in_reply_to": _in_reply_to(s, author, in_reply_to)}


# ---------- writes ----------

def _audit(s: Session, author: Author, action: str, draft_id: int, **detail) -> None:
    if author.agent is None:
        log(s, author.person, action, ENTITY, draft_id, **detail)
    else:                                   # an agent writes through the service only: recorded as the agent
        s.add(AuditEvent(actor_id=author.person.id, action=action, entity=ENTITY, entity_id=draft_id,
                         detail={**detail, "agent_id": author.agent.id}, actor_kind="agent",
                         channel=s.info.get("channel")))


def _record(s: Session, author: Author, d: MessageDraft, action: str, expected_version: int,
            confirmed: str | None) -> MessageDraftAction:
    text = canonical(d)
    after = _sha(text)
    a = MessageDraftAction(draft_id=d.id, action=action, expected_version=expected_version, version=d.version,
                           actor_kind=author.kind, person_id=author.person.id,
                           agent_id=author.agent.id if author.agent is not None else None,
                           confirmed_digest=confirmed, content_json=text, digest=after)
    s.add(a)
    s.flush()
    _audit(s, author, f"{ENTITY}.{PAST[action]}", d.id, by=author.kind, expected_version=expected_version,
           version=d.version, confirmed_digest=confirmed, digest=after,
           recipients=len(json.loads(d.recipients)), attachments=len(json.loads(d.attachments)),
           in_reply_to=d.in_reply_to)
    return a


def create(s: Session, author, *, recipients, subject, body, attachments, in_reply_to=None) -> MessageDraft:
    """The person, or their agent, writes a new draft for that person; it starts ``draft`` at version 1."""
    a = _author(s, author)
    fields = _fields(s, a, recipients=recipients, subject=subject, body=body, attachments=attachments,
                     in_reply_to=in_reply_to)
    d = MessageDraft(version=1, status=DRAFT, sender_id=a.person.id, from_address=_from(a.person), **fields)
    s.add(d)
    s.flush()
    _record(s, a, d, "create", 0, None)
    return d


def _refuse(status: int, message: str, author: Author, draft_id: int, action: str, reason: str) -> AuditedRefusal:
    r = AuditedRefusal(status, message, actor=author.person, action=f"{ENTITY}.refused", entity=ENTITY,
                       entity_id=draft_id, reason=reason, public_reason=True)
    r.detail["attempted"] = action
    r.detail["by"] = author.kind
    if author.agent is not None:
        r.detail["agent_id"] = author.agent.id
    return r


def _locked(s: Session, author: Author, draft_id, action: str, expected_version, given_digest) -> tuple[MessageDraft,
                                                                                                         str]:
    """The draft, locked and read, after the digest, version and state checks; returns it and the digest confirmed."""
    d = s.get(MessageDraft, draft_id, with_for_update=True, populate_existing=True) if type(draft_id) is int else None
    if d is None or not can_read(s, author.reader, d):
        raise NotFound(NOT_FOUND)
    confirmed = digest(d)
    if given_digest != confirmed:
        raise _refuse(409, "the draft has changed since it was read: read it again and review the exact message",
                      author, d.id, action, "digest_mismatch")
    if type(expected_version) is not int or expected_version != d.version:
        raise _refuse(409, "the expected version is not the draft's version", author, d.id, action, "stale_version")
    if d.status != DRAFT:
        raise _refuse(409, f"the draft is {d.status}: nothing more can be done with it", author, d.id, action,
                      "wrong_state")
    return d, confirmed


def revise(s: Session, author, draft_id, *, expected_version, digest, recipients, subject, body, attachments,
           in_reply_to=None) -> MessageDraft:
    """The person, or their agent, replaces the draft's message; any approval must then review the new digest."""
    a = _author(s, author)
    d, confirmed = _locked(s, a, draft_id, "revise", expected_version, digest)
    fields = _fields(s, a, recipients=recipients, subject=subject, body=body, attachments=attachments,
                     in_reply_to=in_reply_to)
    if fields["in_reply_to"] != d.in_reply_to and complaint_of(s, d) is not None:
        raise RuleViolation(REPLY_KEPT)
    for name, value in fields.items():
        setattr(d, name, value)
    d.version += 1
    d.updated_at = utcnow()
    s.flush()
    _record(s, a, d, "revise", expected_version, confirmed)
    return d


def approve(s: Session, actor, draft_id, *, expected_version, digest) -> MessageDraft:
    """The person approves the exact draft they read (its digest): the draft is final and its one outbox row, holding
    that exact envelope, is written in the same transaction."""
    a = Author(_human(s, actor))
    d, confirmed = _locked(s, a, draft_id, "approve", expected_version, digest)
    attached = json.loads(d.attachments)
    if any(not _can_read_object(s, a, h) for h in attached) or (
            d.in_reply_to is not None and not MB.can_read_original(s, a.person, d.in_reply_to)):
        raise RuleViolation("the draft holds evidence you can no longer read: revise it first")
    envelope = canonical(d)
    key = idempotency_key(d.id, d.version, confirmed)
    now = utcnow()
    d.status, d.decided_by_id, d.decided_at, d.updated_at = APPROVED, a.person.id, now, now
    d.version += 1
    ob = OutboxMessage(draft_id=d.id, draft_version=expected_version, digest=confirmed, envelope_json=envelope,
                       idempotency_key=key, approved_by_id=a.person.id, status="pending")
    s.add(ob)
    s.flush()
    _record(s, a, d, "approve", expected_version, confirmed)
    log(s, a.person, "outbox.queued", "outbox", ob.id, draft_id=d.id, draft_version=expected_version,
        digest=confirmed, idempotency_key=key)
    return d


def discard(s: Session, actor, draft_id, *, expected_version, digest) -> MessageDraft:
    """The person discards the exact draft they read; it is final and nothing is queued."""
    a = Author(_human(s, actor))
    d, confirmed = _locked(s, a, draft_id, "discard", expected_version, digest)
    now = utcnow()
    d.status, d.decided_by_id, d.decided_at, d.updated_at = DISCARDED, a.person.id, now, now
    d.version += 1
    s.flush()
    _record(s, a, d, "discard", expected_version, confirmed)
    return d
