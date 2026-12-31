"""Approval of a connector's exact configuration, up the reporting line (MVP-4 slices 13 and 14a; ADR 0011 (e), ADR 0012
(2) and (3); R-153, R-155, R-156, R-160, R-168). Mode ``test``; synthetic only, but for one address (below).

**What is approved.** One version of the configuration of one connector. ``mail``: the provider, the mode, the mailbox,
the scopes, the egress hosts and the name of the secret, never its value. Its provider is the synthetic ``sim-mail`` or
``gmail`` (R-157, R-161: against a local fake), its only mode ``test``, its mailbox and hosts are under a reserved
``.example`` domain and its only scope is the provider's read-only one. ``model`` (R-168): the local AI models that may
be used, each with its digest and data class (``model.py``). **The one exception** (R-170): when the application was
started with ``QMS_LIVE_MAILBOX_FILE``, a ``mail`` configuration may name mode ``live``, and then only ``gmail``, that
one address and exactly the hosts of the live adapter. No configuration mixes the two. The **digest** is the SHA-256 of
the canonical JSON (sorted keys, NFC, as R-59) of the connector, the version and every field; any change gives another
digest. Everything below is the same for both, and an approval of one is none of the other.

**Who decides.** The IT admin, an account admin who holds a position that may propose technical connections, proposes a
version. The positions above that may approve them are its route, nearest first, fixed with their limits, the working
week, the holidays and the time zone of that moment. The holder or a deputy of the position whose turn it is approves
the exact digest or rejects it with a reason (final). Nobody approves their own proposal or that of somebody they are
under, and the Quality Manager does neither. ``authority.py`` says whose turn it is and what time and lost rights have
done; nothing is ever approved by time. The approver needs no admin permission.

**After the approval.** An account admin who may propose activates it, before its use limit. If the approver loses the
right, the connector is paused until the holder of the approving position approves the same digest again (``resume``);
the holder may also confirm a deputy's approval before that term ends. Any account admin, or the holder of the approving
position, revokes it; that is final. Every action needs a fresh step-up, asked for by the routes.

**A change is a new version, never an edit.** Nothing here writes to a version's configuration after it is proposed. A
new proposal ends the one still waiting. An approval holds for its own digest until a later version is approved, which
supersedes it in the same transaction, or it ends. At most one version of a connector is ``approved`` (partial unique
index). A version approved under the rule of slice 13 is history: it has no route and is never usable (OC-6 A).

**Refusals.** A refusal with a reason rolls back and is audited as ``connector_version.refused``. A person who is
neither an account admin nor in a position of the version's route gets the 404 of a missing one. **No refusal repeats a
submitted value**, in the response, the log or the audit trail: the messages below are fixed texts, so a secret typed
into the wrong field is not kept anywhere.

**It connects to nothing.** This module opens no connection, looks up no host and reads no secret
(``tests/test_connectors.py``). ``usable`` answers whether a connector may be used now; whoever uses one asks through
``gate.py``.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ..auth.service import ACCOUNT_ADMIN
from ..mail.provider import GMAIL_ID, LIVE_HOSTS, READ_SCOPES
from ..models import ConnectorApprovalStep, ConnectorPause, ConnectorVersion, OrgStructure, User
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, ServiceError, log
from ..structure import rules as R
from ..structure import service as ST
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps
from . import authority as A
from . import model as M
from .authority import APPROVED, ENTITY, PROPOSED, REJECTED, REVOKED, SUPERSEDED

RECORD_SCHEMA = "connector-config/1"
MAIL, MODEL = "mail", "model"
MODE, LIVE = "test", "live"
FIELDS = frozenset({"provider", "mode", "mailbox", "scopes", "egress_hosts", "secret_ref"})
MAX_HOSTS, HOST_LIMIT, MAILBOX_LIMIT = 5, 253, 200
NOT_FOUND = "connector version not found"

_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+example"          # RFC 2606: synthetic only (as R-142)
HOST_RE = re.compile(_DOMAIN)                              # so no wildcard, IP address, URL, port or trailing dot
MAILBOX_RE = re.compile(r"[a-z0-9._%+-]{1,64}@" + _DOMAIN)
# one to three words of lower-case letters, then the fixed ending: a pasted key, token or passphrase does not fit
SECRET_REF_RE = re.compile(r"(?:[a-z]{2,12}-){1,3}secret")


# ---------- the configuration ----------

def _mail(value, live_mailbox: str | None = None) -> dict:
    """The canonical configuration of ``mail``, or a refusal that names the rule and never the value (nor an unknown
    key). ``live_mailbox`` is the one address mode ``live`` is open for, if any."""
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise RuleViolation("configuration must have exactly these fields: " + ", ".join(sorted(FIELDS)))
    provider = value["provider"]
    if not isinstance(provider, str) or provider not in READ_SCOPES:
        raise RuleViolation(f"provider must be one of: {', '.join(READ_SCOPES)}")
    live = live_mailbox is not None and value["mode"] == LIVE
    if value["mode"] != MODE and not live:
        raise RuleViolation(f"mode must be {MODE}")
    if live and provider != GMAIL_ID:
        raise RuleViolation(f"provider must be {GMAIL_ID} in mode {LIVE}")
    mailbox = value["mailbox"]
    if live and mailbox != live_mailbox:
        raise RuleViolation(f"mailbox must be the one address this installation was started for, in mode {LIVE}")
    if not live and (not isinstance(mailbox, str) or len(mailbox) > MAILBOX_LIMIT
                     or not MAILBOX_RE.fullmatch(mailbox)):
        raise RuleViolation("mailbox must be one plain lower-case address under a reserved .example domain")
    scope = READ_SCOPES[provider]
    if value["scopes"] != [scope]:
        raise RuleViolation(f"scopes must be exactly [{scope}], the read-only scope")
    hosts = value["egress_hosts"]
    if not isinstance(hosts, list) or not 1 <= len(hosts) <= MAX_HOSTS:
        raise RuleViolation(f"egress_hosts must be a list of 1 to {MAX_HOSTS} host names")
    if live and (any(not isinstance(h, str) for h in hosts) or sorted(hosts) != sorted(LIVE_HOSTS)):
        raise RuleViolation(f"egress_hosts must be exactly these in mode {LIVE}: {', '.join(LIVE_HOSTS)}")
    if not live and any(not isinstance(h, str) or len(h) > HOST_LIMIT or not HOST_RE.fullmatch(h) for h in hosts):
        raise RuleViolation("each egress host must be one exact lower-case host name under a reserved .example domain: "
                            "no wildcard, IP address, URL or port")
    if len(set(hosts)) != len(hosts):
        raise RuleViolation("each egress host may be given once")
    ref = value["secret_ref"]
    if not isinstance(ref, str) or not SECRET_REF_RE.fullmatch(ref):
        raise RuleViolation("secret_ref must be the secret's short name, never its value: one to three words of 2 to "
                            "12 lower-case letters joined by hyphens, then -secret")
    return {"provider": provider, "mode": LIVE if live else MODE, "mailbox": mailbox, "scopes": [scope],
            "egress_hosts": sorted(hosts), "secret_ref": ref}


CONFIGURATIONS: dict[str, Callable[..., dict]] = {MAIL: _mail, MODEL: M.configuration}
CONNECTORS = tuple(CONFIGURATIONS)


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


def _states(s: Session, org: A.Org, found: list[ConnectorVersion], at: datetime
            ) -> list[tuple[ConnectorVersion, A.Found]]:
    return [(v, A.evaluate(s, org, v, at)) for v in found]


def row(s: Session, v: ConnectorVersion, now: A.Found) -> dict:
    """One version as it stands now. ``status`` is what is stored; ``state`` is what holds, also when a limit has run
    out or a right has ended and nobody has recorded it yet."""
    cal = A.calendar(v) if v.calendar_json is not None else None
    fields = ("id", "connector", "version", "status", "proposed_by_id", "proposed_at", "proposer_position_id",
              "approved_by_id", "approved_at", "approving_position_id", "approved_as_deputy", "use_by",
              "confirmed_by_id", "confirmed_at", "activated_by_id", "activated_at", "ended_by_id", "rejection_reason")
    ended, configuration = now.state in (A.LAPSED, A.VOID), json.loads(v.config_json)
    return {f: getattr(v, f) for f in fields} | {
        "state": now.state, "configuration": configuration, "digest": digest(v),
        "integration_mode": configuration["mode"],
        "ended_at": now.since if ended else v.ended_at, "end_reason": now.reason if ended else v.end_reason,
        "time_zone": cal.zone.key if cal is not None else None,
        "steps": [{"position_id": st.position_id, "limit_days": st.limit_days, "started_at": st.started_at,
                   "due_at": st.due_at, "ended_at": st.ended_at, "outcome": st.outcome,
                   "decided_by_id": st.decided_by_id, "as_deputy": st.as_deputy} for st in now.steps],
        "turn_position_id": now.current.position_id if now.current is not None else None,
        "paused_at": now.since if now.state == A.PAUSED else None,
        "pause_reason": now.reason if now.state == A.PAUSED else None,
        "resumed": [{"by_id": p.resumed_by_id, "at": p.resumed_at} for p in A.pauses_of(s, v)
                    if p.resumed_at is not None]}


def read(s: Session, v: ConnectorVersion) -> dict:
    """The version after an action, as it stands now."""
    return row(s, v, A.evaluate(s, A.Org(s), v, utcnow()))


def _named(org: A.Org, rows: list[dict]) -> dict:
    """The titles of the positions and the names of the people the rows mention; never an e-mail address."""
    positions = {i for r in rows for i in (r["proposer_position_id"], r["approving_position_id"],
                                           *(st["position_id"] for st in r["steps"])) if i is not None}
    people = {i for r in rows for i in (r["proposed_by_id"], r["approved_by_id"], r["confirmed_by_id"],
                                        r["activated_by_id"], r["ended_by_id"],
                                        *(st["decided_by_id"] for st in r["steps"]),
                                        *(p["by_id"] for p in r["resumed"])) if i is not None}
    return {"positions": {i: org.positions[i].title for i in sorted(positions)},
            "people": {i: org.people[i].name for i in sorted(people)}}


def overview(s: Session, user: User, connector: str) -> dict:
    """Every version as it stands now, for an account admin, and the positions they may propose for (a hint for the
    screen: the proposal is decided again)."""
    org, at = A.Org(s), utcnow()
    found = _states(s, org, versions(s, connector), at)
    mine = org.proposes_for(user.id, at)
    out: dict[str, Any] = {"connector": connector, "latest_version": found[-1][0].version if found else 0,
           "approved_version": next((v.version for v, f in found if f.state in (APPROVED, A.ACTIVE, A.PAUSED)), None),
           "versions": [row(s, v, f) for v, f in found],
           "my_positions": [{"id": p, "title": org.positions[p].title} for p in mine]}
    return out | _named(org, out["versions"])


def _in_position(org: A.Org, user_id: int, position_id: int, at: datetime) -> bool:
    return any(p == user_id for p, _ in org.stands(position_id, at))


def _holds(org: A.Org, user_id: int, position_id: int, at: datetime) -> bool:
    return (user_id, False) in org.stands(position_id, at)


def _concerns(org: A.Org, v: ConnectorVersion, now: A.Found, user_id: int, at: datetime) -> bool:
    """Whether this person may know of the version: they are in a position of its route now."""
    return any(_in_position(org, user_id, st.position_id, at) for st in now.steps)


def waiting(s: Session, user: User) -> dict:
    """What waits for this person, each version in full: proposals to decide, deputies' approvals to confirm with the
    end of the term, and paused connectors to approve again; and the approvals their own position answers for."""
    org, at = A.Org(s), utcnow()
    out: dict[str, list[dict]] = {"decide": [], "confirm": [], "resume": [], "in_force": []}
    for connector in CONNECTORS:
        for v, now in _states(s, org, versions(s, connector), at):
            if now.state == PROPOSED and now.current is not None:
                if user.id in org.deciders(v, now.current.position_id, at):
                    out["decide"].append(row(s, v, now))
                continue
            if now.state not in (APPROVED, A.ACTIVE, A.PAUSED) or v.approving_position_id is None \
                    or not _holds(org, user.id, v.approving_position_id, at):
                continue
            able = org.deciders(v, v.approving_position_id, at).get(user.id) is False
            if now.state == A.PAUSED:
                out["resume" if able else "in_force"].append(row(s, v, now))
            elif able and A.basis(v, A.pauses_of(s, v)).as_deputy:
                term = next((A._end(d) for d in org.deputies if d.position_id == v.approving_position_id
                             and d.person_id == v.approved_by_id and A._in_force(d, at)), None)
                out["confirm"].append(row(s, v, now) | {"term_ends_at": term})
            else:
                out["in_force"].append(row(s, v, now))
    return out | _named(org, [r for rows in out.values() for r in rows])


class Busy(ServiceError):
    """Somebody is changing the approval at this moment."""
    status_code = 409


def usable(s: Session, connector: str, *, hold: bool = False) -> ConnectorVersion | None:
    """The version of this connector that may be used at this moment: approved up the line, activated, not paused, the
    approver's right unbroken, and its configuration still the approved one. Whoever uses a connector asks each time.

    With ``hold`` nobody changes the approval, or a right it stands on, before the caller's transaction ends: every such
    change locks this row first. The caller may hold other locks by then, so it does not wait for this one: ``Busy``."""
    q = select(ConnectorVersion).where(ConnectorVersion.connector == _known(connector),
                                       ConnectorVersion.status == APPROVED).execution_options(populate_existing=True)
    try:
        v = s.scalar(q.with_for_update(nowait=True) if hold else q)
    except OperationalError as e:
        if getattr(e.orig, "sqlstate", None) != "55P03":          # anything but "somebody holds the row"
            raise
        raise Busy("the approval of this connection is being changed at this moment: try again") from None
    if v is None or v.digest != digest(v) or A.evaluate(s, A.Org(s), v, utcnow()).state != A.ACTIVE:
        return None
    return v


def approved(s: Session, connector: str) -> ConnectorVersion | None:
    """The version that is approved up the line, whether or not it is in use yet; None while it is paused, and once it
    has ended or lapsed. For the sign-in at a mail provider only, which comes between the two (R-171): it is never
    enough to use a connection, for which ``usable`` is asked."""
    org, at = A.Org(s), utcnow()
    return next((v for v in versions(s, connector) if v.status == APPROVED and v.digest == digest(v)
                 and A.evaluate(s, org, v, at).state in (APPROVED, A.ACTIVE)), None)


# ---------- writes: every one locks the structure first, and then every version of the connector ----------

def _human(s: Session, actor: Any) -> User:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active:
        raise Forbidden("only a signed-in person may decide on a connector")
    return actor


def _admin(s: Session, actor: Any) -> User:
    if s.info.get("actor_kind") != "human" or not isinstance(actor, User) or not actor.active \
            or actor.platform_role != ACCOUNT_ADMIN:
        raise Forbidden("only a signed-in account admin may propose or activate a connector configuration")
    return actor


def _refuse(status: int, message: str, actor: User, entity_id: int | None, attempted: str,
            reason: str) -> AuditedRefusal:
    r = AuditedRefusal(status, message, actor=actor, action=f"{ENTITY}.refused", entity=ENTITY, entity_id=entity_id,
                       reason=reason, public_reason=True)
    r.detail["attempted"] = attempted
    return r


def _lock(s: Session) -> bool:
    """The structure's lock, which also brings every open version up to date; False while there is no structure."""
    if s.scalar(select(OrgStructure.id)) is None:
        return False
    ST.lock(s)
    A.settle(s)
    return True


