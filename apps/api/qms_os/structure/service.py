"""Changes to the organisation's structure (MVP-4 slices 13b and 13c; ADR 0012 (1), OC-2 A, OC-3 A; R-154, R-158,
R-159).

**Who changes it.** An org admin proposes one change; the holder of the topmost position, a different person, approves
its exact digest or rejects it with a reason. A deputy of the topmost position does not decide, and an account admin
(the IT admin) takes no part (R-40). Nobody proposes or approves a change that names themselves (``names_self``), that
touches a position they hold or stand in for or any position above it, or that puts a position under, or takes one from
under, a position they hold or stand in for (``own_line``). For the approver that last part leaves out the topmost
position, which is above every other one. One org admin alone may end a holding or a power at once, because that only
takes power away, but not in their own line. The first structure and every change to the topmost position itself are
made by the operator on the host (``operator.py``; ``topmost`` here).

**How.** Every write locks the one row of ``org_structure`` first and then reads the structure afresh, so two changes at
once run one after the other, and the second is checked against the first. A change is checked in full when it is
proposed and again when it is approved. The approver also sends the version of the structure they reviewed
(``stale_version``). Each applied change raises that version by one. A dated row is only ever closed; no row is edited
otherwise or deleted (database triggers).

**People (slice 13c, R-159).** Four more kinds of change take the same road: ``give_role`` (Quality Manager, ``MA``, or
top management, ``MD``), ``name_head`` (the head of a department), and ``reactivate_person`` and
``reactivate_department`` where one of these would come back. Each carries what it replaces or brings back, so the
approver reads it and a record that has changed since is refused. The Quality Manager is never an account admin
(``separate_roles``) and holds only positions directly under the topmost one, at least one of them now
(``not_under_topmost``): checked when the role is given or comes back, when such a position moves and when the person
gets a position. The direct routes in ``services/org.py`` are closed; taking a role or a department away stays there.

**Refusals.** The form of a change, and whether a structure exists, are checked first (422, no reason code). Every
other refusal has a reason code, rolls back and is audited as ``org.structure.refused``. Audit events carry ids, codes
and digests, never a name, a title or the text of a reason (R-42).

**It decides nothing else.** No connector, document, workflow, skill, complaint or CAPA rule reads the structure: they
read the role and the department's head, as before.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..auth.permissions import holds_org_admin
from ..auth.service import ACCOUNT_ADMIN, locked_person
from ..connectors.authority import changing_rights
from ..models import (
    Department,
    Holiday,
    OrgPosition,
    OrgPositionDeputy,
    OrgPositionHolder,
    OrgPositionPower,
    OrgReportingLine,
    OrgStructure,
    OrgStructureChange,
    User,
)
from ..rules.findings import Role
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, ServiceError, log
from ..timeutil import utcnow
from ..workflow.digest import _normalise, dumps
from . import rules as R

RECORD_SCHEMA = "org-structure-change/1"
ENTITY, POSITION = "org_structure_change", "org_position"
PROPOSED, APPROVED, REJECTED = "proposed", "approved", "rejected"
TITLE_LIMIT, REASON_LIMIT, MAX_HOLIDAYS = 120, 500, 60
SUGGESTED = {"step_limit_days": 3, "use_limit_days": 7}              # OC-5 A: shown on the form, never applied
NO_STRUCTURE = "there is no structure yet: the operator makes the first one on the host"
FIELDS: dict[str, frozenset[str]] = {
    "add_position": frozenset({"title", "department_id", "above_id", "step_limit_days"}),
    "update_position": frozenset({"position_id", "title", "department_id", "step_limit_days"}),
    "move_position": frozenset({"position_id", "above_id"}),
    "close_position": frozenset({"position_id"}),
    "add_holder": frozenset({"position_id", "person_id", "starts_on", "ends_on", "replaces_current"}),
    "add_deputy": frozenset({"position_id", "person_id", "starts_on", "ends_on"}),
    "end_deputy": frozenset({"position_id", "deputy_id"}),
    "add_power": frozenset({"position_id", "action", "subject"}),
    "set_limits": frozenset({"step_limit_days", "use_limit_days", "working_week", "time_zone"}),
    "set_holidays": frozenset({"add", "remove"}),
    "give_role": frozenset({"person_id", "role", "current_role"}),
    "name_head": frozenset({"department_id", "person_id", "current_head_id"}),
    "reactivate_person": frozenset({"person_id", "role", "department_ids"}),
    "reactivate_department": frozenset({"department_id", "person_id"}),
}
PERSON_KINDS = ("give_role", "name_head", "reactivate_person", "reactivate_department")       # R-159
GIVEN_ROLES = (Role.MA.value, Role.MD.value)
MAX_HEADED = 60


class Conflict(ServiceError):
    """The structure does not allow this now. ``propose`` and ``approve`` audit it with its reason code."""

    def __init__(self, reason: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.reason, self.status_code = reason, status_code


@dataclass(frozen=True)
class Touched:
    """What a change concerns, for the rule that nobody decides on their own line."""
    changed: frozenset[int] = frozenset()     # positions whose own data changes
    over: frozenset[int] = frozenset()        # positions above it, before or after the change
    people: frozenset[int] = frozenset()      # the people it names


# ---------- the form of a change ----------

def text(value: Any, field: str, limit: int) -> str:
    v = _normalise(value).strip() if isinstance(value, str) else ""
    if not v or len(v) > limit or not v.isprintable():
        raise RuleViolation(f"{field} must be 1 to {limit} printable characters on one line")
    return v


def _id(value: Any, field: str) -> int:
    if type(value) is not int or not 1 <= value <= 2**31 - 1:
        raise RuleViolation(f"{field} must be an id")
    return value


def days(value: Any, field: str) -> int:
    if type(value) is not int or not R.MIN_DAYS <= value <= R.MAX_DAYS:
        raise RuleViolation(f"{field} must be a whole number from {R.MIN_DAYS} to {R.MAX_DAYS}")
    return value


def day(value: Any, field: str) -> str:
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value and value < "9999":
            return value
    except ValueError:
        pass
    raise RuleViolation(f"{field} must be a date, year-month-day")


def week(value: Any) -> str:
    if not isinstance(value, str) or len(value) != 7 or set(value) - {"0", "1"} or "1" not in value:
        raise RuleViolation("working_week must be seven characters, Monday first: 1 for a working day, 0 for a free "
                            "day, with at least one working day")
    return value


def time_zone(value: Any) -> str:
    if not R.known_zone(value):
        raise RuleViolation("time_zone must be the name of a time zone, such as Region/City, or UTC")
    return value


def _fields(kind: Any, given: Any) -> dict:
    """The canonical fields of a change, or a refusal that names the rule."""
    if not isinstance(kind, str) or kind not in FIELDS:
        raise RuleViolation("kind must be one of " + ", ".join(FIELDS))
    if not isinstance(given, dict) or set(given) != FIELDS[kind]:
        raise RuleViolation(f"{kind} takes exactly these fields: " + ", ".join(sorted(FIELDS[kind])))
    out: dict[str, Any] = {}
    for name in ("position_id", "above_id", "person_id", "deputy_id"):
        if name in given:
            out[name] = _id(given[name], name)
    if kind in PERSON_KINDS:
        return out | _person_fields(kind, given)
    if "title" in given:
        out["title"] = text(given["title"], "title", TITLE_LIMIT)
        out["department_id"] = None if given["department_id"] is None else _id(given["department_id"], "department_id")
    if "step_limit_days" in given:
        own = kind != "set_limits" and given["step_limit_days"] is None        # a position may have no limit of its own
        out["step_limit_days"] = None if own else days(given["step_limit_days"], "step_limit_days")
    if "starts_on" in given:
        out["starts_on"] = None if given["starts_on"] is None else day(given["starts_on"], "starts_on")
        open_ended = kind == "add_holder" and given["ends_on"] is None
        out["ends_on"] = None if open_ended else day(given["ends_on"], "ends_on")
    if kind == "add_holder":
        if type(given["replaces_current"]) is not bool:
            raise RuleViolation("replaces_current must be true or false")
        if given["replaces_current"] and out["starts_on"] is not None:
            raise RuleViolation("a holder who replaces the current one starts when the change is approved: leave "
                                "starts_on empty")
        out["replaces_current"] = given["replaces_current"]
    if kind == "add_power":
        if given["action"] not in R.ACTIONS or given["subject"] not in R.KINDS:
            raise RuleViolation(f"action must be one of {', '.join(R.ACTIONS)}, and subject one of "
                                f"{', '.join(R.KINDS)}")
        out |= {"action": given["action"], "subject": given["subject"]}
    if kind == "set_limits":
        out |= {"use_limit_days": days(given["use_limit_days"], "use_limit_days"),
                "working_week": week(given["working_week"]), "time_zone": time_zone(given["time_zone"])}
    if kind == "set_holidays":
        out |= holiday_lists(given["add"], given["remove"])
    return out


def _person_fields(kind: str, given: dict) -> dict:
    out: dict[str, Any] = {}
    if "department_id" in given:
        out["department_id"] = _id(given["department_id"], "department_id")
    if kind == "name_head":
        out["current_head_id"] = None if given["current_head_id"] is None else _id(given["current_head_id"],
                                                                                   "current_head_id")
    if kind == "give_role" and given["role"] not in GIVEN_ROLES:
        raise RuleViolation(f"role must be one of {', '.join(GIVEN_ROLES)}: an org admin gives any other role alone")
    for name in ("role", "current_role"):
        if name in given:
            if given[name] not in [r.value for r in Role]:
                raise RuleViolation(f"{name} must be one of {', '.join(r.value for r in Role)}")
            out[name] = given[name]
    if kind == "reactivate_person":
        ids = given["department_ids"]
        if not isinstance(ids, list) or len(ids) > MAX_HEADED:
            raise RuleViolation(f"department_ids must be a list of at most {MAX_HEADED} ids")
        out["department_ids"] = sorted({_id(i, "department_ids") for i in ids})
    return out


def holiday_lists(add: Any, remove: Any) -> dict:
    if not isinstance(add, list) or not isinstance(remove, list) or not 1 <= len(add) + len(remove) <= MAX_HOLIDAYS:
        raise RuleViolation(f"add and remove must be lists with 1 to {MAX_HOLIDAYS} days together")
    if any(not isinstance(h, dict) or set(h) != {"day", "name"} for h in add):
        raise RuleViolation("each added holiday has exactly a day and a name")
    added = [{"day": day(h["day"], "day"), "name": text(h["name"], "name", TITLE_LIMIT)} for h in add]
    gone = [day(d, "day") for d in remove]
    every = [h["day"] for h in added] + gone
    if len(set(every)) != len(every):
        raise RuleViolation("each day may be given once")
    return {"add": sorted(added, key=lambda h: h["day"]), "remove": sorted(gone)}


def _digest(kind: str, fields: dict, base_version: int) -> str:
    content = {"schema": RECORD_SCHEMA, "base_version": base_version, "kind": kind, "fields": fields}
    return hashlib.sha256(dumps(_normalise(content)).encode("utf-8")).hexdigest()


def digest(c: OrgStructureChange) -> str:
    """Computed from the stored change, never read from the ``digest`` column."""
    return _digest(c.kind, json.loads(c.change_json), c.base_version)


# ---------- whether the structure allows it ----------

def lock(s: Session) -> OrgStructure:
    """The structure's one row, locked: every write waits here, then reads what the one before it wrote."""
    row = s.scalar(select(OrgStructure).where(OrgStructure.id == 1).with_for_update()
                   .execution_options(populate_existing=True))
    if row is None:
        raise RuleViolation(NO_STRUCTURE)
    return row


