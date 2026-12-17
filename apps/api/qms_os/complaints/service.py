"""Complaint and CAPA records and their transitions (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146). Mode ``test``;
synthetic people and records only; roles are candidates until R-4 (as D-04 and D-15).

**Who may write.** Only a signed-in person (``Session.info["actor_kind"] == "human"``; the routes take
``step_up_user``, so agents and channel principals never reach this module, and the check here is the second line).
No agent, channel, mail, router or voice path imports this module (``tests/test_complaints.py``).

**A transition** (``transition``) is one action of ``states.ACTIONS`` on one record. The caller sends the record's
``expected_version`` and the ``digest`` of the record they read at that version; then, in this order: the record is
locked and read (one the caller may not read is the 404 of a missing one); a different version is ``stale_version``
(409); a different digest is ``digest_mismatch`` (409); an action the state does not allow is ``wrong_state`` (409),
or ``not_verified`` (409) for ``close`` from any state but ``independently_verified``; then the authority:

- ``triage`` (names the owner) and ``raise_capa`` (a complaint only): ``MA``;
- ``propose`` (proposal text and a due date), ``check_evidence``, ``submit``, ``execute``, and ``rework`` from
  ``rejected``: the record's owner;
- ``approve`` and ``reject``: ``MA``, not the owner (``self``); approving also refuses a person with a delegation row
  (``delegation``), as every MVP-2 approval does;
- ``verify``, and ``rework`` from ``executed`` (verification found the action not effective): an independent verifier,
  ``MA`` or a trained auditor, who is neither the owner nor the approver (``self``);
- ``close``: ``MA``, not the owner (``self``); a complaint also needs every CAPA it raised closed (``capa_open``);
- ``block`` and ``unblock``: the owner or ``MA``.

Anyone else is ``not_qualified`` (403). Every refusal rolls back and is audited as ``complaint.transition_refused``
or ``capa.transition_refused`` with its reason and the action attempted; the reason is in the response body. Then the
payload is checked (422), the record changes, its version rises by one, and one ``work_item_transitions`` row records
the actor, the authority, the time, the expected and new versions, the digest confirmed, the exact payload and its
digest, and the digest of the record it left; the audit trail gets the action with the versions and digests and never
the payload's text.

**Reads** (R-44): ``MA`` and ``MD``; the person who registered or raised the record; its owner; anyone who made one of
its transitions; and, while it is ``executed``, any qualified verifier (so that one can be found). Anyone else gets
the 404 of a missing record. Evidence links show kind, id and SHA-256 only: reading the evidence still goes through its
own rule.

**From mail (MVP-4 slice 11; R-151).** ``register`` also takes the mail proposal a person accepted into the complaint
(``journey.py`` only; no route passes it): it is kept as the complaint's source and is part of the registration's
payload and of the record's digest. A complaint without one has the record it had before.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..documents import service as D
from ..models import (
    AgentChannelEvent,
    Capa,
    Complaint,
    ComplaintEvidence,
    ComplaintMailSource,
    Document,
    DocumentRevision,
    MailboxMessage,
    User,
    VoiceEvent,
    WorkItemTransition,
)
from ..rules.findings import Role
from ..services import access as ACC
from ..services import mailbox as MB
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps
from . import states as ST

RECORD_SCHEMA = "work-item-record/1"
PAYLOAD_SCHEMA = "work-item-transition/1"
EVIDENCE_KINDS = ("mail_message", "channel_event", "voice_event", "document_revision")
MAX_EVIDENCE = 10
EVIDENCE_REFUSED = "each evidence link must name evidence you can read"
SUMMARY_LIMIT, DETAIL_LIMIT, PROPOSAL_LIMIT, NOTE_LIMIT = 300, 4000, 4000, 1000

# action -> {field: required}; nothing else is accepted
FIELDS: dict[str, dict[str, bool]] = {
    "triage": {"owner_id": True, "note": False},
    "propose": {"proposal": True, "due_date": True},
    "check_evidence": {"note": False},
    "submit": {"note": False},
    "approve": {"note": False},
    "reject": {"note": True},
    "rework": {"note": True},
    "execute": {"note": True},
    "verify": {"note": True},
    "close": {"note": False},
    "block": {"note": True},
    "unblock": {"note": False},
    "raise_capa": {"summary": True, "detail": True},
}
assert set(FIELDS) == set(ST.ACTIONS)


@dataclass(frozen=True)
class Kind:
    name: str
    model: type[Complaint] | type[Capa]
    not_found: str
    actions: tuple[str, ...]


COMPLAINT = Kind("complaint", Complaint, "complaint not found", ST.COMPLAINT_ACTIONS)
CAPA = Kind("capa", Capa, "CAPA not found", ST.CAPA_ACTIONS)
KINDS = {k.name: k for k in (COMPLAINT, CAPA)}


# ---------- people ----------

def _human(s: Session, actor) -> User:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active:
        raise Forbidden("only a signed-in person may change a complaint or a CAPA; agents and channels cannot")
    return actor


def _is_ma(u: User) -> bool:
    return u.active and u.role == Role.MA.value


def is_qualified_verifier(u: User) -> bool:
    """A candidate independent verifier (until R-4): ``MA`` or a trained auditor."""
    return u.active and (u.role == Role.MA.value or bool(u.trained_auditor))


# ---------- reads ----------

def _acted(s: Session, kind: str, item_id: int, user_id: int) -> bool:
    return s.scalar(select(WorkItemTransition.id).where(WorkItemTransition.item_kind == kind,
                                                        WorkItemTransition.item_id == item_id,
                                                        WorkItemTransition.actor_id == user_id).limit(1)) is not None


def can_read(s: Session, user: User, kind: str, item) -> bool:
    if not user.active:
        return False
    if user.role in (Role.MA.value, Role.MD.value) or user.id in (item.created_by_id, item.owner_id):
        return True
    if item.status == ST.EXECUTED and is_qualified_verifier(user):
        return True
    return _acted(s, kind, item.id, user.id)


def require(s: Session, user: User, kind: str, item_id: int):
    k = KINDS[kind]
    item = s.get(k.model, item_id) if isinstance(item_id, int) else None
    if item is None or not can_read(s, user, kind, item):
        raise NotFound(k.not_found)
    return item


def readable(s: Session, user: User, kind: str) -> list[Complaint | Capa]:
    """The list read: every record passing the single read's own check, by id; the others left out, no count."""
    k = KINDS[kind]
    items: list[Complaint | Capa] = list(s.scalars(select(k.model).order_by(k.model.id)))
    return [i for i in items if can_read(s, user, kind, i)]