def propose(s: Session, actor: Any, connector: str, *, position_id: Any, expected_version: Any,
            configuration: Any, live_mailbox: str | None = None) -> ConnectorVersion:
    """A new version of the configuration, after ``expected_version`` (0 for the first), proposed for a position the
    account admin holds. It ends a proposal still waiting, and no approval. ``live_mailbox`` is the address the
    application was started for (R-170)."""
    admin = _admin(s, actor)
    _known(connector)
    structure = _lock(s)
    found = versions(s, connector, lock=True)
    latest = found[-1] if found else None
    current = latest.version if latest else 0

    def refuse(status: int, message: str, reason: str) -> AuditedRefusal:
        return _refuse(status, message, admin, latest.id if latest else None, "propose", reason)
    stale = refuse(409, "another version was proposed since you read them: read them again", "stale_version")
    if type(expected_version) is not int or expected_version != current:
        raise stale
    config = _mail(configuration, live_mailbox) if connector == MAIL else CONFIGURATIONS[connector](configuration)
    org, at = A.Org(s), utcnow()
    if org.out(admin.id) == "quality_role":
        raise refuse(403, "the Quality Manager neither proposes nor approves a technical connection", "quality_role")
    if not structure:
        raise refuse(409, ST.NO_STRUCTURE, "no_structure")
    if type(position_id) is not int or position_id not in org.proposes_for(admin.id, at):
        raise refuse(403, "only the holder of a position that may propose technical connections proposes one, and "
                          "never the holder of the topmost position", "no_right_to_propose")
    try:
        limits = R.limits(s)
        route = [(p, R.step_days(s, p)) for p in R.above(s, position_id) if org.has_power(p, R.APPROVE, at)]
    except R.LimitsNotSet as e:
        raise refuse(409, str(e), e.reason) from None
    v = ConnectorVersion(connector=connector, version=current + 1, config_json=dumps(config),
                         digest=_digest(connector, current + 1, config), status=PROPOSED, proposed_by_id=admin.id,
                         proposed_at=at, proposer_position_id=position_id, calendar_json=A.calendar_json(limits),
                         checked_at=at)
    if not any(org.deciders(v, p, at) for p, _ in route):
        raise refuse(409, "nobody above this position may approve a technical connection now", "no_approver")
    for earlier in (e for e in found if e.status == PROPOSED):
        _end_waiting(s, admin, earlier, v.version, at)
    s.add(v)
    try:
        s.flush()
    except IntegrityError:         # the unique key, should anything have taken this version number after all
        raise stale from None      # the request rolls back, as for every refusal
    for n, (p, limit) in enumerate(route, 1):
        s.add(ConnectorApprovalStep(version_id=v.id, ordinal=n, position_id=p, limit_days=limit))
    s.flush()
    log(s, admin, f"{ENTITY}.proposed", ENTITY, v.id, connector=connector, version=v.version, digest=v.digest,
        position_id=position_id, route=[p for p, _ in route])
    A.record(s, v, A.evaluate(s, org, v, at), at)
    return v