def open_position(s: Session, position_id: int, field: str) -> OrgPosition:
    p = s.get(OrgPosition, position_id, populate_existing=True)
    if p is None:
        raise Conflict("conflict", f"{field} names no position", 422)
    if p.closed_at is not None:
        raise Conflict("position_closed", "the position is closed")
    return p


def _changeable(s: Session, position_id: int) -> OrgPosition:
    p = open_position(s, position_id, "position_id")
    if p.topmost:
        raise Conflict("topmost", "the topmost position itself is changed only by the operator on the host", 403)
    return p


def person(s: Session, person_id: int) -> User:
    u = s.get(User, person_id, populate_existing=True)
    if u is None or not u.active:
        raise Conflict("conflict", "person_id must name an active person", 422)
    return u


def department(s: Session, department_id: int | None) -> int | None:
    d = s.get(Department, department_id) if department_id is not None else None
    if department_id is not None and (d is None or not d.active):
        raise Conflict("conflict", "department_id must name an active department", 422)
    return department_id


def zone(s: Session) -> ZoneInfo:
    """The organisation's time zone, or the refusal: no day means anything before it is saved (R-160)."""
    try:
        return R.zone(s)
    except R.LimitsNotSet as e:
        raise Conflict(e.reason, f"{e}: a change with a date needs it") from None