def evidence_links(s: Session, c: Complaint) -> list[dict]:
    rows = s.scalars(select(ComplaintEvidence).where(ComplaintEvidence.complaint_id == c.id))
    return sorted(({"kind": e.kind, "ref_id": e.ref_id, "sha256": e.sha256} for e in rows),
                  key=lambda e: (e["kind"], e["ref_id"]))


def mail_source(s: Session, c: Complaint) -> int | None:
    """The mail proposal this complaint was accepted from, if any."""
    return s.scalar(select(ComplaintMailSource.proposal_id).where(ComplaintMailSource.complaint_id == c.id))


def capas_of(s: Session, c: Complaint) -> list[Capa]:
    return list(s.scalars(select(Capa).where(Capa.complaint_id == c.id).order_by(Capa.id)))


def _content(s: Session, kind: str, item) -> dict:
    content = {"schema": RECORD_SCHEMA, "machine": ST.MACHINE, "kind": kind, "id": item.id,
               "version": item.version, "status": item.status, "summary": item.summary, "detail": item.detail,
               "owner_id": item.owner_id, "proposal": item.proposal,
               "due_date": item.due_date.isoformat() if item.due_date else None, "blocked_from": item.blocked_from,
               "approved_by_id": item.approved_by_id, "verified_by_id": item.verified_by_id,
               "closed_by_id": item.closed_by_id, "created_by_id": item.created_by_id}
    if kind == COMPLAINT.name:
        content["evidence"] = evidence_links(s, item)
        content["capa_ids"] = [c.id for c in capas_of(s, item)]
        source = mail_source(s, item)
        if source is not None:                           # absent otherwise: the other records keep their digests
            content["mail_proposal_id"] = source
    else:
        content["complaint_id"] = item.complaint_id
    return content


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record_digest(s: Session, kind: str, item) -> str:
    """SHA-256 of the record's canonical JSON at its current version (sorted keys, NFC, as R-59)."""
    return _sha(dumps(_normalise(_content(s, kind, item))))