def _end_waiting(s: Session, admin: User, earlier: ConnectorVersion, by_version: int, at: datetime) -> None:
    """A newer proposal takes the place of one that nobody has decided."""
    for st in s.scalars(select(ConnectorApprovalStep).where(ConnectorApprovalStep.version_id == earlier.id,
                                                            ConnectorApprovalStep.started_at.is_not(None),
                                                            ConnectorApprovalStep.outcome.is_(None))):
        st.outcome, st.ended_at = A.ENDED, at
    earlier.status, earlier.ended_by_id, earlier.ended_at = SUPERSEDED, admin.id, at
    s.flush()
    log(s, admin, f"{ENTITY}.superseded", ENTITY, earlier.id, connector=earlier.connector, version=earlier.version,
        digest=earlier.digest, by_version=by_version)


def _one(found: list[ConnectorVersion], version: int) -> ConnectorVersion:
    v = next((v for v in found if v.version == version), None)
    if v is None:
        raise NotFound(NOT_FOUND)
    return v


class _Case:
    """One version under the lock, as it stands now, and the person who wants to do something to it."""

    def __init__(self, s: Session, actor: User, connector: str, version: int, attempted: str):
        self.s, self.actor, self.attempted = s, actor, attempted
        _known(connector)
        _lock(s)
        self.found = versions(s, connector, lock=True)
        self.v = _one(self.found, version)
        self.org, self.at = A.Org(s), utcnow()
        self.now = A.evaluate(s, self.org, self.v, self.at)
        if not self.org.is_admin(actor.id) and not _concerns(self.org, self.v, self.now, actor.id, self.at):
            raise NotFound(NOT_FOUND)

    def refuse(self, status: int, message: str, reason: str) -> AuditedRefusal:
        return _refuse(status, message, self.actor, self.v.id, self.attempted, reason)

    def exact(self, given: str) -> None:
        v = self.v
        if not given == v.digest == _digest(v.connector, v.version, json.loads(v.config_json)):
            raise self.refuse(409, "this is not the digest of that version: read it again and review the exact "
                                   "configuration", "digest_mismatch")

    def state(self, *wanted: str) -> None:
        now = self.now.state
        if now in wanted:
            return
        if now == A.LAPSED:
            raise self.refuse(409, "this version has lapsed: a time limit ran out, and a new version is needed", now)
        if now == A.VOID:
            raise self.refuse(409, "this version is void: whoever proposed it has lost the right to", now)
        if now == A.PAUSED:
            raise self.refuse(409, "this connector is paused until the holder of the approving position approves it "
                                   "again", now)
        if now == A.OLD_RULE:
            raise self.refuse(409, "this version is from before the approval up the reporting line and is never "
                                   "usable: propose it again", "wrong_state")
        raise self.refuse(409, f"this version is {now}", "wrong_state")

    def not_barred(self) -> None:
        bar = self.org.bar(self.v, self.actor.id, self.at)
        if bar == "self":
            raise self.refuse(403, "nobody approves a connection they proposed themselves, whatever they hold", bar)
        if bar == "quality_role":
            raise self.refuse(403, "the Quality Manager neither proposes nor approves a technical connection", bar)
        if bar is not None:
            raise self.refuse(403, "nobody approves a connection proposed by somebody they are under", bar)

    def as_holder(self) -> None:
        """The holder of the approving position, a deputy never, with the right to approve this version now."""
        v = self.v
        assert v.approving_position_id is not None
        if self.org.deciders(v, v.approving_position_id, self.at).get(self.actor.id) is not False:
            raise self.refuse(403, "only the present holder of the position that approved it may do this, not a deputy",
                              "not_your_turn")

    def log(self, action: str, **detail: Any) -> None:
        v = self.v
        log(self.s, self.actor, f"{ENTITY}.{action}", ENTITY, v.id, connector=v.connector, version=v.version,
            digest=v.digest, **detail)


