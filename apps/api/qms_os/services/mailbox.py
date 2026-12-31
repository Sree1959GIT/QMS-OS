"""Mailbox scopes and grant-governed mail reads (MVP-4 slice 2; ADR 0011 (b); R-127 A, R-142).

A mailbox scope is one person's mailbox, optionally only named folders. It is **active** only when both parties have
acted, and neither has withdrawn:
- an org admin granted it (the route's access level, ``deps.org_admin``, needs a fresh step-up; the org admin cannot
  grant a scope over their own mailbox, ``self``), naming the owner and the owner's own account address as the
  mailbox (``mailbox_not_owners`` otherwise);
- the mailbox owner opted in, signed in with a fresh step-up, to that exact scope (its content never changes after
  the grant);
- it has not been revoked by an org admin or withdrawn by the owner (both final; a new grant is a new row).

A mailbox is a synthetic address under ``.example``, or the one address the application was started for with
``QMS_LIVE_MAILBOX_FILE`` (R-170).

Who reads a mail original filed in a mailbox (``mailbox_messages``):
- the mailbox owner, through an active scope covering the message's folder, while the owner is an active person;
- an active agent assisting that owner (R-48), through the same scope, for an original classified at or below the
  agent's ceiling. An agent holds no scope of its own and never reads another person's scopes;
- nobody else: not an org admin, an auditor, Top Management, the MA or the person who stored it. Every other read is
  the same 404 as a scope or message that does not exist, with no subject, sender or snippet (R-44). A mail original
  filed in no mailbox is read by nobody.

The evidence routes serve a mail original only through ``can_read_original`` (R-141 kept the 404 until this slice).
There is no route or function that searches or lists across mailboxes: every mail read names one scope the reader
holds, or one original. A list is read a page at a time, newest first (R-172): the database applies the whole rule
(mailbox, folders, classification) before it cuts the page, so a page never gets shorter because of what is hidden.

Mail text never decides anything here (R-108, R-129): the decision reads only scope rows, the person and agent rows,
the filing row and the original's classification; the text is parsed only after the decision, to be returned as
data. Nothing here grants, approves, releases, signs or sends anything because of what a message says.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from ..auth.service import locked_person
from ..evidence.contract import HASH_RE, MAIL
from ..models import AgentProfile, EvidenceObject, MailboxMessage, MailboxScope, User
from ..timeutil import utcnow
from .access import LEVELS
from .common import AuditedRefusal, NotFound, RuleViolation, log

NOT_FOUND = "mailbox scope not found"
MESSAGE_NOT_FOUND = "message not found"
PAGE_SIZE = 20                       # messages or proposals on one page (R-172)
MAX_ID = 2**31 - 1                   # the largest id the database can hold (PostgreSQL INTEGER)
MAX_FOLDERS = 20
FOLDER_MAX = 100
_FOLDER_BAD = re.compile(r"[\x00-\x1f\x7f]")
_ADDRESS = re.compile(r"[a-z0-9._%+-]+@([a-z0-9-]+\.)+example")      # RFC 2606: synthetic mailboxes only (R-54)

STATES = ("awaiting_owner", "active", "revoked", "withdrawn")
REFUSAL_REASONS = ("self", "person_inactive", "mailbox_not_owners", "mailbox_owner_conflict", "already_scoped")


Reader = User | AgentProfile


# ---------- validation ----------

def _folder(value) -> str:
    if not isinstance(value, str) or not value or len(value) > FOLDER_MAX or value != value.strip() \
            or _FOLDER_BAD.search(value):
        raise RuleViolation(f"a folder name is 1 to {FOLDER_MAX} characters, without control characters or "
                            "leading or trailing spaces")
    return value


def _folders(value) -> str | None:
    """The canonical stored form: NULL for the whole mailbox, else a sorted JSON list of distinct folder names."""
    if value is None:
        return None
    if not isinstance(value, list) or not value or len(value) > MAX_FOLDERS:
        raise RuleViolation(f"folders is null (the whole mailbox) or a list of 1 to {MAX_FOLDERS} folder names")
    names = [_folder(v) for v in value]
    if len(set(names)) != len(names):
        raise RuleViolation("folder names must be distinct")
    return json.dumps(sorted(names), ensure_ascii=False, separators=(",", ":"))


def _mailbox(value, live_mailbox: str | None = None) -> str:
    if isinstance(value, str) and live_mailbox is not None and value.lower() == live_mailbox:
        return live_mailbox
    if not isinstance(value, str) or len(value) > 200 or not _ADDRESS.fullmatch(value.lower()):
        raise RuleViolation("mailbox_ref must be a synthetic address under a reserved .example domain")
    return value.lower()


# ---------- states and rows ----------

def state(scope: MailboxScope) -> str:
    if scope.revoked_at is not None:
        return "revoked"
    if scope.opted_out_at is not None:
        return "withdrawn"
    if scope.granted_by_id is not None and scope.opted_in_at is not None:
        return "active"
    return "awaiting_owner"


def is_active(s: Session, scope: MailboxScope) -> bool:
    """Both parties acted, neither withdrew, and the owner is an active person."""
    if state(scope) != "active":
        return False
    owner = s.get(User, scope.user_id)
    return owner is not None and owner.active


def folder_list(scope: MailboxScope) -> list[str] | None:
    return None if scope.folders is None else list(json.loads(scope.folders))


def covers(scope: MailboxScope, mailbox_ref: str, folder: str) -> bool:
    if scope.mailbox_ref != mailbox_ref:
        return False
    names = folder_list(scope)
    return names is None or folder in names


def scope_row(scope: MailboxScope) -> dict:
    """What an org admin and the owner see of a scope: never anything of a message."""
    return {"id": scope.id, "owner_id": scope.user_id, "mailbox_ref": scope.mailbox_ref,
            "folders": folder_list(scope), "state": state(scope), "granted_by_id": scope.granted_by_id,
            "granted_at": scope.created_at, "opted_in_at": scope.opted_in_at, "opted_out_at": scope.opted_out_at,
            "revoked_at": scope.revoked_at, "revoked_by_id": scope.revoked_by_id}


# ---------- org admin: grant and revoke ----------

def _refuse(status: int, message: str, actor: User, owner_id: int | None, reason: str) -> AuditedRefusal:
    assert reason in REFUSAL_REASONS, reason
    return AuditedRefusal(status, message, actor=actor, action="org.mailbox_scope.refused", entity="person",
                          entity_id=owner_id, reason=reason)


def list_scopes(s: Session) -> list[dict]:
    return [scope_row(m) for m in s.scalars(select(MailboxScope).order_by(MailboxScope.id))]


def grant(s: Session, actor: User, owner_id, mailbox_ref, folders, *, live_mailbox: str | None = None) -> MailboxScope:
    """An org admin's grant (step-up is the route's access level). It reads nothing until the owner opts in.
    ``live_mailbox`` is the one address outside ``.example`` that may be named (R-170)."""
    if not isinstance(owner_id, int) or isinstance(owner_id, bool) or s.get(User, owner_id) is None:
        raise RuleViolation("owner_id must name a person")
    ref = _mailbox(mailbox_ref, live_mailbox)
    stored_folders = _folders(folders)
    if owner_id == actor.id:
        raise _refuse(403, "an org admin cannot grant a scope over their own mailbox", actor, owner_id, "self")
    owner = locked_person(s, owner_id)          # two grants for one person run one after the other
    assert owner is not None
    if not owner.active:
        raise _refuse(422, "the person is inactive", actor, owner_id, "person_inactive")
    if ref != owner.email.lower():
        raise _refuse(422, "a mailbox scope covers only the owner's own mailbox", actor, owner_id,
                      "mailbox_not_owners")
    if s.scalar(select(MailboxScope.id).where(MailboxScope.mailbox_ref == ref,
                                              MailboxScope.user_id != owner.id)) is not None:
        raise _refuse(422, "this mailbox has been scoped for another person", actor, owner_id,
                      "mailbox_owner_conflict")
    if s.scalar(select(MailboxScope.id).where(MailboxScope.mailbox_ref == ref, MailboxScope.revoked_at.is_(None),
                                              MailboxScope.opted_out_at.is_(None))) is not None:
        raise _refuse(422, "the mailbox already has an open scope; revoke it first", actor, owner_id,
                      "already_scoped")
    scope = MailboxScope(user_id=owner.id, mailbox_ref=ref, folders=stored_folders, granted_by_id=actor.id)
    s.add(scope)
    s.flush()
    log(s, actor, "org.mailbox_scope.granted", "mailbox_scope", scope.id, owner_id=owner.id, mailbox_ref="set",
        folders=len(folder_list(scope) or []), whole_mailbox=scope.folders is None)
    return scope


def revoke(s: Session, actor: User, scope_id: int) -> MailboxScope:
    scope = s.get(MailboxScope, scope_id) if isinstance(scope_id, int) else None
    if scope is None:
        raise NotFound(NOT_FOUND)
    if scope.revoked_at is not None:
        raise RuleViolation("the scope is already revoked; revocation is final")
    scope.revoked_at, scope.revoked_by_id = utcnow(), actor.id
    log(s, actor, "org.mailbox_scope.revoked", "mailbox_scope", scope.id, owner_id=scope.user_id)
    return scope


# ---------- the owner: list, opt in, withdraw ----------

def own_scope(s: Session, user: User, scope_id: int) -> MailboxScope:
    """A scope of the caller's own mailbox, or the same 404 whether it is missing or another person's."""
    scope = s.get(MailboxScope, scope_id) if isinstance(scope_id, int) else None
    if scope is None or scope.user_id != user.id:
        raise NotFound(NOT_FOUND)
    return scope


def own_scopes(s: Session, user: User) -> list[dict]:
    return [scope_row(m) for m in s.scalars(select(MailboxScope).where(MailboxScope.user_id == user.id)
                                            .order_by(MailboxScope.id))]


def opt_in(s: Session, user: User, scope_id: int) -> MailboxScope:
    """The owner's consent to this exact scope (step-up is the route's access level)."""
    scope = own_scope(s, user, scope_id)
    current = state(scope)
    if current != "awaiting_owner" or scope.granted_by_id is None:
        raise RuleViolation(f"the scope cannot be opted into: it is {current}")
    scope.opted_in_at = utcnow()
    log(s, user, "mailbox_scope.opted_in", "mailbox_scope", scope.id)
    return scope


def opt_out(s: Session, user: User, scope_id: int) -> MailboxScope:
    """The owner withdraws (final). Narrowing access needs no step-up."""
    scope = own_scope(s, user, scope_id)
    if state(scope) in ("revoked", "withdrawn"):
        raise RuleViolation(f"the scope is already {state(scope)}")
    scope.opted_out_at = utcnow()
    log(s, user, "mailbox_scope.opted_out", "mailbox_scope", scope.id)
    return scope


# ---------- reads: the one rule ----------

@dataclass(frozen=True)
class _Reader:
    person_id: int
    ceiling: str | None              # None for the person themselves; the agent's ceiling otherwise


def _reader(s: Session, reader: Reader) -> _Reader | None:
    """Whose scopes the reader may use, or None if the reader may read no mail at all."""
    if isinstance(reader, AgentProfile):
        person = s.get(User, reader.person_id)
        if reader.revoked_at is not None or person is None or not person.active:
            return None
        return _Reader(person.id, reader.max_classification)
    if isinstance(reader, User):
        return _Reader(reader.id, None) if reader.active else None
    return None


def _active_scopes(s: Session, person_id: int) -> list[MailboxScope]:
    return [m for m in s.scalars(select(MailboxScope).where(MailboxScope.user_id == person_id)
                                 .order_by(MailboxScope.id)) if is_active(s, m)]


def _within(ceiling: str | None, classification: str) -> bool:
    return ceiling is None or LEVELS.index(classification) <= LEVELS.index(ceiling)


def readable_scope(s: Session, reader: Reader, scope_id: int) -> MailboxScope:
    """An active scope of the reader's own person (an agent: of the person it assists), or the same 404."""
    r = _reader(s, reader)
    scope = s.get(MailboxScope, scope_id) if isinstance(scope_id, int) else None
    if r is None or scope is None or scope.user_id != r.person_id or not is_active(s, scope):
        raise NotFound(NOT_FOUND)
    return scope