def period(s: Session, starts_on: str | None, ends_on: str | None, at: datetime) -> tuple[datetime, datetime | None]:
    """From the first moment of ``starts_on`` (or from ``at``, if that is later) until the end of ``ends_on``, both
    days in the organisation's time zone."""
    if starts_on is None and ends_on is None:
        return at, None
    where = zone(s)
    start = at if starts_on is None else max(at, R.midnight(date.fromisoformat(starts_on), where))
    end = None if ends_on is None else R.midnight(date.fromisoformat(ends_on) + timedelta(days=1), where)
    if end is not None and end <= start:
        raise Conflict("expired", "the period has already ended, or ends before it starts")
    return start, end


def overlapping(s: Session, model: Any, position_id: int, start: datetime, end: datetime | None) -> list[Any]:
    rows = s.scalars(select(model).where(model.position_id == position_id, model.closed_at.is_(None),
                                         or_(model.ends_at.is_(None), model.ends_at > start))
                     .order_by(model.id).execution_options(populate_existing=True))
    return [r for r in rows if end is None or r.starts_at < end]


def _held_now(s: Session, position_id: int, at: datetime) -> OrgPositionHolder | None:
    """The holding in force, whether or not its person is active."""
    return next((h for h in overlapping(s, OrgPositionHolder, position_id, at, None) if h.starts_at <= at), None)


def quality_manager(s: Session, u: User, at: datetime) -> None:
    """Whether this person can be Quality Manager (R-159): never an account admin, and in a position directly under the
    topmost one, with no other position elsewhere."""
    if u.platform_role == ACCOUNT_ADMIN:
        raise Conflict("separate_roles", "one person cannot be both account admin and Quality Manager")
    directly, elsewhere = R.placements(s, u.id, at)
    if not directly or elsewhere:
        raise Conflict("not_under_topmost", "the Quality Manager's position reports directly to the topmost position: "
                                            "the person must hold one that does, and none that does not")


def not_elsewhere(s: Session, person_id: int) -> None:
    """A position that is not directly under the topmost one is never the Quality Manager's (R-159)."""
    u = s.get(User, person_id, populate_existing=True)
    if u is not None and u.active and u.role == Role.MA.value:
        raise Conflict("not_under_topmost", "the Quality Manager's position reports directly to the topmost position")