def row(s: Session, kind: str, item, today: date) -> dict:
    out = {**{k: v for k, v in _content(s, kind, item).items() if k not in ("schema", "due_date")},
           "due_date": item.due_date, "digest": record_digest(s, kind, item),
           "overdue": ST.is_overdue(item.status, item.due_date, today),
           "created_at": item.created_at, "updated_at": item.updated_at}
    if kind == COMPLAINT.name:
        out.setdefault("mail_proposal_id", None)
    return out


def transition_row(t: WorkItemTransition) -> dict:
    return {"id": t.id, "item_kind": t.item_kind, "item_id": t.item_id, "action": t.action,
            "from_status": t.from_status, "to_status": t.to_status, "expected_version": t.expected_version,
            "version": t.version, "actor_id": t.actor_id, "authority": t.authority, "machine": t.machine,
            "confirmed_digest": t.confirmed_digest, "payload": json.loads(t.payload_json),
            "payload_digest": t.payload_digest, "result_digest": t.result_digest, "at": t.at}


def transitions_of(s: Session, kind: str, item) -> list[WorkItemTransition]:
    return list(s.scalars(select(WorkItemTransition).where(WorkItemTransition.item_kind == kind,
                                                           WorkItemTransition.item_id == item.id)
                          .order_by(WorkItemTransition.version)))


# ---------- payload checks ----------

def _text(value, name: str, limit: int) -> str:
    v = value.strip() if isinstance(value, str) else ""
    if not v or len(v) > limit:
        raise RuleViolation(f"{name} must be 1 to {limit} characters")
    return v


def _fields(action: str, given: dict) -> dict:
    spec = FIELDS[action]
    extra = sorted(set(given) - set(spec))
    if extra:
        raise RuleViolation(f"{action} takes no field {', '.join(extra)}")
    missing = sorted(f for f, required in spec.items() if required and given.get(f) is None)
    if missing:
        raise RuleViolation(f"{action} needs {', '.join(missing)}")
    return {f: v for f, v in given.items() if v is not None}


def _owner(s: Session, value) -> User:
    u = s.get(User, value) if type(value) is int else None
    if u is None or not u.active:
        raise RuleViolation("owner_id must name an active person")
    return u


def _evidence_link(s: Session, actor: User, link) -> tuple[str, int, str]:
    if not isinstance(link, dict) or set(link) != {"kind", "ref_id"} or link["kind"] not in EVIDENCE_KINDS \
            or type(link["ref_id"]) is not int:
        raise RuleViolation(f"each evidence link must be a kind ({', '.join(EVIDENCE_KINDS)}) and a ref_id")
    kind, ref = link["kind"], link["ref_id"]
    sha = None
    if kind == "mail_message":
        m = s.get(MailboxMessage, ref)
        if m is not None and MB.can_read_original(s, actor, m.sha256):
            sha = m.sha256
    elif kind == "channel_event":
        ev = s.get(AgentChannelEvent, ref)
        if ev is not None and ev.person_id == actor.id:
            sha = ev.request_sha256
    elif kind == "voice_event":
        vev = s.get(VoiceEvent, ref)
        if vev is not None and vev.person_id == actor.id:
            sha = vev.audio_sha256
    else:
        r = s.get(DocumentRevision, ref)
        doc = s.get(Document, r.document_id) if r is not None else None
        if r is not None and doc is not None and D.can_read_revision(s, actor, ACC.effective_access(s, actor), doc, r):
            sha = r.evidence_sha256
    if sha is None:                                   # missing and unreadable are the same refusal (R-44)
        raise RuleViolation(EVIDENCE_REFUSED)
    return kind, ref, sha


# ---------- writes ----------

def _payload(kind: str, item_id: int, action: str, expected_version: int, fields: dict) -> tuple[str, str]:
    body = {"schema": PAYLOAD_SCHEMA, "kind": kind, "id": item_id, "action": action,
            "expected_version": expected_version,
            "fields": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in fields.items()}}
    text = dumps(_normalise(body))
    return text, _sha(text)


