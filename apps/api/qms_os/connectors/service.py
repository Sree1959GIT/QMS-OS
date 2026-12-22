"""Two-person approval of a connector's exact configuration (MVP-4 slice 13; ADR 0011 (e); R-130 A, R-153). Mode
``test``; synthetic only.

**What is approved.** One version of the configuration of one connector: the provider, the mode, the mailbox, the
scopes, the egress hosts and the name of the secret, never its value. The only connector is ``mail``; its only
provider is the synthetic ``sim-mail``, its only mode ``test``, its mailbox and hosts are under a reserved ``.example``
domain and its only scope is the read-only one. The **digest** is the SHA-256 of the canonical JSON (sorted keys, NFC,
as R-59) of the connector, the version and every one of those fields; any change gives another digest.

**Who decides.** One account admin proposes a version; a different account admin approves its exact digest. Each needs
a fresh step-up: the routes take ``account_admin``, and ``_admin`` here is the second line. Any one account admin, the
proposer or the approver included, revokes an approval; that is final.

**A change is a new version, never an edit.** Nothing here writes to a version's configuration after it is proposed.
An approval holds for its own digest until a later version is approved, which supersedes it in the same transaction,
or it is revoked. Only the latest version may be approved. At most one version of a connector is ``approved``
(partial unique index).

**Refusals.** ``propose`` checks ``stale_version`` (409: another version was proposed since the caller read them) and
then the fields (422). ``approve`` locks the connector's versions and checks, in this order: the version exists (404),
``self`` (403), ``digest_mismatch`` (409), ``wrong_state`` (409) and ``stale_version`` (409). ``revoke`` checks the
version (404) and ``wrong_state`` (409). A refusal with a reason rolls back and is audited as
``connector_version.refused``. **No refusal repeats a submitted value**, in the response, the log or the audit trail:
the messages below are fixed texts, so a secret typed into the wrong field is not kept anywhere.

**It activates nothing.** No module but ``api/connector_routes.py`` imports this one, and this one opens no connection,
looks up no host and reads no secret (``tests/test_connectors.py``). An approval has no time limit: slice 14 must
decide one before any live use (R-153).
"""
from __future__ import annotations

import hashlib
import json
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.service import ACCOUNT_ADMIN
from ..mail.provider import MAIL_READ, SIMULATED_MAIL_ID
from ..models import ConnectorVersion, User
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps

RECORD_SCHEMA = "connector-config/1"
ENTITY = "connector_version"
MAIL = "mail"
CONNECTORS = (MAIL,)
MODE = "test"
PROPOSED, APPROVED, SUPERSEDED, REVOKED = "proposed", "approved", "superseded", "revoked"
FIELDS = frozenset({"provider", "mode", "mailbox", "scopes", "egress_hosts", "secret_ref"})
MAX_HOSTS, HOST_LIMIT, MAILBOX_LIMIT = 5, 253, 200
NOT_FOUND = "connector version not found"

_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+example"          # RFC 2606: synthetic only (as R-142)
HOST_RE = re.compile(_DOMAIN)                              # so no wildcard, IP address, URL, port or trailing dot
MAILBOX_RE = re.compile(r"[a-z0-9._%+-]{1,64}@" + _DOMAIN)
# one to three words of lower-case letters, then the fixed ending: a pasted key, token or passphrase does not fit
SECRET_REF_RE = re.compile(r"(?:[a-z]{2,12}-){1,3}secret")


# ---------- the configuration ----------