def headed(s: Session, person_id: int) -> list[int]:
    return list(s.scalars(select(Department.id).where(Department.head_user_id == person_id, Department.active
                                                      .is_(True)).order_by(Department.id)))


def _locked(s: Session, person_id: int) -> User:
    """The person, locked: a grant of account admin or a change by an org admin runs before or after this one."""
    u = locked_person(s, person_id)
    if u is None:
        raise Conflict("conflict", "person_id names nobody", 422)
    return u


def _check_person(s: Session, kind: str, f: dict, at: datetime) -> Touched:
    u = _locked(s, f["person_id"])
    if kind == "reactivate_person":
        if u.active:
            raise Conflict("conflict", "the person is already active")
        if (u.role, headed(s, u.id)) != (f["role"], f["department_ids"]):
            raise Conflict("conflict", "the person's role or the departments they head have changed: read them again")
        if u.role not in GIVEN_ROLES and not f["department_ids"]:
            raise Conflict("conflict", "nothing here needs an approval: an org admin reactivates this person alone")
        if u.role == Role.MA.value:
            quality_manager(s, u, at)
        return Touched(people=frozenset({u.id}))
    if not u.active:
        raise Conflict("conflict", "person_id must name an active person", 422)
    if kind == "give_role":
        if u.role != f["current_role"] or u.role == f["role"]:
            raise Conflict("conflict", "the person's role has changed, or they already have this one: read it again")
        if f["role"] == Role.MA.value:
            quality_manager(s, u, at)
        return Touched(people=frozenset({u.id}))
    d = s.get(Department, f["department_id"], with_for_update={"key_share": True}, populate_existing=True)
    if d is None:
        raise Conflict("conflict", "department_id names no department", 422)
    if kind == "name_head":
        if not d.active:
            raise Conflict("conflict", "the department is not active")
        if d.head_user_id != f["current_head_id"] or d.head_user_id == u.id:
            raise Conflict("conflict", "the department's head has changed, or it is this person already: read it again")
    elif d.active or d.head_user_id != u.id:
        raise Conflict("conflict", "the department is already active, or its head has changed: read it again")
    return Touched(people=frozenset({u.id}))


def _check(s: Session, kind: str, f: dict, at: datetime) -> Touched:
    """Refuses a change the structure does not allow at ``at``; otherwise says what it touches."""
    if kind in PERSON_KINDS:
        return _check_person(s, kind, f, at)
    if kind in ("set_limits", "set_holidays"):
        if kind == "set_limits" and "time_zone" not in f:
            raise Conflict("conflict", "this was proposed before the time zone was part of the limits: reject it, and "
                                       "have it proposed again")
        if kind == "set_holidays":
            known = {h.isoformat() for h in s.scalars(select(Holiday.day).where(Holiday.removed_at.is_(None)))}
            if any(h["day"] in known for h in f["add"]) or any(d not in known for d in f["remove"]):
                raise Conflict("conflict", "a day to add is already a holiday, or a day to remove is not one")
        return Touched()
    if kind == "add_position":
        department(s, f["department_id"])
        up = open_position(s, f["above_id"], "above_id")
        return Touched(over=frozenset({up.id, *R.above(s, up.id)}))
    p = _changeable(s, f["position_id"])
    changed = frozenset({p.id})
    if kind == "update_position":
        department(s, f["department_id"])
    elif kind == "move_position":
        up = open_position(s, f["above_id"], "above_id")
        before, after = R.above(s, p.id), [up.id, *R.above(s, up.id)]
        if p.id in after:
            raise Conflict("loop", "a position cannot be under itself or under a position below it")
        if before[:1] == [up.id]:
            raise Conflict("conflict", "the position is already directly under that one")
        if not up.topmost:
            for h in overlapping(s, OrgPositionHolder, p.id, at, None):
                not_elsewhere(s, h.person_id)
        return Touched(changed, frozenset({*before, *after}))
    elif kind == "close_position":
        if s.scalar(select(OrgReportingLine.id).where(OrgReportingLine.above_id == p.id,
                                                      OrgReportingLine.closed_at.is_(None)).limit(1)) is not None:
            raise Conflict("conflict", "positions still report to this one: move or close them first")
        return Touched(changed, frozenset(R.above(s, p.id)))      # it is taken from under every position above it
    elif kind == "add_holder":
        u = person(s, f["person_id"])
        start, end = period(s, f["starts_on"], f["ends_on"], at)
        current = _held_now(s, p.id, at)
        if f["replaces_current"] and (current is None or current.person_id == u.id):
            raise Conflict("conflict", "there is no current holder to replace, or it is the same person")
        others = [h for h in overlapping(s, OrgPositionHolder, p.id, start, end)
                  if not (f["replaces_current"] and current is not None and h.id == current.id)]
        if others:
            raise Conflict("overlap", "the position already has a holder in that period: one holder at a time")
        top = R.topmost(s)
        if top is None or R.above(s, p.id)[:1] != [top.id]:
            not_elsewhere(s, u.id)
        return Touched(changed, people=frozenset({u.id}))
    elif kind == "add_deputy":
        u = person(s, f["person_id"])
        start, end = period(s, f["starts_on"], f["ends_on"], at)
        if any(d.person_id == u.id for model in (OrgPositionHolder, OrgPositionDeputy)
               for d in overlapping(s, model, p.id, start, end)):
            raise Conflict("overlap", "that person already holds or stands in for the position in that period")
        return Touched(changed, people=frozenset({u.id}))
    elif kind == "end_deputy":
        d = s.get(OrgPositionDeputy, f["deputy_id"], populate_existing=True)
        if d is None or d.position_id != p.id:
            raise Conflict("conflict", "deputy_id names no deputy of that position", 422)
        if d.closed_at is not None or d.ends_at <= at:
            raise Conflict("conflict", "that deputy's term has already ended")
        return Touched(changed, people=frozenset({d.person_id}))
    elif kind == "add_power":
        if R.has_power(s, p.id, f["action"], f["subject"], at):
            raise Conflict("conflict", "the position already has that power")
    return Touched(changed)


