"""Who may decide on a connector's version now, and what time and lost rights have done to it (MVP-4 slice 14a; ADR 0012
(2) and (3); R-155, R-156, R-160).

**One way to find it out.** ``evaluate`` works out from the stored rows how a version stands at a moment: whose turn it
is, whether a step ran out or was passed over, whether the proposal lapsed or is void, whether an approval was not used
in time, and whether an approved connector stands still. It writes nothing, so a read shows the truth although nobody
has recorded it. ``record`` writes what ``evaluate`` found, with one audit event for each thing that happened (actor
kind ``system``: nobody decided it), and ``settle`` does both for every open version, under a lock. No rule waits for
``settle``: every decision, activation and sync evaluates again.

**From the dated history.** Holders, deputies, powers, lines and closed positions have dates, so a right that was lost
and came back is noticed, at the moment it was lost, however late somebody looks. Whether a person is active, is Quality
Manager or account admin, and whether their sign-in works has no dates. Every function that changes one of these
therefore makes the change inside ``changing_rights``, which calls ``settle`` before it and after it, in the same
transaction; ``checked_at`` is how far that got.

**Whose turn it is.** The route is fixed when a version is proposed. A step ends when its limit runs out
(``ran_out``) or, at once, when nobody may decide for that position (``passed_over``, OC-4 A): it is vacant or closed,
has lost the power, or everybody in it is the proposer, below the proposer, Quality Manager, inactive or without a
working sign-in. A lockout after wrong codes is short and does not count. The next step starts at that very moment. Time
never approves anything: after the last step the proposal has lapsed.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.service import ACCOUNT_ADMIN
from ..models import (
    AuditEvent,
    ConnectorApprovalStep,
    ConnectorPause,
    ConnectorVersion,
    OrgPosition,
    OrgPositionDeputy,
    OrgPositionHolder,
    OrgPositionPower,
    OrgReportingLine,
    User,
    UserCredential,
)
from ..rules.findings import Role
from ..structure import rules as R
from ..timeutil import utcnow

ENTITY = "connector_version"
PROPOSED, APPROVED, SUPERSEDED, REVOKED = "proposed", "approved", "superseded", "revoked"
REJECTED, LAPSED, VOID = "rejected", "lapsed", "void"
ACTIVE, PAUSED, OLD_RULE = "active", "paused", "old_rule"            # worked out, never stored as a status
PASSED_OVER, RAN_OUT, ENDED = "passed_over", "ran_out", "ended"


def _end(row: Any) -> datetime | None:
    return min((e for e in (getattr(row, "ends_at", None), row.closed_at) if e is not None), default=None)


def _in_force(row: Any, at: datetime) -> bool:
    end = _end(row)
    return row.starts_at <= at and (end is None or end > at)


def _overlaps(row: Any, since: datetime, at: datetime) -> bool:
    """Whether the row was in force at some moment from ``since`` to ``at``."""
    end = _end(row)
    return row.starts_at <= at and (end is None or end > since)


@dataclass(frozen=True)
class Calendar:
    """What a proposal keeps from the moment it is made: a later change of the settings moves no running limit."""
    zone: ZoneInfo
    working_week: str
    holidays: frozenset[date]
    use_days: int

    def step_due(self, start: datetime, days: int) -> datetime:
        return R.working_deadline(start, days, self.working_week, self.holidays, self.zone)

    def use_by(self, start: datetime) -> datetime:
        return R.calendar_deadline(start, self.use_days, self.zone)


def calendar_json(limits: R.Limits) -> str:
    return json.dumps({"time_zone": limits.time_zone, "working_week": limits.working_week,
                       "holidays": sorted(d.isoformat() for d in limits.holidays), "use_days": limits.use_days},
                      sort_keys=True)


def calendar(v: ConnectorVersion) -> Calendar:
    c = json.loads(v.calendar_json or "")
    return Calendar(ZoneInfo(c["time_zone"]), c["working_week"], frozenset(map(date.fromisoformat, c["holidays"])),
                    c["use_days"])


@dataclass(frozen=True)
class Basis:
    """On whose right an approval stands: the approver, the holder who confirmed it, or the one who resumed it."""
    person_id: int
    position_id: int
    as_deputy: bool
    since: datetime


class Org:
    """The dated structure and the present state of the people, read afresh from the database (as plain rows, so nothing
    a session has kept is used)."""

    def __init__(self, s: Session):
        s.flush()

        def rows(model: Any, *names: str) -> list[Any]:
            return list(s.execute(select(*(getattr(model, n) for n in ("id", *names))).order_by(model.id)))
        held = ("position_id", "person_id", "starts_at", "ends_at", "closed_at")
        self.holders, self.deputies = rows(OrgPositionHolder, *held), rows(OrgPositionDeputy, *held)
        self.powers = [p for p in rows(OrgPositionPower, "position_id", "action", "kind", "starts_at", "closed_at")
                       if p.kind == R.TECHNICAL_CONNECTION]
        self.lines = rows(OrgReportingLine, "position_id", "above_id", "starts_at", "closed_at")
        self.positions = {p.id: p for p in rows(OrgPosition, "title", "topmost", "closed_at")}
        self.people = {u.id: u for u in rows(User, "name", "active", "role", "platform_role")}
        self.accounts = {a.user_id: a.status for a in s.execute(select(UserCredential.user_id, UserCredential.status))}
        dated = [*self.holders, *self.deputies, *self.powers, *self.lines]
        self.moments = sorted({m for r in dated for m in (r.starts_at, _end(r)) if m is not None}
                              | {p.closed_at for p in self.positions.values() if p.closed_at is not None})

    # ----- people -----

    def out(self, person_id: int) -> str | None:
        """Why this person can decide nothing about a technical connection today, or None."""
        u = self.people.get(person_id)
        if u is None or not u.active:
            return "person_inactive"
        if self.accounts.get(person_id) != "active":        # never activated, disabled, being reset, or none at all
            return "account_inactive"
        if u.role == Role.MA.value:
            return "quality_role"
        return None

    def is_admin(self, person_id: int) -> bool:
        u = self.people.get(person_id)
        return u is not None and u.active and u.platform_role == ACCOUNT_ADMIN

    def below_proposer(self, v: ConnectorVersion, person_id: int, at: datetime) -> bool:
        """Whether this person has held, or stood in for, a position under one of the proposer's at any moment since the
        proposal: ending such a holding does not open the way."""
        since = v.proposed_at
        under: dict[int, set[int]] = {}
        for ln in self.lines:
            if _overlaps(ln, since, at):
                under.setdefault(ln.above_id, set()).add(ln.position_id)
        top = {v.proposer_position_id} | {h.position_id for h in self.holders
                                          if h.person_id == v.proposed_by_id and _overlaps(h, since, at)}
        found: set[int] = set()
        todo = [p for t in top if t is not None for p in under.get(t, ())]
        while todo:
            p = todo.pop()
            if p not in found:
                found.add(p)
                todo += under.get(p, ())
        return any(r.person_id == person_id and r.position_id in found and _overlaps(r, since, at)
                   for r in (*self.holders, *self.deputies))

    def bar(self, v: ConnectorVersion, person_id: int, at: datetime) -> str | None:
        """Why this person may never decide on this version, whatever they hold, or None."""
        if person_id == v.proposed_by_id:
            return "self"
        if self.out(person_id) == "quality_role":
            return "quality_role"
        return "reports_to_proposer" if self.below_proposer(v, person_id, at) else None

    # ----- positions -----

    def has_power(self, position_id: int, action: str, at: datetime) -> bool:
        p = self.positions[position_id]
        return (p.closed_at is None or p.closed_at > at) and any(
            w.position_id == position_id and w.action == action and _in_force(w, at) for w in self.powers)

    def stands(self, position_id: int, at: datetime) -> list[tuple[int, bool]]:
        """The people in this position at ``at``, each with whether they are a deputy."""
        return [(r.person_id, deputy) for rows, deputy in ((self.holders, False), (self.deputies, True))
                for r in rows if r.position_id == position_id and _in_force(r, at)]

    def deciders(self, v: ConnectorVersion, position_id: int, at: datetime) -> dict[int, bool]:
        """Who may decide on this version for this position at ``at``, each with whether they are a deputy."""
        if not self.has_power(position_id, R.APPROVE, at):
            return {}
        return {p: deputy for p, deputy in reversed(self.stands(position_id, at))
                if self.out(p) is None and self.bar(v, p, at) is None}

    def proposes_for(self, person_id: int, at: datetime) -> list[int]:
        """The positions for which this person may propose: held, not stood in for; none for whoever holds the topmost
        one (OC-1 A), or who is not an account admin with a working sign-in."""
        held = [h.position_id for h in self.holders if h.person_id == person_id and _in_force(h, at)]
        if not self.is_admin(person_id) or self.out(person_id) is not None \
                or any(self.positions[p].topmost for p in held):
            return []
        return [p for p in held if self.has_power(p, R.PROPOSE, at)]

    # ----- rights that were lost -----

    def _first(self, ends: list[tuple[datetime | None, str]], at: datetime) -> tuple[datetime, str] | None:
        found = [(e, why) for e, why in ends if e is not None and e <= at]
        return min(found, key=lambda f: f[0], default=None)

    def approver_lost(self, b: Basis, at: datetime) -> tuple[datetime, str] | None:
        """When and why the right behind an approval first ended, or None while it lasts. A right that came back is a
        new one: only the rows that were in force at ``b.since`` count."""
        rows = self.deputies if b.as_deputy else self.holders
        standing = next((r for r in rows if (r.person_id, r.position_id) == (b.person_id, b.position_id)
                         and _in_force(r, b.since)), None)
        power = next((w for w in self.powers if (w.position_id, w.action) == (b.position_id, R.APPROVE)
                      and _in_force(w, b.since)), None)
        if standing is None or power is None:
            return b.since, "holding_ended"
        out = self.out(b.person_id)
        return self._first([(self.positions[b.position_id].closed_at, "position_closed"),
                            (_end(standing), "term_ended" if b.as_deputy else "holding_ended"),
                            (power.closed_at, "power_ended"), (at if out else None, out or "")], at)

    def proposer_lost(self, v: ConnectorVersion, at: datetime) -> tuple[datetime, str] | None:
        """When and why the proposer first lost the right to propose after proposing, or None."""
        who, where, since = v.proposed_by_id, v.proposer_position_id, v.proposed_at
        assert where is not None
        holding = next((h for h in self.holders if (h.person_id, h.position_id) == (who, where)
                        and _in_force(h, since)), None)
        power = next((w for w in self.powers if (w.position_id, w.action) == (where, R.PROPOSE)
                      and _in_force(w, since)), None)
        if holding is None or power is None:
            return since, "holding_ended"
        tops = [max(h.starts_at, since) for h in self.holders
                if h.person_id == who and self.positions[h.position_id].topmost and _overlaps(h, since, at)]
        out = self.out(who) or (None if self.is_admin(who) else "account_admin_lost")
        return self._first([(self.positions[where].closed_at, "position_closed"), (_end(holding), "holding_ended"),
                            (power.closed_at, "power_ended"), (min(tops, default=None), "topmost_holder"),
                            (at if out else None, out or "")], at)


# ---------- how a version stands ----------

@dataclass(frozen=True)
class Step:
    id: int
    ordinal: int
    position_id: int
    limit_days: int
    started_at: datetime | None
    due_at: datetime | None
    ended_at: datetime | None
    outcome: str | None
    decided_by_id: int | None
    as_deputy: bool | None


@dataclass(frozen=True)
class Found:
    state: str
    steps: tuple[Step, ...] = ()
    current: Step | None = None              # whose turn it is, while the state is ``proposed``
    since: datetime | None = None            # when it lapsed, became void or was paused
    reason: str | None = None


def steps_of(s: Session, v: ConnectorVersion) -> tuple[Step, ...]:
    m = ConnectorApprovalStep
    rows: Any = s.execute(select(*(getattr(m, f.name) for f in fields(Step))).where(m.version_id == v.id)
                          .order_by(m.ordinal))
    return tuple(Step(*r) for r in rows)


def pauses_of(s: Session, v: ConnectorVersion) -> list[ConnectorPause]:
    return list(s.scalars(select(ConnectorPause).where(ConnectorPause.version_id == v.id).order_by(ConnectorPause.id)
                          .execution_options(populate_existing=True)))


def _walk(org: Org, v: ConnectorVersion, steps: tuple[Step, ...], at: datetime
          ) -> tuple[tuple[Step, ...], Step | None, datetime]:
    """The steps as they stand at ``at``, the one whose turn it is, and when the last one that ended did."""
    cal, out, begin = calendar(v), list(steps), v.proposed_at
    assert v.checked_at is not None
    for i, st in enumerate(out):
        if st.outcome is not None:
            assert st.ended_at is not None
            begin = st.ended_at
            continue
        times = set()
        if st.started_at is None:
            st = replace(st, started_at=begin, due_at=cal.step_due(begin, st.limit_days))
            times.add(begin)
        due = st.due_at
        assert st.started_at is not None and due is not None
        # what was in force up to ``checked_at`` has been looked at then, with the people as they were
        times |= {m for m in org.moments if max(st.started_at, v.checked_at) < m <= at} | {at}
        gone = next((t for t in sorted(times) if t < due and not org.deciders(v, st.position_id, t)), None)
        if gone is not None:
            st = replace(st, ended_at=gone, outcome=PASSED_OVER)
        elif due <= at:
            st = replace(st, ended_at=due, outcome=RAN_OUT)
        out[i] = st
        if st.outcome is None:
            return tuple(out), st, begin
        assert st.ended_at is not None
        begin = st.ended_at
    return tuple(out), None, begin


def basis(v: ConnectorVersion, pauses: list[ConnectorPause]) -> Basis:
    assert v.approved_by_id is not None and v.approved_at is not None and v.approving_position_id is not None
    resumed = pauses[-1] if pauses and pauses[-1].resumed_at is not None else None
    if resumed is not None:
        assert resumed.resumed_by_id is not None and resumed.resumed_at is not None
        return Basis(resumed.resumed_by_id, v.approving_position_id, False, resumed.resumed_at)
    if v.confirmed_by_id is not None:
        assert v.confirmed_at is not None
        return Basis(v.confirmed_by_id, v.approving_position_id, False, v.confirmed_at)
    return Basis(v.approved_by_id, v.approving_position_id, bool(v.approved_as_deputy), v.approved_at)


def evaluate(s: Session, org: Org, v: ConnectorVersion, at: datetime) -> Found:
    """How this version stands at ``at``. Writes nothing."""
    if v.proposer_position_id is None:
        return Found(OLD_RULE)                               # slice 13: history, never usable (OC-6 A)
    steps = steps_of(s, v)
    if v.status == PROPOSED:
        lost = org.proposer_lost(v, at)
        steps, current, end = _walk(org, v, steps, lost[0] if lost else at)
        if lost is not None and (current is not None or end >= lost[0]):
            return Found(VOID, steps, None, *lost)
        if current is None:
            return Found(LAPSED, steps, None, end, "nobody_approved")
        return Found(PROPOSED, steps, current)
    if v.status == APPROVED:
        assert v.use_by is not None
        if v.activated_at is None and v.use_by <= at:
            return Found(LAPSED, steps, None, v.use_by, "not_used")
        pauses = pauses_of(s, v)
        if pauses and pauses[-1].resumed_at is None:
            return Found(PAUSED, steps, None, pauses[-1].paused_at, pauses[-1].reason)
        lost = org.approver_lost(basis(v, pauses), at)
        if lost is not None:
            return Found(PAUSED, steps, None, *lost)
        return Found(ACTIVE if v.activated_at is not None else APPROVED, steps)
    return Found(v.status, steps, None, v.ended_at, v.end_reason)


# ---------- writing it down ----------

def _note(s: Session, v: ConnectorVersion, action: str, **detail: Any) -> None:
    """Nobody did this: time passed or a right ended."""
    s.add(AuditEvent(actor_id=None, action=f"{ENTITY}.{action}", entity=ENTITY, entity_id=v.id, actor_kind="system",
                     channel=s.info.get("channel"),
                     detail={"connector": v.connector, "version": v.version, "digest": v.digest} | {
                         k: x.isoformat() if isinstance(x, datetime) else x for k, x in detail.items()}))


def record(s: Session, v: ConnectorVersion, found: Found, at: datetime) -> None:
    """Writes what ``evaluate`` found, for a version this transaction has locked."""
    before = {st.id: st for st in steps_of(s, v)}
    for st in found.steps:
        if st == before[st.id]:
            continue
        row = s.get(ConnectorApprovalStep, st.id, populate_existing=True)
        assert row is not None
        row.started_at, row.due_at, row.ended_at, row.outcome = st.started_at, st.due_at, st.ended_at, st.outcome
        if st.outcome in (PASSED_OVER, RAN_OUT):
            _note(s, v, f"step_{st.outcome}", position_id=st.position_id, step=st.ordinal, ended_at=st.ended_at)
    if found.state in (LAPSED, VOID) and v.status in (PROPOSED, APPROVED):
        v.status, v.ended_at, v.end_reason = found.state, found.since, found.reason
        _note(s, v, found.state, reason=found.reason, ended_at=found.since)
    elif found.state == PAUSED and all(p.resumed_at is not None for p in pauses_of(s, v)):
        assert found.since is not None and found.reason is not None
        s.add(ConnectorPause(version_id=v.id, reason=found.reason, paused_at=found.since))
        _note(s, v, PAUSED, reason=found.reason, paused_at=found.since)
    v.checked_at = at
    s.flush()


def settle(s: Session) -> int:
    """Locks the versions and records how each open one stands now; returns how many are open. Called around every
    change that can give or take a right, by every connector action, and by the operator's command. It takes no other
    lock, so it comes last in every lock order (structure, person, sign-in account, this).

    It locks every version, ended ones too, in the order of their ids: whoever locks only the open ones first and the
    others later can block somebody who saw another version open."""
    s.flush()
    rows = [v for v in s.scalars(select(ConnectorVersion).order_by(ConnectorVersion.id).with_for_update()
                                 .execution_options(populate_existing=True))
            if v.proposer_position_id is not None and v.status in (PROPOSED, APPROVED)]
    if rows:
        org, at = Org(s), utcnow()
        for v in rows:
            record(s, v, evaluate(s, org, v, at), at)
    return len(rows)


@contextmanager
def changing_rights(s: Session) -> Iterator[None]:
    """Around a change of who holds what, of a person's role or active state, or of a sign-in account: what was so far
    is written down with the people as they were, and what the change does in the same transaction. The caller holds
    its own locks already."""
    settle(s)
    yield
    settle(s)