def _configuration(value) -> dict:
    """The canonical configuration, or a refusal that names the rule and never the value (nor an unknown key)."""
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise RuleViolation("configuration must have exactly these fields: " + ", ".join(sorted(FIELDS)))
    if value["provider"] != SIMULATED_MAIL_ID:
        raise RuleViolation(f"provider must be {SIMULATED_MAIL_ID}, the only mail connector (synthetic)")
    if value["mode"] != MODE:
        raise RuleViolation(f"mode must be {MODE}")
    mailbox = value["mailbox"]
    if not isinstance(mailbox, str) or len(mailbox) > MAILBOX_LIMIT or not MAILBOX_RE.fullmatch(mailbox):
        raise RuleViolation("mailbox must be one plain lower-case address under a reserved .example domain")
    if value["scopes"] != [MAIL_READ]:
        raise RuleViolation(f"scopes must be exactly [{MAIL_READ}], the read-only scope")
    hosts = value["egress_hosts"]
    if not isinstance(hosts, list) or not 1 <= len(hosts) <= MAX_HOSTS:
        raise RuleViolation(f"egress_hosts must be a list of 1 to {MAX_HOSTS} host names")
    if any(not isinstance(h, str) or len(h) > HOST_LIMIT or not HOST_RE.fullmatch(h) for h in hosts):
        raise RuleViolation("each egress host must be one exact lower-case host name under a reserved .example domain: "
                            "no wildcard, IP address, URL or port")
    if len(set(hosts)) != len(hosts):
        raise RuleViolation("each egress host may be given once")
    ref = value["secret_ref"]
    if not isinstance(ref, str) or not SECRET_REF_RE.fullmatch(ref):
        raise RuleViolation("secret_ref must be the secret's short name, never its value: one to three words of 2 to "
                            "12 lower-case letters joined by hyphens, then -secret")
    return {"provider": SIMULATED_MAIL_ID, "mode": MODE, "mailbox": mailbox, "scopes": [MAIL_READ],
            "egress_hosts": sorted(hosts), "secret_ref": ref}


def _digest(connector: str, version: int, configuration: dict) -> str:
    content = {"schema": RECORD_SCHEMA, "connector": connector, "version": version, "configuration": configuration}
    return hashlib.sha256(dumps(_normalise(content)).encode("utf-8")).hexdigest()


def digest(v: ConnectorVersion) -> str:
    """Computed from the stored configuration, never read from the ``digest`` column."""
    return _digest(v.connector, v.version, json.loads(v.config_json))


# ---------- reads ----------

def _known(connector: str) -> str:
    if connector not in CONNECTORS:
        raise NotFound("connector not found")
    return connector


def versions(s: Session, connector: str, *, lock: bool = False) -> list[ConnectorVersion]:
    q = select(ConnectorVersion).where(ConnectorVersion.connector == _known(connector)).order_by(ConnectorVersion.id)
    if lock:                       # every writer locks the connector's versions in the same order
        q = q.with_for_update().execution_options(populate_existing=True)
    return list(s.scalars(q))


def row(v: ConnectorVersion) -> dict:
    return {"id": v.id, "connector": v.connector, "version": v.version, "status": v.status,
            "configuration": json.loads(v.config_json), "digest": digest(v), "integration_mode": MODE,
            "proposed_by_id": v.proposed_by_id, "proposed_at": v.proposed_at, "approved_by_id": v.approved_by_id,
            "approved_at": v.approved_at, "ended_by_id": v.ended_by_id, "ended_at": v.ended_at}


def overview(s: Session, connector: str) -> dict:
    found = versions(s, connector)
    return {"connector": connector, "latest_version": found[-1].version if found else 0,
            "approved_version": next((v.version for v in found if v.status == APPROVED), None),
            "versions": [row(v) for v in found]}


def is_approved(s: Session, connector: str, given_digest: str) -> bool:
    """Whether this exact digest is the connector's approved one now. Nothing in the application calls it yet."""
    v = s.scalar(select(ConnectorVersion).where(ConnectorVersion.connector == _known(connector),
                                                ConnectorVersion.status == APPROVED))
    return v is not None and v.digest == given_digest == digest(v)


# ---------- writes ----------

def _admin(s: Session, actor) -> User:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active \
            or actor.platform_role != ACCOUNT_ADMIN:
        raise Forbidden("only a signed-in account admin may propose, approve or revoke a connector configuration")
    return actor


def _refuse(status: int, message: str, admin: User, entity_id: int | None, attempted: str,
            reason: str) -> AuditedRefusal:
    r = AuditedRefusal(status, message, actor=admin, action=f"{ENTITY}.refused", entity=ENTITY, entity_id=entity_id,
                       reason=reason, public_reason=True)
    r.detail["attempted"] = attempted
    return r