def _own(s: Session, person_id: int, touched: Touched, at: datetime, *, approver: bool) -> None:
    """Nobody decides on a change to their own position or line, or one that names them (OC-2 A)."""
    if person_id in touched.people:
        raise Conflict("names_self", "nobody may propose or approve a change that names themselves", 403)
    own = R.concerns(s, person_id, at)
    top = R.topmost(s)
    if approver and top is not None:
        over = touched.over - {top.id}        # it is above every position: its holder could approve nothing otherwise
    else:
        over = touched.over
    if touched.changed & R.own_line(s, person_id, at) or over & own:
        raise Conflict("own_line", "nobody may propose or approve a change to a position they hold or stand in for, "
                                   "to one above it, or that puts a position under theirs or takes one away", 403)


# ---------- applying it ----------

def _close_all(s: Session, model: Any, position_id: int, at: datetime) -> None:
    for row in s.scalars(select(model).where(model.position_id == position_id, model.closed_at.is_(None))):
        if getattr(row, "ends_at", None) is None or row.ends_at > at:         # one whose time ran out has ended already
            row.closed_at = at
    s.flush()


def set_line(s: Session, position_id: int, above_id: int, at: datetime) -> None:
    _close_all(s, OrgReportingLine, position_id, at)
    s.add(OrgReportingLine(position_id=position_id, above_id=above_id, starts_at=at))
    s.flush()


def add_holding(s: Session, position_id: int, person_id: int, start: datetime, end: datetime | None) -> None:
    s.add(OrgPositionHolder(position_id=position_id, person_id=person_id, starts_at=start, ends_at=end))
    s.flush()


def save_limits(row: OrgStructure, f: dict) -> None:
    row.step_limit_days, row.use_limit_days, row.working_week, row.time_zone = (
        f["step_limit_days"], f["use_limit_days"], f["working_week"], f["time_zone"])


def save_holidays(s: Session, f: dict, at: datetime) -> None:
    rows = {h.day.isoformat(): h for h in s.scalars(select(Holiday))}
    for h in f["add"]:
        if h["day"] in rows:                  # a day taken off earlier comes back on its own row
            rows[h["day"]].name, rows[h["day"]].removed_at = h["name"], None
        else:
            s.add(Holiday(day=date.fromisoformat(h["day"]), name=h["name"]))
    for d in f["remove"]:
        rows[d].removed_at = at


def _apply_person(s: Session, kind: str, f: dict) -> None:
    u = s.get(User, f["person_id"])
    assert u is not None
    if kind == "give_role":
        u.role = f["role"]
    elif kind == "reactivate_person":
        u.active = True
    else:
        d = s.get(Department, f["department_id"])
        assert d is not None
        if kind == "name_head":
            d.head_user_id = u.id
        else:
            d.active = True
    s.flush()


def _log_person(s: Session, user: User, c: OrgStructureChange, f: dict) -> None:
    """The person's or the department's own history shows it too, under the names the direct route uses."""
    if c.kind == "give_role":
        log(s, user, "org.person.updated", "person", f["person_id"], role=f["role"], change_id=c.id)
    elif c.kind == "reactivate_person":
        log(s, user, "org.person.reactivated", "person", f["person_id"], change_id=c.id)
    elif c.kind == "name_head":
        log(s, user, "org.department.updated", "department", f["department_id"], head_user_id=f["person_id"],
            change_id=c.id)
    elif c.kind == "reactivate_department":
        log(s, user, "org.department.reactivated", "department", f["department_id"], change_id=c.id)