def covered(s: Session, reader: Reader, scope_id: int) -> Select[MailboxMessage, EvidenceObject]:
    """The query for every filed original that one active scope covers and the reader may read: the whole rule, decided
    by the database, so a caller can narrow, order and cut it but never widen it. Or the 404 of a missing scope."""
    scope = readable_scope(s, reader, scope_id)
    r = _reader(s, reader)
    assert r is not None
    query = (select(MailboxMessage, EvidenceObject)
             .join(EvidenceObject, EvidenceObject.sha256 == MailboxMessage.sha256)
             .where(MailboxMessage.mailbox_ref == scope.mailbox_ref, EvidenceObject.mime == MAIL))
    folders = folder_list(scope)
    if folders is not None:
        query = query.where(MailboxMessage.folder.in_(folders))
    if r.ceiling is not None:
        query = query.where(EvidenceObject.classification.in_([c for c in LEVELS if _within(r.ceiling, c)]))
    return query


def messages_in_scope(s: Session, reader: Reader, scope_id: int,
                      before: int | None = None) -> list[tuple[MailboxMessage, EvidenceObject]]:
    """The newest filings one active scope covers that the reader may read, only those with an id below ``before`` if
    it is given: one page and, if there are more, one further row that says so. Never across scopes."""
    query = covered(s, reader, scope_id)
    if before is not None:
        query = query.where(MailboxMessage.id < before)
    return [(m, obj) for m, obj in s.execute(query.order_by(MailboxMessage.id.desc()).limit(PAGE_SIZE + 1))]