def propose(s: Session, actor, connector: str, *, expected_version, configuration) -> ConnectorVersion:
    """A new version of the configuration, after ``expected_version`` (0 for the first). It ends no approval."""
    admin = _admin(s, actor)
    found = versions(s, connector, lock=True)
    latest = found[-1] if found else None
    current = latest.version if latest else 0
    stale = _refuse(409, "another version was proposed since you read them: read them again", admin,
                    latest.id if latest else None, "propose", "stale_version")
    if type(expected_version) is not int or expected_version != current:
        raise stale
    config = _configuration(configuration)
    v = ConnectorVersion(connector=connector, version=current + 1, config_json=dumps(config),
                         digest=_digest(connector, current + 1, config), status=PROPOSED, proposed_by_id=admin.id,
                         proposed_at=utcnow())
    s.add(v)
    try:
        s.flush()
    except IntegrityError:         # a concurrent first proposal took this version number: there was no row to lock
        raise stale from None      # the request rolls back, as for every refusal
    log(s, admin, f"{ENTITY}.proposed", ENTITY, v.id, connector=connector, version=v.version, digest=v.digest)
    return v


def _one(found: list[ConnectorVersion], version: int) -> ConnectorVersion:
    v = next((v for v in found if v.version == version), None)
    if v is None:
        raise NotFound(NOT_FOUND)
    return v


def approve(s: Session, actor, connector: str, version: int, *, digest: str) -> ConnectorVersion:
    """A different account admin approves the exact digest; the earlier approval, if any, is superseded with it."""
    admin = _admin(s, actor)
    v = _one(versions(s, connector, lock=True), version)
    if admin.id == v.proposed_by_id:
        raise _refuse(403, "a configuration must be approved by a different account admin than the one who proposed it",
                      admin, v.id, "approve", "self")
    if not digest == v.digest == _digest(v.connector, v.version, json.loads(v.config_json)):
        raise _refuse(409, "this is not the digest of that version: read it again and review the exact configuration",
                      admin, v.id, "approve", "digest_mismatch")
    if v.status != PROPOSED:
        raise _refuse(409, f"this version is {v.status}", admin, v.id, "approve", "wrong_state")
    found = versions(s, connector, lock=True)      # read again under the lock: a version may have been added meanwhile
    if v.version != found[-1].version:
        raise _refuse(409, "a later version was proposed: only the latest version may be approved", admin, v.id,
                      "approve", "stale_version")
    now = utcnow()
    earlier = next((e for e in found if e.status == APPROVED), None)
    if earlier is not None:
        earlier.status, earlier.ended_by_id, earlier.ended_at = SUPERSEDED, admin.id, now
        s.flush()                                  # before the new approval: the index allows one approved version
        log(s, admin, f"{ENTITY}.superseded", ENTITY, earlier.id, connector=connector, version=earlier.version,
            digest=earlier.digest, by_version=v.version)
    v.status, v.approved_by_id, v.approved_at = APPROVED, admin.id, now
    s.flush()
    log(s, admin, f"{ENTITY}.approved", ENTITY, v.id, connector=connector, version=v.version, digest=v.digest,
        supersedes=earlier.version if earlier is not None else None)
    return v


def revoke(s: Session, actor, connector: str, version: int) -> ConnectorVersion:
    """Any one account admin ends the approval; it is final, and only a new version can be approved after it."""
    admin = _admin(s, actor)
    v = _one(versions(s, connector, lock=True), version)
    if v.status != APPROVED:
        raise _refuse(409, f"this version is {v.status}: only an approved version can be revoked", admin, v.id,
                      "revoke", "wrong_state")
    v.status, v.ended_by_id, v.ended_at = REVOKED, admin.id, utcnow()
    s.flush()
    log(s, admin, f"{ENTITY}.revoked", ENTITY, v.id, connector=connector, version=v.version, digest=v.digest)
    return v