def _record(s: Session, actor: User, kind: str, item, *, action: str, from_status: str | None, expected_version: int,
            authority: str, confirmed: str | None, fields: dict) -> WorkItemTransition:
    payload_json, payload_digest = _payload(kind, item.id, action, expected_version, fields)
    result = record_digest(s, kind, item)
    t = WorkItemTransition(item_kind=kind, item_id=item.id, action=action, from_status=from_status,
                           to_status=item.status, expected_version=expected_version, version=item.version,
                           actor_id=actor.id, authority=authority, machine=ST.MACHINE, confirmed_digest=confirmed,
                           payload_json=payload_json, payload_digest=payload_digest, result_digest=result)
    s.add(t)
    s.flush()
    log(s, actor, f"{kind}.{action}", kind, item.id, from_status=from_status, to_status=item.status,
        expected_version=expected_version, version=item.version, authority=authority,
        confirmed_digest=confirmed, payload_digest=payload_digest, result_digest=result)
    return t


def register(s: Session, actor: User, *, summary, detail, evidence, mail_proposal_id: int | None = None) -> Complaint:
    """A signed-in person registers a complaint with 1 to 10 links to evidence they can read; it starts ``detected``
    at version 1."""
    actor = _human(s, actor)
    text_summary, text_detail = _text(summary, "summary", SUMMARY_LIMIT), _text(detail, "detail", DETAIL_LIMIT)
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= MAX_EVIDENCE:
        raise RuleViolation(f"evidence must be a list of 1 to {MAX_EVIDENCE} links")
    links = sorted({_evidence_link(s, actor, link) for link in evidence})
    if len(links) != len(evidence):
        raise RuleViolation("each evidence link may be given once")
    c = Complaint(version=1, status=ST.DETECTED, summary=text_summary, detail=text_detail, created_by_id=actor.id)
    s.add(c)
    s.flush()
    for kind, ref, sha in links:
        s.add(ComplaintEvidence(complaint_id=c.id, kind=kind, ref_id=ref, sha256=sha))
    if mail_proposal_id is not None:
        s.add(ComplaintMailSource(complaint_id=c.id, proposal_id=mail_proposal_id))
    s.flush()
    _record(s, actor, COMPLAINT.name, c, action="register", from_status=None, expected_version=0,
            authority="registrant", confirmed=None,
            fields={"summary": text_summary, "detail": text_detail,
                    "evidence": [{"kind": k, "ref_id": r} for k, r, _ in links],
                    **({} if mail_proposal_id is None else {"mail_proposal_id": mail_proposal_id})})
    return c


def _refuse(status: int, message: str, actor: User, kind: str, item_id: int, action: str,
            reason: str) -> AuditedRefusal:
    r = AuditedRefusal(status, message, actor=actor, action=f"{kind}.transition_refused", entity=kind,
                       entity_id=item_id, reason=reason, public_reason=True)
    r.detail["attempted"] = action
    return r


def _authorise(s: Session, actor: User, kind: str, item, action: str) -> str:
    """The authority ``actor`` takes ``action`` on, or an audited refusal."""
    def no(status: int, message: str, reason: str):
        return _refuse(status, message, actor, kind, item.id, action, reason)

    owner = item.owner_id
    if action in ("triage", "raise_capa"):
        if not _is_ma(actor):
            raise no(403, f"only the quality representative (MA) may {action.replace('_', ' ')}", "not_qualified")
        return "MA"
    if action in ("propose", "check_evidence", "submit", "execute") or (action == "rework"
                                                                         and item.status == ST.REJECTED):
        if owner is None or actor.id != owner:
            raise no(403, f"only the record's owner may {action.replace('_', ' ')}", "not_qualified")
        return "owner"
    if action in ("approve", "reject"):
        if not _is_ma(actor):
            raise no(403, f"only the quality representative (MA) may {action}", "not_qualified")
        if actor.id == owner:
            raise no(403, f"the owner cannot {action} their own record", "self")
        if action == "approve" and D.has_delegation(s, actor.id):
            raise no(403, "a person with a delegation cannot approve", "delegation")
        return "MA"
    if action in ("verify", "rework"):                                   # rework here: from executed
        if not is_qualified_verifier(actor):
            raise no(403, "only an independent verifier (MA or a trained auditor) may do this", "not_qualified")
        if actor.id == owner:
            raise no(403, "the owner cannot verify their own action", "self")
        if actor.id == item.approved_by_id:
            raise no(403, "the approver cannot verify the action they approved", "self")
        return "verifier"
    if action == "close":
        if not _is_ma(actor):
            raise no(403, "only the quality representative (MA) may close", "not_qualified")
        if actor.id == owner:
            raise no(403, "the owner cannot close their own record", "self")
        return "MA"
    if action in ("block", "unblock"):
        if owner is not None and actor.id == owner:
            return "owner"
        if _is_ma(actor):
            return "MA"
        raise no(403, f"only the owner or the quality representative (MA) may {action}", "not_qualified")
    raise AssertionError(action)