def _apply(s: Session, row: OrgStructure, kind: str, f: dict, at: datetime) -> int | None:
    """Writes the change; returns the position it changed. ``_check`` has just allowed it, under the lock."""
    if kind == "set_limits":
        save_limits(row, f)
        return None
    if kind == "set_holidays":
        save_holidays(s, f, at)
        return None
    if kind in PERSON_KINDS:
        _apply_person(s, kind, f)
        return None
    if kind == "add_position":
        p = OrgPosition(title=f["title"], department_id=f["department_id"], topmost=False,
                        step_limit_days=f["step_limit_days"], created_at=at)
        s.add(p)
        s.flush()
        set_line(s, p.id, f["above_id"], at)
        return p.id
    p = _changeable(s, f["position_id"])
    if kind == "update_position":
        p.title, p.department_id, p.step_limit_days = f["title"], f["department_id"], f["step_limit_days"]
    elif kind == "move_position":
        set_line(s, p.id, f["above_id"], at)
    elif kind == "close_position":
        for model in (OrgReportingLine, OrgPositionHolder, OrgPositionDeputy, OrgPositionPower):
            _close_all(s, model, p.id, at)
        p.closed_at = at
    elif kind == "add_holder":
        start, end = period(s, f["starts_on"], f["ends_on"], at)
        current = _held_now(s, p.id, at)
        if f["replaces_current"] and current is not None:
            current.closed_at = at
            s.flush()                         # before the new holding: the index allows one without an end
        add_holding(s, p.id, f["person_id"], start, end)
    elif kind == "add_deputy":
        start, end = period(s, f["starts_on"], f["ends_on"], at)
        s.add(OrgPositionDeputy(position_id=p.id, person_id=f["person_id"], starts_at=start, ends_at=end))
    elif kind == "end_deputy":
        deputy = s.get(OrgPositionDeputy, f["deputy_id"])
        assert deputy is not None
        deputy.closed_at = at
    elif kind == "add_power":
        s.add(OrgPositionPower(position_id=p.id, action=f["action"], kind=f["subject"], starts_at=at))
    s.flush()
    return p.id


# ---------- who asks ----------

def _human(s: Session, actor: Any) -> bool:
    return s.info.get("actor_kind") == "human" and isinstance(actor, User) and actor.active


def _org_admin(s: Session, actor: Any) -> User:
    if not _human(s, actor) or not holds_org_admin(s, actor.id):
        raise Forbidden("only a signed-in org admin may propose a change to the structure or end a holding or a power")
    return actor


def _refused(c: Conflict, actor: User, attempted: str, entity: str, entity_id: int | None) -> AuditedRefusal:
    r = AuditedRefusal(c.status_code, str(c), actor=actor, action="org.structure.refused", entity=entity,
                       entity_id=entity_id, reason=c.reason, public_reason=True)
    r.detail["attempted"] = attempted
    return r


def _about(kind: str, f: dict) -> tuple[str, int | None]:
    if kind not in PERSON_KINDS:
        return POSITION, f.get("position_id")
    return ("department", f["department_id"]) if "department_id" in f else ("person", f["person_id"])


def _may_approve(s: Session, actor: User, at: datetime) -> None:
    top = R.topmost(s)
    held = R.holder(s, top.id, at) if top is not None else None
    if held is None or held.person_id != actor.id:
        raise Conflict("not_topmost_holder", "only the holder of the topmost position decides on a change; a deputy "
                                             "does not", 403)
    if actor.platform_role == ACCOUNT_ADMIN:
        raise Conflict("it_admin", "an account admin takes no part in changing the structure", 403)


# ---------- writes ----------

def propose(s: Session, actor: Any, kind: Any, fields: Any) -> OrgStructureChange:
    admin = _org_admin(s, actor)
    f = _fields(kind, fields)
    row = lock(s)
    at = utcnow()
    try:
        if f.get("starts_on") is not None and date.fromisoformat(f["starts_on"]) < at.astimezone(zone(s)).date():
            raise Conflict("expired", "a holding or a deputy's term cannot start in the past", 422)
        _own(s, admin.id, _check(s, kind, f, at), at, approver=False)
    except Conflict as c:
        raise _refused(c, admin, "propose", *_about(kind, f)) from None
    change = OrgStructureChange(kind=kind, position_id=f.get("position_id"), change_json=dumps(f),
                                base_version=row.version, digest=_digest(kind, f, row.version), status=PROPOSED,
                                proposed_by_id=admin.id, proposed_at=at)
    s.add(change)
    s.flush()
    log(s, admin, "org.structure.proposed", ENTITY, change.id, kind=kind, position_id=change.position_id,
        digest=change.digest)
    return change


def _decide(s: Session, actor: Any, change_id: int, given_digest: str, attempted: str,
            at: datetime) -> tuple[User, OrgStructureChange]:
    """The checks an approval and a rejection share, under the lock."""
    if not _human(s, actor):
        raise Forbidden("only a signed-in person may decide on a change to the structure")
    c = s.get(OrgStructureChange, change_id, populate_existing=True)
    try:
        if c is not None and c.proposed_by_id == actor.id:
            raise Conflict("self", "a change is decided by somebody other than the person who proposed it", 403)
        _may_approve(s, actor, at)
        if c is None:
            raise NotFound("change not found")
        if not given_digest == c.digest == digest(c):
            raise Conflict("digest_mismatch", "this is not the digest of that change: read it again")
        if c.status != PROPOSED:
            raise Conflict("wrong_state", f"this change is already {c.status}")
    except Conflict as e:
        raise _refused(e, actor, attempted, ENTITY, c.id if c is not None else None) from None
    return actor, c