def _decision(s: Session, actor: Any, connector: str, version: int, given: str, attempted: str
              ) -> tuple[_Case, ConnectorApprovalStep, bool]:
    """The checks an approval and a rejection share: the person is in the position whose turn it is."""
    c = _Case(s, _human(s, actor), connector, version, attempted)
    if c.actor.id == c.v.proposed_by_id:
        c.not_barred()                             # ``self`` first, whatever digest they send
    c.exact(given)
    c.state(PROPOSED)
    c.not_barred()
    st = c.now.current
    assert st is not None
    deputy = c.org.deciders(c.v, st.position_id, c.at).get(c.actor.id)
    if deputy is None:
        raise c.refuse(403, "it is not your turn: only the holder or a deputy of the position whose turn it is may "
                            "decide", "not_your_turn")
    A.record(s, c.v, c.now, c.at)
    step = s.get(ConnectorApprovalStep, st.id, populate_existing=True)
    assert step is not None
    return c, step, deputy


def approve(s: Session, actor: Any, connector: str, version: int, *, digest: str) -> ConnectorVersion:
    """The position whose turn it is approves the exact digest; the earlier approval, if any, is superseded with it. An
    account admin still has to activate it, before ``use_by``."""
    c, step, deputy = _decision(s, actor, connector, version, digest, "approve")
    v, at = c.v, c.at
    earlier = next((e for e in c.found if e.status == APPROVED), None)
    if earlier is not None:
        earlier.status, earlier.ended_by_id, earlier.ended_at = SUPERSEDED, c.actor.id, at
        s.flush()                                  # before the new approval: the index allows one approved version
        log(s, c.actor, f"{ENTITY}.superseded", ENTITY, earlier.id, connector=connector, version=earlier.version,
            digest=earlier.digest, by_version=v.version)
    step.outcome, step.ended_at, step.decided_by_id, step.as_deputy = APPROVED, at, c.actor.id, deputy
    v.status, v.approved_by_id, v.approved_at = APPROVED, c.actor.id, at
    v.approving_position_id, v.approved_as_deputy = step.position_id, deputy
    v.use_by = A.calendar(v).use_by(at)
    s.flush()
    c.log("approved", position_id=step.position_id, as_deputy=deputy, use_by=v.use_by.isoformat(),
          supersedes=earlier.version if earlier is not None else None)
    return v