def message_in_scope(s: Session, reader: Reader, scope_id: int, sha256: str) -> tuple[MailboxMessage, EvidenceObject]:
    """One message by its original (its first filing, if several are covered), looked up alone."""
    query = covered(s, reader, scope_id)
    found = s.execute(query.where(MailboxMessage.sha256 == sha256).order_by(MailboxMessage.id).limit(1)).first() \
        if HASH_RE.fullmatch(sha256) else None
    if found is None:
        raise NotFound(MESSAGE_NOT_FOUND)
    return found[0], found[1]


def can_read_original(s: Session, reader: Reader, sha256: str) -> bool:
    """Whether the reader may read this mail original: it is filed in a mailbox and folder that an active scope of
    the reader's own person covers (and, for an agent, within its ceiling). The only rule for mail originals on the
    evidence routes (R-127 A, R-142)."""
    r = _reader(s, reader)
    obj = s.get(EvidenceObject, sha256) if isinstance(sha256, str) else None
    if r is None or obj is None or obj.mime != MAIL or not _within(r.ceiling, obj.classification):
        return False
    filings = list(s.scalars(select(MailboxMessage).where(MailboxMessage.sha256 == sha256)))
    return any(covers(scope, f.mailbox_ref, f.folder) for scope in _active_scopes(s, r.person_id) for f in filings)


# ---------- filing (called by the mail sync of slice 3, services/mail_sync.py, and by tests) ----------

def file_message(s: Session, mailbox_ref: str, folder: str, sha256: str, *,
                 live_mailbox: str | None = None) -> tuple[MailboxMessage, bool]:
    """File a stored mail original in one folder of one mailbox; returns (row, newly filed). Idempotent. Filing reads
    no scope and grants nothing; there is no route for it."""
    ref, name = _mailbox(mailbox_ref, live_mailbox), _folder(folder)
    obj = s.get(EvidenceObject, sha256) if isinstance(sha256, str) else None
    if obj is None or obj.mime != MAIL:
        raise RuleViolation("only a stored message/rfc822 original can be filed in a mailbox")
    existing = s.scalar(select(MailboxMessage).where(MailboxMessage.mailbox_ref == ref,
                                                     MailboxMessage.folder == name,
                                                     MailboxMessage.sha256 == sha256))
    if existing is not None:
        return existing, False
    row = MailboxMessage(mailbox_ref=ref, folder=name, sha256=sha256)
    s.add(row)
    s.flush()
    log(s, None, "mailbox.message_filed", "mailbox_message", row.id, sha256=sha256)
    return row, True