def approve(s: Session, actor: Any, change_id: int, *, given_digest: str, expected_version: int) -> OrgStructureChange:
    """The holder of the topmost position approves the exact change, and it takes effect at once."""
    row = lock(s)
    at = utcnow()
    user, c = _decide(s, actor, change_id, given_digest, "approve", at)
    f = json.loads(c.change_json)
    try:
        if expected_version != row.version:
            raise Conflict("stale_version", "the structure has changed since you read it: read it again")
        touched = _check(s, c.kind, f, at)
        proposer = s.get(User, c.proposed_by_id, populate_existing=True)
        if proposer is None or not proposer.active or not holds_org_admin(s, proposer.id):
            raise Conflict("proposer_not_allowed", "the person who proposed this may no longer propose changes: "
                                                   "reject it, and have it proposed again")
        _own(s, proposer.id, touched, at, approver=False)
        _own(s, user.id, touched, at, approver=True)
    except Conflict as e:
        raise _refused(e, user, "approve", ENTITY, c.id) from None
    with changing_rights(s):
        c.position_id = _apply(s, row, c.kind, f, at)
    _log_person(s, user, c, f)
    row.version += 1
    c.status, c.decided_by_id, c.decided_at = APPROVED, user.id, at
    s.flush()
    log(s, user, "org.structure.approved", ENTITY, c.id, kind=c.kind, position_id=c.position_id, digest=c.digest,
        version=row.version)
    return c


def reject(s: Session, actor: Any, change_id: int, *, given_digest: str, reason: Any) -> OrgStructureChange:
    why = text(reason, "reason", REASON_LIMIT)
    lock(s)
    at = utcnow()
    user, c = _decide(s, actor, change_id, given_digest, "reject", at)
    c.status, c.decided_by_id, c.decided_at, c.reason = REJECTED, user.id, at, why
    s.flush()
    log(s, user, "org.structure.rejected", ENTITY, c.id, kind=c.kind, position_id=c.position_id, digest=c.digest)
    return c


def end_now(s: Session, actor: Any, what: str, row_id: int) -> int:
    """One org admin ends a holding or a power at once; returns the position's id. Not in their own line, and not for
    the topmost position."""
    model: Any = {"holding": OrgPositionHolder, "power": OrgPositionPower}[what]
    admin = _org_admin(s, actor)
    row = lock(s)
    at = utcnow()
    found = s.get(model, row_id, populate_existing=True)
    if found is None:
        raise NotFound(f"{what} not found")
    try:
        if found.closed_at is not None or (getattr(found, "ends_at", None) is not None and found.ends_at <= at):
            raise Conflict("conflict", f"that {what} has already ended")
        p = _changeable(s, found.position_id)
        _own(s, admin.id, Touched(frozenset({p.id})), at, approver=False)
    except Conflict as c:
        raise _refused(c, admin, f"end_{what}", POSITION, found.position_id) from None
    with changing_rights(s):
        found.closed_at = at
    row.version += 1
    s.flush()
    log(s, admin, f"org.structure.{what}_ended", POSITION, p.id, row_id=found.id, version=row.version)
    return p.id


# ---------- reads ----------

def sees_all(s: Session, user: User) -> bool:
    """An org admin and the holder of the topmost position see the whole structure and every change."""
    top = R.topmost(s)
    return holds_org_admin(s, user.id) or (top is not None and top.id in R.held_by(s, user.id, utcnow()))


def visible(s: Session, user: User) -> set[int]:
    """The positions this person may see: all of them, or their own line."""
    if sees_all(s, user):
        return set(s.scalars(select(OrgPosition.id)))
    held = R.held_by(s, user.id, utcnow())
    return held | {a for p in held for a in R.above(s, p)}


def _names(s: Session, model: Any, ids: set[int]) -> dict[int, str]:
    return {r.id: r.name for r in s.scalars(select(model).where(model.id.in_(ids)))}


def _dated(row: Any, at: datetime, *fields: str) -> dict:
    ends = getattr(row, "ends_at", None)
    end = min((e for e in (ends, row.closed_at) if e is not None), default=None)
    state = "ended" if end is not None and end <= at else "later" if row.starts_at > at else "current"
    return {"id": row.id, **{f: getattr(row, f) for f in fields}, "starts_at": row.starts_at, "ends_at": end,
            "state": state}


def _summary(s: Session, p: OrgPosition, at: datetime, above_id: int | None, depth: int, people: dict[int, str],
             departments: dict[int, str]) -> dict:
    h = R.holder(s, p.id, at)
    powers = s.scalars(select(OrgPositionPower).where(OrgPositionPower.position_id == p.id, OrgPositionPower.closed_at
                                                      .is_(None)).order_by(OrgPositionPower.id))
    return {"id": p.id, "title": p.title, "department": departments.get(p.department_id or 0),
            "department_id": p.department_id, "above_id": above_id, "depth": depth, "topmost": p.topmost,
            "step_limit_days": p.step_limit_days, "vacant": h is None,
            "holding_open": _held_now(s, p.id, at) is not None,      # also while its person is deactivated
            "holder": None if h is None else {"id": h.person_id, "name": people.get(h.person_id)},
            "deputies": [{"id": d.person_id, "name": people.get(d.person_id), "ends_at": d.ends_at}
                         for d in R.deputies(s, p.id, at)],
            "powers": [f"{w.action} {w.kind}" for w in powers]}