def reject(s: Session, actor: Any, connector: str, version: int, *, digest: str, reason: Any) -> ConnectorVersion:
    """The position whose turn it is says no: final for this version, and it does not move up."""
    why = ST.text(reason, "reason", ST.REASON_LIMIT)
    c, step, deputy = _decision(s, actor, connector, version, digest, "reject")
    v = c.v
    step.outcome, step.ended_at, step.decided_by_id, step.as_deputy = REJECTED, c.at, c.actor.id, deputy
    v.status, v.ended_by_id, v.ended_at, v.rejection_reason = REJECTED, c.actor.id, c.at, why
    s.flush()
    c.log("rejected", position_id=step.position_id, as_deputy=deputy)
    return v


def confirm(s: Session, actor: Any, connector: str, version: int, *, digest: str) -> ConnectorVersion:
    """The holder of the approving position makes a deputy's approval their own, before the deputy's term ends. It gives
    no more time to use it."""
    c = _Case(s, _human(s, actor), connector, version, "confirm")
    c.exact(digest)
    c.state(APPROVED, A.ACTIVE)
    if not A.basis(c.v, A.pauses_of(s, c.v)).as_deputy:
        raise c.refuse(409, "this approval does not stand on a deputy's right: there is nothing to confirm",
                       "wrong_state")
    c.not_barred()
    c.as_holder()
    c.v.confirmed_by_id, c.v.confirmed_at = c.actor.id, c.at
    s.flush()
    c.log("confirmed", position_id=c.v.approving_position_id)
    return c.v


