"""Questions about the organisation's structure, answered from its dated rows (MVP-4 slice 13b; R-154, R-158).

Three questions, with no other effect: who is above a position (``above``); who holds it or stands in for it at a
moment (``holder``, ``deputies``); and whether a person may propose or approve a kind of subject for a position
(``may``). And the time limits: ``limits`` and ``working_deadline``. Nothing here writes, and a position gives no read
access and no quality approval: no access, document, workflow, skill, complaint or CAPA rule asks this module
(``tests/test_structure.py``).

**In force.** A dated row is in force at a moment ``at`` if ``starts_at <= at`` and neither its planned end nor its
closing has come: the first moment counts, the end does not. A holder or deputy also counts only while their person
record is active, so the position of a deactivated person is vacant although the holding itself is untouched.

**Days.** A day is a day in the organisation's own time zone, from its first moment to its last (MVP-4 slice 14a,
R-160; before that, a UTC day). A limit of N working days ends at the same time of day, on that clock, N working days
later. A limit that starts on a day that is not a working day starts at the first moment of the next one. A time that
the clock skips (put forward) is counted as if it had not been put forward yet, so 02:30 becomes 03:30 and a skipped
midnight the moment of the jump; of a time that comes twice (put back) the first one counts. The code holds no default:
until the organisation has saved its limits, its working week and its time zone, ``limits`` and ``zone`` refuse
(``limits_not_set``).
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session

from ..models import (
    OrgPosition,
    OrgPositionDeputy,
    OrgPositionHolder,
    OrgPositionPower,
    OrgReportingLine,
    OrgStructure,
    User,
)
from ..services.common import RuleViolation, holidays

PROPOSE, APPROVE = "propose", "approve"
ACTIONS = (PROPOSE, APPROVE)
TECHNICAL_CONNECTION = "technical_connection"
KINDS = (TECHNICAL_CONNECTION,)
MIN_DAYS, MAX_DAYS = 1, 30
MAX_SEARCH_DAYS = 3660                       # ten years: a calendar without working days is refused, never searched on


class LimitsNotSet(RuleViolation):
    """The organisation has not saved its time limits, working week and time zone (ADR 0012, OC-5 A; R-160)."""
    reason = "limits_not_set"


def _in_force(model: Any, at: datetime) -> ColumnElement[bool]:
    open_ = or_(model.closed_at.is_(None), model.closed_at > at)
    if hasattr(model, "ends_at"):
        return and_(model.starts_at <= at, open_, or_(model.ends_at.is_(None), model.ends_at > at))
    return and_(model.starts_at <= at, open_)


# ---------- who is above ----------

def topmost(s: Session) -> OrgPosition | None:
    return s.scalar(select(OrgPosition).where(OrgPosition.topmost.is_(True)))


def above(s: Session, position_id: int) -> list[int]:
    """The positions above this one now, nearest first; empty for the topmost."""
    lines = {ln.position_id: ln.above_id for ln in s.scalars(
        select(OrgReportingLine).where(OrgReportingLine.closed_at.is_(None)))}
    out: list[int] = []
    here = lines.get(position_id)
    while here is not None and here not in out:
        out.append(here)
        here = lines.get(here)
    return out


# ---------- who holds or stands in ----------

def holder(s: Session, position_id: int, at: datetime) -> OrgPositionHolder | None:
    return s.scalar(select(OrgPositionHolder).join(User, User.id == OrgPositionHolder.person_id).where(
        OrgPositionHolder.position_id == position_id, _in_force(OrgPositionHolder, at), User.active.is_(True)))


def deputies(s: Session, position_id: int, at: datetime) -> list[OrgPositionDeputy]:
    return list(s.scalars(select(OrgPositionDeputy).join(User, User.id == OrgPositionDeputy.person_id).where(
        OrgPositionDeputy.position_id == position_id, _in_force(OrgPositionDeputy, at), User.active.is_(True))
        .order_by(OrgPositionDeputy.id)))


def held_by(s: Session, person_id: int, at: datetime) -> set[int]:
    """The positions this person holds at ``at``; none while their person record is inactive."""
    return set(s.scalars(select(OrgPositionHolder.position_id).join(User, User.id == OrgPositionHolder.person_id).where(
        OrgPositionHolder.person_id == person_id, _in_force(OrgPositionHolder, at), User.active.is_(True))))


def placements(s: Session, person_id: int, at: datetime) -> tuple[set[int], set[int]]:
    """Where this person holds a position directly under the topmost one now, and which positions they hold, now or
    from a later date on, that are not directly under it (the topmost itself included). For the Quality Manager
    (R-159); whether the person record is active is not looked at."""
    top = topmost(s)
    directly = set(s.scalars(select(OrgReportingLine.position_id).where(
        OrgReportingLine.above_id == (top.id if top is not None else None), OrgReportingLine.closed_at.is_(None))))
    held = list(s.scalars(select(OrgPositionHolder).where(
        OrgPositionHolder.person_id == person_id, or_(OrgPositionHolder.closed_at.is_(None),
                                                      OrgPositionHolder.closed_at > at),
        or_(OrgPositionHolder.ends_at.is_(None), OrgPositionHolder.ends_at > at))))
    return ({h.position_id for h in held if h.starts_at <= at} & directly, {h.position_id for h in held} - directly)


def concerns(s: Session, person_id: int, at: datetime) -> set[int]:
    """The positions this person holds or stands in for, now or from a later date on."""
    out: set[int] = set()
    for model in (OrgPositionHolder, OrgPositionDeputy):
        out |= set(s.scalars(select(model.position_id).where(
            model.person_id == person_id, or_(model.closed_at.is_(None), model.closed_at > at),
            or_(model.ends_at.is_(None), model.ends_at > at))))
    return out


def own_line(s: Session, person_id: int, at: datetime) -> set[int]:
    """Those positions and every position above any of them."""
    own = concerns(s, person_id, at)
    return own | {a for p in own for a in above(s, p)}


# ---------- what a position may do ----------

def has_power(s: Session, position_id: int, action: str, kind: str, at: datetime) -> bool:
    return s.scalar(select(OrgPositionPower.id).join(OrgPosition, OrgPosition.id == OrgPositionPower.position_id).where(
        OrgPositionPower.position_id == position_id, OrgPositionPower.action == action, OrgPositionPower.kind == kind,
        _in_force(OrgPositionPower, at), OrgPosition.closed_at.is_(None)).limit(1)) is not None


def may(s: Session, person_id: int, position_id: int, action: str, kind: str, at: datetime) -> bool:
    """Whether this person may ``action`` a subject of ``kind`` for this position at ``at``. Only its holder proposes,
    and never whoever holds the topmost position, in any position (OC-1 A); its holder or a deputy approves. It says
    nothing about one particular subject: whose turn it is, and that nobody approves their own, is slice 14's."""
    if not has_power(s, position_id, action, kind, at):
        return False
    held = held_by(s, person_id, at)
    if action == PROPOSE:
        top = topmost(s)
        return position_id in held and (top is None or top.id not in held)
    return position_id in held or person_id in {d.person_id for d in deputies(s, position_id, at)}