def overview(s: Session, user: User) -> dict:
    """The structure as this person may see it, parents before children, and the limits."""
    row = s.get(OrgStructure, 1)
    at, seen = utcnow(), visible(s, user)
    positions = {p.id: p for p in s.scalars(select(OrgPosition).where(OrgPosition.closed_at.is_(None),
                                                                      OrgPosition.id.in_(seen)))}
    parents = {ln.position_id: ln.above_id for ln in s.scalars(select(OrgReportingLine).where(
        OrgReportingLine.closed_at.is_(None)))}
    held = [R.holder(s, p, at) for p in positions]
    people = _names(s, User, {h.person_id for h in held if h is not None}
                    | {d.person_id for p in positions for d in R.deputies(s, p, at)})
    departments = _names(s, Department, {p.department_id for p in positions.values() if p.department_id is not None})
    out: list[dict] = []

    def walk(parent: int | None, depth: int) -> None:
        for p in sorted((p for p in positions.values() if parents.get(p.id) == parent), key=lambda p: (p.title, p.id)):
            out.append(_summary(s, p, at, parent, depth, people, departments))
            walk(p.id, depth + 1)
    walk(None, 0)
    top = R.topmost(s)
    return {"version": row.version if row is not None else 0, "all": sees_all(s, user), "positions": out,
            # hints for the screens only (R-68): every write is decided again
            "may_propose": holds_org_admin(s, user.id),
            "may_decide": top is not None and top.id in R.held_by(s, user.id, at) and
            user.platform_role != ACCOUNT_ADMIN,
            "limits": None if row is None or row.working_week is None else {
                "step_limit_days": row.step_limit_days, "use_limit_days": row.use_limit_days,
                "working_week": row.working_week, "time_zone": row.time_zone},
            "suggested": SUGGESTED,
            "holidays": [{"day": h.day, "name": h.name} for h in s.scalars(
                select(Holiday).where(Holiday.removed_at.is_(None)).order_by(Holiday.day))]}


def position_detail(s: Session, user: User, position_id: int) -> dict:
    """One position with its whole history; one outside the person's view is a 404, like a missing one."""
    p = s.get(OrgPosition, position_id)
    if p is None or p.id not in visible(s, user):
        raise NotFound("position not found")
    at = utcnow()

    def rows(model: Any) -> list[Any]:
        return list(s.scalars(select(model).where(model.position_id == p.id).order_by(model.starts_at, model.id)))
    lines, holders, deputies, powers = (rows(m) for m in (OrgReportingLine, OrgPositionHolder, OrgPositionDeputy,
                                                          OrgPositionPower))
    people = _names(s, User, {r.person_id for r in [*holders, *deputies]})
    titles = {q.id: q.title for q in s.scalars(select(OrgPosition).where(OrgPosition.id.in_(
        {ln.above_id for ln in lines} & visible(s, user))))}

    def named(row: Any) -> dict:
        return _dated(row, at, "person_id") | {"name": people.get(row.person_id)}
    return {"id": p.id, "title": p.title, "department_id": p.department_id, "topmost": p.topmost,
            "step_limit_days": p.step_limit_days, "created_at": p.created_at, "closed_at": p.closed_at,
            "lines": [_dated(ln, at, "above_id") | {"title": titles.get(ln.above_id)} for ln in lines],
            "holders": [named(h) for h in holders], "deputies": [named(d) for d in deputies],
            "powers": [_dated(w, at, "action", "kind") for w in powers]}


def change_row(s: Session, c: OrgStructureChange) -> dict:
    f = json.loads(c.change_json)
    return {"id": c.id, "kind": c.kind, "fields": f, "digest": digest(c), "base_version": c.base_version,
            "status": c.status, "proposed_by_id": c.proposed_by_id, "proposed_at": c.proposed_at,
            "decided_by_id": c.decided_by_id, "decided_at": c.decided_at, "reason": c.reason,
            "position_id": c.position_id}


def changes(s: Session, user: User) -> dict:
    """Every change, newest first, with the names the reviewer needs; for whoever sees the whole structure."""
    if not sees_all(s, user):
        raise Forbidden("only an org admin or the holder of the topmost position may read the changes")
    row = s.get(OrgStructure, 1)
    found = [change_row(s, c) for c in s.scalars(select(OrgStructureChange).order_by(OrgStructureChange.id.desc()))]
    people = {i for c in found for i in (c["proposed_by_id"], c["decided_by_id"], c["fields"].get("person_id"),
                                         c["fields"].get("current_head_id"))} | set(
        s.scalars(select(OrgPositionDeputy.person_id).where(OrgPositionDeputy.id.in_(
            {c["fields"]["deputy_id"] for c in found if "deputy_id" in c["fields"]}))))
    return {"version": row.version if row is not None else 0, "changes": found,
            "people": _names(s, User, {i for i in people if i is not None}),
            "departments": _names(s, Department, {i for c in found for i in (c["fields"].get("department_id"),
                                                                             *c["fields"].get("department_ids", []))
                                                  if i is not None}),
            "positions": {p.id: p.title for p in s.scalars(select(OrgPosition))},
            "deputies": {d.id: d.person_id for d in s.scalars(select(OrgPositionDeputy))}}
