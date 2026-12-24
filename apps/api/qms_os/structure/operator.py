"""What only the operator on the host may do (MVP-4 slices 13b and 13c; ADR 0012, OC-2 A, OC-3 A; R-39, R-154, R-158,
R-159): make the first structure, change the topmost position itself, set the first Quality Manager and top management,
and give the holder of the topmost position their own role or a department to head. Run by
``python -m qms_os.structure``; there is no API route.

The same rules hold as for a proposed change (form, dates, one holder at a time, one topmost position, no loops); the
rule about one's own line does not, because the operator is not a person in the structure. Whoever has this access to
the host can already grant any admin permission: a change here is audited, not prevented. Each one writes one audit
event with actor kind ``operator`` and channel ``cli``, ids only; a refusal writes ``org.structure.refused``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.service import ACCOUNT_ADMIN, find_user, locked_person
from ..connectors.authority import changing_rights
from ..models import (
    Department,
    Holiday,
    OrgPosition,
    OrgPositionDeputy,
    OrgPositionPower,
    OrgStructure,
    User,
)
from ..rules.findings import Role
from ..services.common import RuleViolation, log
from ..timeutil import utcnow
from . import rules as R
from . import service as S

KEYS = frozenset({"key", "title", "department", "above", "step_limit_days", "holder", "powers"})
DOCUMENT = frozenset({"positions", "limits", "holidays"})
MAX_POSITIONS = 500


def _person(s: Session, email: Any) -> User:
    u = find_user(s, email) if isinstance(email, str) else None
    if u is None or not u.active:
        raise RuleViolation("a holder or deputy must be an active person, named by e-mail address")
    return u


def _department(s: Session, code: Any) -> int | None:
    if code is None:
        return None
    d = s.scalar(select(Department).where(Department.code == code)) if isinstance(code, str) else None
    if d is None or not d.active:
        raise RuleViolation("department must be the code of an active department, or null")
    return d.id


def _own_limit(value: Any) -> int | None:
    return None if value is None else S.days(value, "step_limit_days")


def _log_as(s: Session, action: str, entity: str, entity_id: int | None, **detail: Any) -> None:
    s.info["actor_kind"], s.info["channel"] = "operator", "cli"
    log(s, None, action, entity, entity_id, **detail)


def _log(s: Session, action: str, position_id: int | None, **detail: Any) -> None:
    _log_as(s, f"org.structure.{action}", S.POSITION, position_id, **detail)


# ---------- the first structure ----------

def _order(rows: list[dict]) -> list[dict]:
    """The positions, each after the one above it; refused unless there is one topmost and no loop."""
    by_key = {r["key"]: r for r in rows}
    if len(by_key) != len(rows):
        raise RuleViolation("each position needs a key of its own")
    if any(r["above"] is not None and r["above"] not in by_key for r in rows):
        raise RuleViolation("above must be the key of another position in the file, or null for the topmost")
    if sum(r["above"] is None for r in rows) != 1:
        raise RuleViolation("exactly one position, the topmost, has nobody above it")
    placed: set[str] = set()
    out: list[dict] = []
    while len(out) < len(rows):
        ready = [r for r in rows if r["key"] not in placed and (r["above"] is None or r["above"] in placed)]
        if not ready:
            raise RuleViolation("the reporting lines have a loop")
        out += ready
        placed |= {r["key"] for r in ready}
    return out


def _powers(row: dict, topmost: bool) -> list[tuple[str, str]]:
    allowed = {f"{a} {k}": (a, k) for a in R.ACTIONS for k in R.KINDS}
    if not isinstance(row["powers"], list) or any(p not in allowed for p in row["powers"]) \
            or len(set(row["powers"])) != len(row["powers"]):
        raise RuleViolation("powers must be a list of: " + ", ".join(allowed))
    if topmost and any(allowed[p][0] == R.PROPOSE for p in row["powers"]):
        raise RuleViolation("the topmost position can approve but not propose")
    return [allowed[p] for p in row["powers"]]


def first_structure(s: Session, document: Any) -> OrgStructure:
    """The whole first structure from one document: positions with their lines, holders and powers, and optionally the
    limits and the holidays. Refused if a structure exists."""
    if not isinstance(document, dict) or not {"positions"} <= set(document) <= DOCUMENT:
        raise RuleViolation("the file must have positions, and may have limits and holidays")
    rows = document["positions"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_POSITIONS \
            or any(not isinstance(r, dict) or set(r) != KEYS or not isinstance(r["key"], str)
                   or not isinstance(r["above"], str | None) for r in rows):
        raise RuleViolation(f"positions must be a list of 1 to {MAX_POSITIONS}, each with exactly: "
                            + ", ".join(sorted(KEYS)))
    if s.get(OrgStructure, 1) is not None:
        raise RuleViolation("a structure already exists; changes to it are proposed and approved in the application")
    at = utcnow()
    structure = OrgStructure(id=1, version=1)
    if document.get("limits") is not None:
        f = S._fields("set_limits", document["limits"])
        S.save_limits(structure, f)
    s.add(structure)
    s.flush()                                 # a second first structure at the same time fails here, on the key
    ids: dict[str, int] = {}
    topmost_key = next(r["key"] for r in _order(rows) if r["above"] is None)
    for r in _order(rows):
        top = r["above"] is None
        p = OrgPosition(title=S.text(r["title"], "title", S.TITLE_LIMIT), department_id=_department(s, r["department"]),
                        topmost=top, step_limit_days=_own_limit(r["step_limit_days"]), created_at=at)
        s.add(p)
        s.flush()
        ids[r["key"]] = p.id
        if not top:
            S.set_line(s, p.id, ids[r["above"]], at)
        if r["holder"] is not None:
            u = _person(s, r["holder"])
            if r["above"] != topmost_key:
                S.not_elsewhere(s, u.id)
            S.add_holding(s, p.id, u.id, at, None)
        for action, kind in _powers(r, top):
            s.add(OrgPositionPower(position_id=p.id, action=action, kind=kind, starts_at=at))
    if document.get("holidays"):
        known = {h.isoformat() for h in s.scalars(select(Holiday.day).where(Holiday.removed_at.is_(None)))}
        f = S.holiday_lists(document["holidays"], [])
        S.save_holidays(s, {"add": [h for h in f["add"] if h["day"] not in known], "remove": []}, at)
    s.flush()
    _log(s, "first_created", next(iter(ids.values())), positions=len(ids), version=1)
    return structure


# ---------- the topmost position ----------

def _top(s: Session) -> tuple[OrgStructure, OrgPosition, datetime]:
    row = S.lock(s)
    top = R.topmost(s)
    assert top is not None                    # made with the structure, and never closed (CHECK)
    return row, top, utcnow()


def _done(s: Session, row: OrgStructure, position_id: int, what: str, **detail: Any) -> None:
    row.version += 1
    s.flush()
    _log(s, "topmost_changed", position_id, what=what, version=row.version, **detail)


def set_holder(s: Session, email: str) -> User:
    """This person holds the topmost position from now on; the current holding, if any, ends."""
    row, top, at = _top(s)
    u = _person(s, email)
    current = S._held_now(s, top.id, at)
    if current is not None and current.person_id == u.id:
        raise RuleViolation("that person already holds the topmost position")
    S.not_elsewhere(s, u.id)
    with changing_rights(s):
        if current is not None:
            current.closed_at = at
            s.flush()
        S.add_holding(s, top.id, u.id, at, None)
    _done(s, row, top.id, "holder", person_id=u.id, ended_holding_id=current.id if current is not None else None)
    return u


def end_holder(s: Session) -> None:
    row, top, at = _top(s)
    current = S._held_now(s, top.id, at)
    if current is None:
        raise RuleViolation("the topmost position has no holder")
    with changing_rights(s):
        current.closed_at = at
    _done(s, row, top.id, "holder_ended", ended_holding_id=current.id)


def add_deputy(s: Session, email: str, starts_on: str | None, ends_on: str) -> User:
    row, top, at = _top(s)
    u = _person(s, email)
    start, end = S.period(s, None if starts_on is None else S.day(starts_on, "from"), S.day(ends_on, "to"), at)
    assert end is not None
    if any(d.person_id == u.id for model in (S.OrgPositionHolder, OrgPositionDeputy)
           for d in S.overlapping(s, model, top.id, start, end)):
        raise RuleViolation("that person already holds or stands in for the topmost position in that period")
    d = OrgPositionDeputy(position_id=top.id, person_id=u.id, starts_at=start, ends_at=end)
    with changing_rights(s):
        s.add(d)
    _done(s, row, top.id, "deputy", person_id=u.id, deputy_id=d.id)
    return u


def end_deputy(s: Session, email: str) -> User:
    """Ends every current or later term of this person as deputy of the topmost position."""
    row, top, at = _top(s)
    u = find_user(s, email)
    terms = [] if u is None else [d for d in S.overlapping(s, OrgPositionDeputy, top.id, at, None)
                                  if d.person_id == u.id]
    if u is None or not terms:
        raise RuleViolation("that person is not a deputy of the topmost position")
    with changing_rights(s):
        for d in terms:
            d.closed_at = at
    _done(s, row, top.id, "deputy_ended", person_id=u.id, deputy_ids=[d.id for d in terms])
    return u


def set_details(s: Session, title: str, department: str | None, step_limit_days: int | None) -> None:
    row, top, _ = _top(s)
    top.title, top.department_id, top.step_limit_days = (S.text(title, "title", S.TITLE_LIMIT),
                                                         _department(s, department), _own_limit(step_limit_days))
    _done(s, row, top.id, "details")


def set_approval_power(s: Session, on: bool) -> None:
    """Whether the topmost position approves technical connections. It never proposes (OC-1 A)."""
    row, top, at = _top(s)
    current = s.scalar(select(OrgPositionPower).where(
        OrgPositionPower.position_id == top.id, OrgPositionPower.action == R.APPROVE,
        OrgPositionPower.kind == R.TECHNICAL_CONNECTION, OrgPositionPower.closed_at.is_(None)))
    if on == (current is not None):
        raise RuleViolation("the topmost position already has that power" if on
                            else "the topmost position does not have that power")
    with changing_rights(s):
        if current is not None:
            current.closed_at = at
        else:
            s.add(OrgPositionPower(position_id=top.id, action=R.APPROVE, kind=R.TECHNICAL_CONNECTION, starts_at=at))
    _done(s, row, top.id, "power" if on else "power_ended")


def new_topmost(s: Session, title: str, email: str) -> OrgPosition:
    """A new topmost position with its holder; the old one now reports to it, and is an ordinary position from here. The
    Quality Manager's position moves directly under the new one in the same step (R-159)."""
    row, old, at = _top(s)
    u = _person(s, email)
    S.not_elsewhere(s, u.id)
    proposes = s.scalar(select(OrgPositionPower.id).where(
        OrgPositionPower.position_id == old.id, OrgPositionPower.action == R.PROPOSE,
        OrgPositionPower.closed_at.is_(None)))
    assert proposes is None                   # the topmost position never has it
    with changing_rights(s):
        old.topmost = False
        s.flush()                             # before the new one: the index allows one topmost position
        top = OrgPosition(title=S.text(title, "title", S.TITLE_LIMIT), topmost=True, created_at=at)
        s.add(top)
        s.flush()
        S.set_line(s, old.id, top.id, at)
        moved = sorted({p for m in s.scalars(select(User).where(User.role == Role.MA.value, User.active.is_(True)))
                        for p in R.placements(s, m.id, at)[1]})
        for p in moved:
            S.set_line(s, p, top.id, at)
        S.add_holding(s, top.id, u.id, at, None)
    _done(s, row, top.id, "new_topmost", old_position_id=old.id, person_id=u.id, moved_position_ids=moved)
    return top