def transition(s: Session, actor: User, kind: str, item_id: int, action: str, *, expected_version, digest,
               today: date, fields: dict | None = None):
    """One human transition (see the module docstring). Returns the record."""
    actor = _human(s, actor)
    k = KINDS[kind]
    if action not in k.actions:
        raise RuleViolation(f"{action} is not an action on a {kind}")
    item: Complaint | Capa | None = None
    if isinstance(item_id, int):
        item = (s.get(Complaint, item_id, with_for_update=True, populate_existing=True) if k is COMPLAINT
                else s.get(Capa, item_id, with_for_update=True, populate_existing=True))
    if item is None or not can_read(s, actor, kind, item):
        raise NotFound(k.not_found)
    if type(expected_version) is not int or expected_version != item.version:
        raise _refuse(409, "the record has changed since it was read; read it again", actor, kind, item.id, action,
                      "stale_version")
    confirmed = record_digest(s, kind, item)
    if digest != confirmed:
        raise _refuse(409, "the digest does not match the record at this version", actor, kind, item.id, action,
                      "digest_mismatch")
    if not ST.may_start(action, item.status):
        if action == "close":
            raise _refuse(409, "a record closes only after independent verification", actor, kind, item.id, action,
                          "not_verified")
        raise _refuse(409, f"{action} is not possible from {item.status}", actor, kind, item.id, action,
                      "wrong_state")
    authority = _authorise(s, actor, kind, item, action)
    if action == "close" and isinstance(item, Complaint) and any(c.status != ST.CLOSED for c in capas_of(s, item)):
        raise _refuse(409, "a complaint closes only when every CAPA it raised is closed", actor, kind, item.id,
                      action, "capa_open")
    given = _fields(action, dict(fields or {}))
    if "note" in given:
        given["note"] = _text(given["note"], "note", NOTE_LIMIT)
    from_status = item.status
    to = ST.target(action, from_status, item.blocked_from)
    capa = None
    if action == "triage":
        given["owner_id"] = _owner(s, given["owner_id"]).id
        item.owner_id = given["owner_id"]
    elif action == "propose":
        given["proposal"] = _text(given["proposal"], "proposal", PROPOSAL_LIMIT)
        if not isinstance(given["due_date"], date) or given["due_date"] <= today:
            raise RuleViolation("due_date must be a date after today")
        item.proposal, item.due_date = given["proposal"], given["due_date"]
        item.approved_by_id = item.verified_by_id = None                 # a new proposal needs a new approval
    elif action == "approve":
        item.approved_by_id = actor.id
    elif action == "verify":
        item.verified_by_id = actor.id
    elif action == "close":
        item.closed_by_id = actor.id
    elif action == "raise_capa":
        given["summary"] = _text(given["summary"], "summary", SUMMARY_LIMIT)
        given["detail"] = _text(given["detail"], "detail", DETAIL_LIMIT)
        capa = Capa(complaint_id=item.id, version=1, status=ST.DETECTED, summary=given["summary"],
                    detail=given["detail"], created_by_id=actor.id)
        s.add(capa)
        s.flush()
        _record(s, actor, CAPA.name, capa, action="raise", from_status=None, expected_version=0, authority="MA",
                confirmed=None, fields={"complaint_id": item.id, "summary": capa.summary, "detail": capa.detail})
    item.blocked_from = from_status if action == "block" else (None if action == "unblock" else item.blocked_from)
    item.status = to
    item.version += 1
    item.updated_at = utcnow()
    s.flush()
    _record(s, actor, kind, item, action=action, from_status=from_status, expected_version=expected_version,
            authority=authority, confirmed=confirmed, fields=given)
    return item