# ---------- time limits ----------

@dataclass(frozen=True)
class Limits:
    step_days: int                           # working days for each approving step, unless the position has its own
    use_days: int                            # calendar days to use an approval
    working_week: str                        # seven characters, Monday first; "1" is a working day
    time_zone: str                           # an IANA name
    holidays: frozenset[date]


NOT_SET = "the organisation has not saved its time limits, working week and time zone"


def known_zone(name: Any) -> bool:
    """A named place, or UTC: never the host's own setting, and never an abbreviation that means several zones."""
    return isinstance(name, str) and ("/" in name or name == "UTC") and name in available_timezones()


def zone(s: Session) -> ZoneInfo:
    """The organisation's time zone; every day in its structure is a day there."""
    row = s.get(OrgStructure, 1)
    if row is None or row.time_zone is None:
        raise LimitsNotSet(NOT_SET)
    return ZoneInfo(row.time_zone)


def limits(s: Session) -> Limits:
    row = s.get(OrgStructure, 1)
    if row is None or row.step_limit_days is None or row.use_limit_days is None or row.working_week is None \
            or row.time_zone is None:
        raise LimitsNotSet(NOT_SET)
    return Limits(row.step_limit_days, row.use_limit_days, row.working_week, row.time_zone, frozenset(holidays(s)))


def step_days(s: Session, position_id: int) -> int:
    """The position's own limit for its step, or the organisation's; refused while the organisation has saved none."""
    general = limits(s)
    position = s.get(OrgPosition, position_id)
    return position.step_limit_days if position is not None and position.step_limit_days else general.step_days


def moment(day: date, clock: time, where: ZoneInfo) -> datetime:
    """That time on that day there, in UTC (see *Days* above for a clock that is put forward or back)."""
    return datetime.combine(day, clock.replace(tzinfo=None, fold=0), where).astimezone(UTC)


def midnight(day: date, where: ZoneInfo) -> datetime:
    """The first moment of the day there."""
    return moment(day, time(), where)


def calendar_deadline(start: datetime, days: int, where: ZoneInfo) -> datetime:
    """The same time of day there, ``days`` calendar days after ``start``."""
    local = start.astimezone(where)
    return moment(local.date() + timedelta(days=days), local.time(), where)


def working_deadline(start: datetime, days: int, working_week: str, off: Collection[date],
                     where: ZoneInfo) -> datetime:
    """The moment ``days`` working days after ``start`` (see *Days* above)."""
    def works(d: date) -> bool:
        return working_week[d.weekday()] == "1" and d not in off

    local = start.astimezone(where)
    day, clock = local.date(), local.time()
    if not works(day):
        clock = time()
        days += 1                            # the first working day found below is where the limit starts
    for _ in range(MAX_SEARCH_DAYS):
        if days == 0:
            return moment(day, clock, where)
        day += timedelta(days=1)
        days -= works(day)
    if days == 0:
        return moment(day, clock, where)
    raise RuleViolation("the working week and holidays leave too few working days for this limit")