def resume(s: Session, actor: Any, connector: str, version: int, *, digest: str) -> ConnectorVersion:
    """The holder of the approving position approves a paused connector's same digest again; it does not move up."""
    c = _Case(s, _human(s, actor), connector, version, "resume")
    c.exact(digest)
    if c.now.state in (APPROVED, A.ACTIVE):
        raise c.refuse(409, "this connector is not paused", "wrong_state")
    c.state(A.PAUSED)
    c.not_barred()
    c.as_holder()
    A.record(s, c.v, c.now, c.at)                  # a pause nobody has written down yet
    pause = s.scalar(select(ConnectorPause).where(ConnectorPause.version_id == c.v.id,
                                                  ConnectorPause.resumed_at.is_(None)))
    assert pause is not None
    pause.resumed_by_id, pause.resumed_at = c.actor.id, c.at
    s.flush()
    c.log("resumed", position_id=c.v.approving_position_id)
    return c.v


def activate(s: Session, actor: Any, connector: str, version: int, *, digest: str) -> ConnectorVersion:
    """The separate act that uses an approval: an account admin who may propose, before ``use_by``, never while it is
    paused."""
    c = _Case(s, _admin(s, actor), connector, version, "activate")
    c.exact(digest)
    c.state(APPROVED)
    if c.org.out(c.actor.id) == "quality_role":
        raise c.refuse(403, "the Quality Manager takes no part in a technical connection", "quality_role")
    if not c.org.proposes_for(c.actor.id, c.at):
        raise c.refuse(403, "only an account admin who holds a position that may propose technical connections "
                            "activates one", "no_right_to_propose")
    c.v.activated_by_id, c.v.activated_at = c.actor.id, c.at
    s.flush()
    c.log("activated")
    return c.v


def revoke(s: Session, actor: Any, connector: str, version: int) -> ConnectorVersion:
    """Any one account admin, or the holder of the approving position, ends the approval; it is final."""
    c = _Case(s, _human(s, actor), connector, version, "revoke")
    v = c.v
    if not c.org.is_admin(c.actor.id) and (v.approving_position_id is None
                                           or not _holds(c.org, c.actor.id, v.approving_position_id, c.at)):
        raise c.refuse(403, "only an account admin or the holder of the position that approved it may revoke it",
                       "not_your_turn")
    c.state(APPROVED, A.ACTIVE, A.PAUSED)
    v.status, v.ended_by_id, v.ended_at = REVOKED, c.actor.id, c.at
    s.flush()
    c.log("revoked")
    return v