# ---------- roles and a department for people nobody can approve (MVP-4 slice 13c; R-159 (g)) ----------

def _holds_top(s: Session, person_id: int) -> bool:
    top = R.topmost(s)
    held = R.holder(s, top.id, utcnow()) if top is not None else None
    return held is not None and held.person_id == person_id


def _locked_person(s: Session, email: str) -> User:
    found = find_user(s, email)
    u = locked_person(s, found.id) if found is not None else None
    if u is None or not u.active:
        raise RuleViolation("that is not the e-mail address of an active person")
    return u


def set_role(s: Session, email: str, role: str) -> User:
    """The first Quality Manager or top management, or the topmost holder's own role. Anybody else's role is proposed
    and approved. Works before there is a structure; with one, the same rules hold as for a proposed change."""
    if role not in S.GIVEN_ROLES:
        raise RuleViolation(f"role must be one of {', '.join(S.GIVEN_ROLES)}")
    structure = s.get(OrgStructure, 1)
    if structure is not None:
        S.lock(s)
    u = _locked_person(s, email)
    if u.role == role:
        raise RuleViolation("that person already has this role")
    if not _holds_top(s, u.id) and s.scalar(select(User.id).where(User.role == role, User.active.is_(True))
                                            .limit(1)) is not None:
        raise RuleViolation("somebody active already has this role, and this person does not hold the topmost "
                            "position: an org admin proposes it in the application")
    if role == Role.MA.value:
        if structure is not None:
            S.quality_manager(s, u, utcnow())
        elif u.platform_role == ACCOUNT_ADMIN:
            raise RuleViolation("one person cannot be both account admin and Quality Manager")
    with changing_rights(s):
        old, u.role = u.role, role
    _log_as(s, "org.person.role_set", "person", u.id, old_role=old, role=role)
    return u


def set_head(s: Session, email: str, code: str) -> Department:
    """The holder of the topmost position, and nobody else, becomes the head of this department."""
    S.lock(s)
    u = _locked_person(s, email)
    if not _holds_top(s, u.id):
        raise RuleViolation("only the holder of the topmost position gets a department this way: for anybody else an "
                            "org admin proposes it in the application")
    d = s.scalar(select(Department).where(Department.code == code).with_for_update(key_share=True)
                 .execution_options(populate_existing=True))
    if d is None or not d.active:
        raise RuleViolation("department must be the code of an active department")
    if d.head_user_id == u.id:
        raise RuleViolation("that person already heads this department")
    old, d.head_user_id = d.head_user_id, u.id
    s.flush()
    _log_as(s, "org.department.head_set", "department", d.id, old_head_user_id=old, head_user_id=u.id)
    return d
