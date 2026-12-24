"""The organisation's structure (MVP-4 slice 13b; ADR 0012 (1), OC-1, OC-2, OC-5; R-154, R-158). Mode ``test``:
synthetic people and positions only. Changes at the same moment and the migration are in ``tests/test_postgres.py``.

The structure used here (titles are free text; the code knows none)::

    top   "Position T"   held by md; approves technical connections
     ├ b  "Position B"   held by eng_head; approves
     │  └ c "Position C" held by eng_pm; proposes
     └ d  "Position D"   vacant

``viewer`` and ``qa_head`` are org admins who hold nothing.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import qms_os
from qms_os.auth import service as AS
from qms_os.db import make_sessionmaker
from qms_os.models import (
    ORG_ADMIN,
    AuditEvent,
    Holiday,
    OrgPosition,
    OrgPositionDeputy,
    OrgPositionHolder,
    OrgPositionPower,
    OrgReportingLine,
    OrgStructure,
    OrgStructureChange,
    PlatformPermission,
    User,
    UserCredential,
)
from qms_os.services import access as ACC
from qms_os.services.common import AuditedRefusal, RuleViolation
from qms_os.structure import cli as CLI
from qms_os.structure import operator as OP
from qms_os.structure import rules as R
from qms_os.structure import service as S
from qms_superadmin import access_segregation

BASE = "/api/v1/org/structure"
ADMIN, ADMIN2, TOP = "viewer", "qa_head", "md"
TC = R.TECHNICAL_CONNECTION
START = datetime(2026, 3, 2, 10, 30, tzinfo=UTC)                    # a Monday
LIMITS = {"step_limit_days": 3, "use_limit_days": 7, "working_week": "1111100", "time_zone": "UTC"}
UTC_ZONE = ZoneInfo("UTC")


def mail(local: str) -> str:
    return f"{local}@fixture-org.example"


def row(key: str, above: str | None, holder: str | None, *powers: str, department: str | None = None) -> dict:
    return {"key": key, "title": f"Position {key.upper()}", "department": department, "above": above,
            "step_limit_days": None, "holder": mail(holder) if holder else None, "powers": list(powers)}


DOCUMENT = {"positions": [row("c", "b", "eng_pm", f"propose {TC}"), row("t", None, TOP, f"approve {TC}"),
                          row("b", "t", "eng_head", f"approve {TC}", department="eng"), row("d", "t", None)]}


class Now:
    """The one clock of the structure's modules in these tests."""
    def __init__(self):
        self.at = START

    def __call__(self) -> datetime:
        return self.at

    def to(self, *when: int) -> None:
        self.at = datetime(*when, tzinfo=UTC)


@pytest.fixture
def now(monkeypatch):
    n = Now()
    for target in ("qms_os.timeutil", "qms_os.structure.service", "qms_os.structure.operator",
                   "qms_os.structure.cli", "qms_superadmin.access_segregation", "qms_os.connectors.service",
                   "qms_os.connectors.authority"):
        monkeypatch.setattr(f"{target}.utcnow", n)
    return n


@pytest.fixture
def org(api, engine, now):
    """The API with the structure above, its limits and two org admins."""
    return _org(api, engine, DOCUMENT | {"limits": LIMITS})


@pytest.fixture
def bare(api, engine, now):
    """The same without limits, and so without a time zone."""
    return _org(api, engine, DOCUMENT)


def _org(api, engine, document):
    with make_sessionmaker(engine)() as s:
        for who in (ADMIN, ADMIN2):
            s.add(PlatformPermission(user_id=api.users[who], permission=ORG_ADMIN))
        OP.first_structure(s, document)
        s.commit()
    return api


@pytest.fixture
def pos(request, engine) -> dict[str, int]:
    request.getfixturevalue("bare" if "bare" in request.fixturenames else "org")
    with make_sessionmaker(engine)() as s:
        return {p.title.split()[-1].lower(): p.id for p in s.scalars(select(OrgPosition))}


# ---------- helpers ----------

def propose(org, kind: str, who: str = ADMIN, **fields):
    return org.as_(who).post(f"{BASE}/changes", {"kind": kind, "fields": fields})


def version(engine) -> int:
    with make_sessionmaker(engine)() as s:
        return s.get(OrgStructure, 1).version


def approve(org, engine, c: dict, who: str = TOP, **body):
    return org.as_(who).post(f"{BASE}/changes/{c['id']}/approve",
                             {"digest": c["digest"], "expected_version": version(engine), **body})


def ok(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


def done(org, engine, kind: str, who: str = ADMIN, **fields) -> dict:
    return ok(approve(org, engine, ok(propose(org, kind, who, **fields))))


def refused(r, status: int, reason: str | None) -> None:
    assert (r.status_code, r.json().get("reason")) == (status, reason), r.text


def holder_fields(position_id: int, person_id: int, starts_on=None, ends_on=None, replaces=False) -> dict:
    return {"position_id": position_id, "person_id": person_id, "starts_on": starts_on, "ends_on": ends_on,
            "replaces_current": replaces}


def deputy_fields(position_id: int, person_id: int, ends_on="2026-03-10", starts_on=None) -> dict:
    return {"position_id": position_id, "person_id": person_id, "starts_on": starts_on, "ends_on": ends_on}


def position_fields(above: int, title="Position N", department=None, own=None) -> dict:
    return {"title": title, "department_id": department, "above_id": above, "step_limit_days": own}


def events(engine) -> list[AuditEvent]:
    with make_sessionmaker(engine)() as s:
        return list(s.scalars(select(AuditEvent).where(AuditEvent.action.startswith("org.structure."))
                              .order_by(AuditEvent.id)))


def snapshot(engine) -> str:
    """Every row of the structure's tables, to show that a refusal changed nothing."""
    with make_sessionmaker(engine)() as s:
        return repr([[tuple(r) for r in s.execute(select(m.__table__).order_by(m.__table__.c.id))] for m in (
            OrgStructure, OrgPosition, OrgReportingLine, OrgPositionHolder, OrgPositionDeputy, OrgPositionPower)])


def tree(org, who: str = ADMIN) -> dict[str, dict]:
    return {p["title"].split()[-1].lower(): p for p in ok(org.as_(who).get(BASE))["positions"]}


# ---------- the usual way ----------

def test_an_org_admin_proposes_and_the_topmost_holder_approves(org, engine, pos):
    before = snapshot(engine)
    c = ok(propose(org, "add_position", **position_fields(pos["d"], department=1, own=2)))
    assert snapshot(engine) == before and c["status"] == "proposed" and re.fullmatch("[0-9a-f]{64}", c["digest"])
    out = ok(approve(org, engine, c))
    assert (out["status"], out["decided_by_id"]) == ("approved", org.users[TOP])
    p = tree(org)["n"]
    assert (p["above_id"], p["depth"], p["vacant"], p["step_limit_days"], p["department_id"]) == (pos["d"], 2, True, 2,
                                                                                                 1)
    assert version(engine) == 2
    made = events(engine)[-2:]
    assert [(e.action, e.actor_id, e.actor_kind) for e in made] == [
        ("org.structure.proposed", org.users[ADMIN], "human"), ("org.structure.approved", org.users[TOP], "human")]
    assert made[1].detail == {"kind": "add_position", "position_id": p["id"], "digest": c["digest"], "version": 2}


def test_the_structure_is_an_indented_list_and_a_vacant_position_is_marked(org):
    out = ok(org.as_(ADMIN).get(BASE))
    assert [(p["title"][-1], p["depth"], p["vacant"]) for p in out["positions"]] == [
        ("T", 0, False), ("B", 1, False), ("C", 2, False), ("D", 1, True)]
    assert out["positions"][1]["holder"] == {"id": org.users["eng_head"], "name": "Fixture Engineering Head"}
    assert (out["version"], out["limits"], out["suggested"]) == (1, LIMITS, {"step_limit_days": 3, "use_limit_days": 7})


def test_every_kind_of_change_is_applied(org, engine, pos, now):
    u = org.users
    done(org, engine, "update_position", position_id=pos["d"], title="Position X", department_id=None,
         step_limit_days=5)
    done(org, engine, "move_position", position_id=pos["d"], above_id=pos["c"])
    done(org, engine, "add_holder", **holder_fields(pos["d"], u["it_head"]))
    done(org, engine, "add_deputy", **deputy_fields(pos["d"], u["qa_auditor"]))
    done(org, engine, "add_power", position_id=pos["d"], action="approve", subject=TC)
    x = tree(org)["x"]
    assert (x["depth"], x["step_limit_days"], x["holder"]["id"], x["deputies"][0]["id"], x["powers"]) == (
        3, 5, u["it_head"], u["qa_auditor"], [f"approve {TC}"])
    now.at += timedelta(hours=1)
    detail = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['d']}"))
    done(org, engine, "end_deputy", position_id=pos["d"], deputy_id=detail["deputies"][0]["id"])
    done(org, engine, "set_limits", **LIMITS)
    done(org, engine, "set_holidays", add=[{"day": "2026-04-01", "name": "Fixture day"}], remove=["2026-03-10"])
    out = ok(org.as_(ADMIN).get(BASE))
    assert out["limits"] == LIMITS and tree(org)["x"]["deputies"] == []
    days = [h["day"] for h in out["holidays"]]
    assert "2026-04-01" in days and "2026-03-10" not in days
    done(org, engine, "close_position", position_id=pos["d"])
    assert "x" not in tree(org)
    detail = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['d']}"))
    assert detail["closed_at"] is not None
    assert {r["state"] for k in ("lines", "holders", "deputies", "powers") for r in detail[k]} == {"ended"}
    assert version(engine) == 10


def test_a_removed_holiday_no_longer_counts_and_its_row_stays(org, engine):
    from qms_os.services.common import holidays

    done(org, engine, "set_holidays", add=[], remove=["2026-03-10"])
    with make_sessionmaker(engine)() as s:
        assert date(2026, 3, 10) not in holidays(s)
        assert s.scalar(select(Holiday.removed_at).where(Holiday.day == date(2026, 3, 10))) is not None
        count = s.scalar(select(func.count()).select_from(Holiday))
    done(org, engine, "set_holidays", add=[{"day": "2026-03-10", "name": "Fixture again"}], remove=[])
    with make_sessionmaker(engine)() as s:
        assert date(2026, 3, 10) in holidays(s) and s.scalar(select(func.count()).select_from(Holiday)) == count
    refused(propose(org, "set_holidays", add=[{"day": "2026-03-10", "name": "Twice"}], remove=[]), 409, "conflict")
    refused(propose(org, "set_holidays", add=[], remove=["2026-03-11"]), 409, "conflict")


# ---------- loops, and one topmost position ----------

def test_a_line_that_would_make_a_loop_is_refused(org, engine, pos):
    before = snapshot(engine)
    for above in ("b", "c"):                                        # itself, and one below it
        refused(propose(org, "move_position", position_id=pos["b"], above_id=pos[above]), 409, "loop")
    e = ok(propose(org, "add_position", **position_fields(pos["c"], "Position E")))
    ok(approve(org, engine, e))
    e_id = tree(org)["e"]["id"]
    refused(propose(org, "move_position", position_id=pos["b"], above_id=e_id), 409, "loop")       # two levels down
    assert "Position E" not in before


def test_two_changes_that_are_each_fine_do_not_make_a_loop_together(org, engine, pos):
    """Both are proposed first; the one approved second is checked against the first."""
    one = ok(propose(org, "move_position", position_id=pos["b"], above_id=pos["d"]))
    two = ok(propose(org, "move_position", position_id=pos["d"], above_id=pos["b"]))
    ok(approve(org, engine, one))
    after = snapshot(engine)
    refused(approve(org, engine, two), 409, "loop")
    assert snapshot(engine) == after


def test_there_is_one_topmost_position(org, engine, pos):
    with make_sessionmaker(engine)() as s:
        s.add(OrgPosition(title="Position Z", topmost=True, created_at=START))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
        with pytest.raises(IntegrityError):
            s.execute(text("UPDATE org_positions SET closed_at = :t WHERE topmost"), {"t": START})
    two = {"positions": [row("a", None, TOP), row("b", None, None)]}
    none = {"positions": [row("a", "b", TOP), row("b", "a", None)]}
    loop = {"positions": [row("t", None, TOP), row("a", "b", None), row("b", "a", None)]}
    for document, message in ((two, "exactly one"), (none, "exactly one"), (loop, "loop")):
        with pytest.raises(RuleViolation, match=message):
            OP._order(document["positions"])


def test_the_topmost_position_is_changed_only_by_the_operator(org, engine, pos):
    before = snapshot(engine)
    t, u = pos["t"], org.users
    for kind, f in (("move_position", {"position_id": t, "above_id": pos["b"]}), ("close_position", {"position_id": t}),
                    ("update_position", {"position_id": t, "title": "Other", "department_id": None,
                                         "step_limit_days": None}),
                    ("add_holder", holder_fields(t, u["it_head"], replaces=True)),
                    ("add_deputy", deputy_fields(t, u["it_head"])),
                    ("add_power", {"position_id": t, "action": "propose", "subject": TC})):
        refused(propose(org, kind, **f), 403, "topmost")
    detail = ok(org.as_(ADMIN).get(f"{BASE}/positions/{t}"))
    refused(org.as_(ADMIN).post(f"{BASE}/holdings/{detail['holders'][0]['id']}/end"), 403, "topmost")
    refused(org.as_(ADMIN).post(f"{BASE}/powers/{detail['powers'][0]['id']}/end"), 403, "topmost")
    assert snapshot(engine) == before


# ---------- who may propose and approve ----------

def test_only_the_topmost_holder_decides_and_never_the_proposer(org, engine, pos):
    c = ok(propose(org, "close_position", position_id=pos["d"]))
    refused(approve(org, engine, c, ADMIN), 403, None)                                    # holds no position at all
    refused(approve(org, engine, c, "eng_head"), 403, "not_topmost_holder")
    with make_sessionmaker(engine)() as s:                                                # an org admin at the top
        s.add(PlatformPermission(user_id=org.users[TOP], permission=ORG_ADMIN))
        s.commit()
    own = ok(propose(org, "set_limits", TOP, **LIMITS))
    refused(approve(org, engine, own), 403, "self")
    refused(org.as_(TOP).post(f"{BASE}/changes/{own['id']}/reject", {"digest": own["digest"], "reason": "x"}), 403,
            "self")
    ok(approve(org, engine, c))


def test_self_approval_through_another_position_or_as_deputy_is_refused(org, engine, pos):
    """The proposer is a person, whatever they hold: a second position, or standing in for the topmost one."""
    c = ok(propose(org, "close_position", position_id=pos["d"]))
    with make_sessionmaker(engine)() as s:
        OP.add_deputy(s, mail(ADMIN), None, "2026-03-10")
        s.commit()
    refused(approve(org, engine, c, ADMIN), 403, None)                       # a deputy is not a holder: no access
    done(org, engine, "add_holder", ADMIN2, **holder_fields(pos["d"], org.users[ADMIN]))    # and a second position
    refused(approve(org, engine, c, ADMIN), 403, "self")
    with make_sessionmaker(engine)() as s:
        OP.end_deputy(s, mail(ADMIN))
        OP.set_holder(s, mail(ADMIN))                                        # even as the topmost holder themselves
        s.commit()
    refused(approve(org, engine, c, ADMIN), 403, "self")


def test_a_deputy_of_the_topmost_position_does_not_decide(org, engine, pos):
    c = ok(propose(org, "close_position", position_id=pos["d"]))
    with make_sessionmaker(engine)() as s:
        OP.add_deputy(s, mail("eng_head"), None, "2026-03-10")               # who also holds position B
        s.commit()
    refused(approve(org, engine, c, "eng_head"), 403, "not_topmost_holder")
    refused(org.as_("eng_head").post(f"{BASE}/changes/{c['id']}/reject", {"digest": c["digest"], "reason": "x"}), 403,
            "not_topmost_holder")


def test_nobody_proposes_a_change_to_their_own_position_or_line(org, engine, pos):
    """eng_pm holds C under B; as an org admin they may change neither C nor B, nor put anything under C."""
    u = org.users
    with make_sessionmaker(engine)() as s:
        s.add(PlatformPermission(user_id=u["eng_pm"], permission=ORG_ADMIN))
        s.commit()
    before = snapshot(engine)
    for kind, f in (("update_position", {"position_id": pos["c"], "title": "Mine", "department_id": None,
                                         "step_limit_days": 30}),
                    ("add_power", {"position_id": pos["c"], "action": "approve", "subject": TC}),
                    ("move_position", {"position_id": pos["c"], "above_id": pos["t"]}),
                    ("add_holder", holder_fields(pos["b"], u["it_head"], replaces=True)),
                    ("add_deputy", deputy_fields(pos["b"], u["it_head"])),
                    ("add_position", position_fields(pos["c"])),
                    ("move_position", {"position_id": pos["d"], "above_id": pos["c"]})):
        refused(propose(org, kind, "eng_pm", **f), 403, "own_line")
    for kind, f in (("add_holder", holder_fields(pos["d"], u["eng_pm"])),
                    ("add_deputy", deputy_fields(pos["d"], u["eng_pm"]))):
        refused(propose(org, kind, "eng_pm", **f), 403, "names_self")
    detail = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['b']}"))
    refused(org.as_("eng_pm").post(f"{BASE}/holdings/{detail['holders'][0]['id']}/end"), 403, "own_line")
    refused(org.as_("eng_pm").post(f"{BASE}/powers/{detail['powers'][0]['id']}/end"), 403, "own_line")
    assert snapshot(engine) == before
    ok(propose(org, "update_position", "eng_pm", position_id=pos["d"], title="Not mine", department_id=None,
               step_limit_days=None))


def test_standing_in_or_a_later_term_counts_as_ones_own_position(org, engine, pos):
    done(org, engine, "add_deputy", **deputy_fields(pos["d"], org.users[ADMIN2], "2026-03-20", "2026-03-15"))
    refused(propose(org, "close_position", ADMIN2, position_id=pos["d"]), 403, "own_line")
    refused(propose(org, "move_position", ADMIN2, position_id=pos["c"], above_id=pos["d"]), 403, "own_line")


def test_a_position_may_not_be_taken_from_under_ones_own(org, engine, pos):
    """eng_pm holds C; moving E away from C, or from under a position below C, is a change to their own line."""
    done(org, engine, "add_position", **position_fields(pos["c"], "Position E"))
    e = tree(org)["e"]["id"]
    done(org, engine, "add_position", **position_fields(e, "Position F"))
    with make_sessionmaker(engine)() as s:
        s.add(PlatformPermission(user_id=org.users["eng_pm"], permission=ORG_ADMIN))
        s.commit()
    for moved in (e, tree(org)["f"]["id"]):
        refused(propose(org, "move_position", "eng_pm", position_id=moved, above_id=pos["d"]), 403, "own_line")


def _org_admin(org, engine, who: str) -> None:
    with make_sessionmaker(engine)() as s:
        s.add(PlatformPermission(user_id=org.users[who], permission=ORG_ADMIN))
        s.commit()


def test_an_org_admin_may_not_propose_closing_a_position_under_their_own(org, engine, pos):
    """eng_head holds B: closing C, directly under it, or E, further down, takes a position from under theirs."""
    _org_admin(org, engine, "eng_head")
    refused(propose(org, "close_position", "eng_head", position_id=pos["c"]), 403, "own_line")
    done(org, engine, "add_position", **position_fields(pos["c"], "Position E"))
    before = snapshot(engine)
    refused(propose(org, "close_position", "eng_head", position_id=tree(org)["e"]["id"]), 403, "own_line")
    assert snapshot(engine) == before and events(engine)[-1].action == "org.structure.refused"


def test_the_approver_may_not_close_a_position_under_their_own_second_position(org, engine, pos):
    """md, at the top, also holds D: closing E, directly under D, or F, further down, finds nobody to approve it."""
    done(org, engine, "add_position", **position_fields(pos["d"], "Position E"))
    done(org, engine, "add_position", **position_fields(pos["d"], "Position G"))
    done(org, engine, "add_position", **position_fields(tree(org)["g"]["id"], "Position F"))
    with make_sessionmaker(engine)() as s:
        S.add_holding(s, pos["d"], org.users[TOP], START, None)
        s.commit()
    before = snapshot(engine)
    for key in ("e", "f"):
        c = ok(propose(org, "close_position", position_id=tree(org)[key]["id"]))
        refused(approve(org, engine, c), 403, "own_line")
    assert snapshot(engine) == before


def test_closing_a_position_under_somebody_elses_still_works(org, engine, pos):
    """eng_head, who holds B, closes E under D; md, at the top, approves it, and also closing C under B."""
    _org_admin(org, engine, "eng_head")
    done(org, engine, "add_position", **position_fields(pos["d"], "Position E"))
    done(org, engine, "close_position", "eng_head", position_id=tree(org)["e"]["id"])
    done(org, engine, "close_position", position_id=pos["c"])
    assert set(tree(org)) == {"t", "b", "d"}


def test_an_org_admin_who_stands_in_at_the_top_proposes_nothing_under_it(org, engine, pos):
    """The exemption for the topmost position is the approver's only."""
    with make_sessionmaker(engine)() as s:
        OP.add_deputy(s, mail(ADMIN2), None, "2026-03-10")
        s.commit()
    refused(propose(org, "add_position", ADMIN2, **position_fields(pos["d"])), 403, "own_line")
    refused(propose(org, "move_position", ADMIN2, position_id=pos["c"], above_id=pos["t"]), 403, "own_line")


def test_the_approver_may_not_change_their_own_second_position(org, engine, pos):
    """md, at the top, also holds D: a change to D, or one that names md, needs somebody else, and there is nobody."""
    with make_sessionmaker(engine)() as s:
        S.add_holding(s, pos["d"], org.users[TOP], START, None)
        s.commit()
    c = ok(propose(org, "add_power", position_id=pos["d"], action="approve", subject=TC))
    refused(approve(org, engine, c), 403, "own_line")
    c = ok(propose(org, "add_position", **position_fields(pos["d"])))
    refused(approve(org, engine, c), 403, "own_line")
    c = ok(propose(org, "add_deputy", **deputy_fields(pos["b"], org.users[TOP])))
    refused(approve(org, engine, c), 403, "names_self")
    done(org, engine, "add_position", **position_fields(pos["b"]))           # under somebody else's: allowed


def test_an_account_admin_at_the_top_does_not_decide(org, engine, pos):
    c = ok(propose(org, "close_position", position_id=pos["d"]))
    with make_sessionmaker(engine)() as s:
        s.add(UserCredential(user_id=org.users[TOP], status="active", totp_enrolled_at=START))
        s.flush()
        AS.grant_account_admin(s, mail(TOP))
        s.commit()
    refused(approve(org, engine, c), 403, "it_admin")


def test_the_proposer_must_still_be_allowed_when_it_is_approved(org, engine, pos):
    one = ok(propose(org, "close_position", ADMIN2, position_id=pos["d"]))
    with make_sessionmaker(engine)() as s:
        S.add_holding(s, pos["d"], org.users[ADMIN2], START, None)           # the proposer now holds that position
        s.commit()
    refused(approve(org, engine, one), 403, "own_line")
    two = ok(propose(org, "set_limits", ADMIN2, **LIMITS))
    with make_sessionmaker(engine)() as s:
        s.scalar(select(PlatformPermission).where(PlatformPermission.user_id == org.users[ADMIN2])).revoked_at = START
        s.commit()
    refused(approve(org, engine, two), 409, "proposer_not_allowed")
    with make_sessionmaker(engine)() as s:
        assert {c.status for c in s.scalars(select(OrgStructureChange))} == {"proposed"}


def test_an_inactive_proposer_is_no_longer_allowed(org, engine, pos):
    c = ok(propose(org, "set_limits", ADMIN2, **LIMITS))
    with make_sessionmaker(engine)() as s:
        s.get(User, org.users[ADMIN2]).active = False
        s.commit()
    refused(approve(org, engine, c), 409, "proposer_not_allowed")


def test_the_digest_the_version_and_the_state_are_checked(org, engine, pos):
    c = ok(propose(org, "close_position", position_id=pos["d"]))
    other = ok(propose(org, "set_limits", **LIMITS))
    refused(approve(org, engine, c, digest=other["digest"]), 409, "digest_mismatch")
    refused(approve(org, engine, c, digest=c["digest"].upper()), 409, "digest_mismatch")
    ok(approve(org, engine, other))
    refused(approve(org, engine, c, expected_version=1), 409, "stale_version")
    out = ok(org.as_(TOP).post(f"{BASE}/changes/{c['id']}/reject", {"digest": c["digest"], "reason": "Not now"}))
    assert (out["status"], out["reason"]) == ("rejected", "Not now")
    refused(approve(org, engine, c), 409, "wrong_state")
    refused(org.as_(TOP).post(f"{BASE}/changes/{c['id']}/reject", {"digest": c["digest"], "reason": "x"}), 409,
            "wrong_state")
    assert "d" in tree(org)
    assert org.as_(TOP).post(f"{BASE}/changes/999/reject", {"digest": "0", "reason": "x"}).status_code == 404
    assert all("Not now" not in json.dumps(e.detail) for e in events(engine))


def test_a_stored_change_that_was_altered_is_not_approved(org, engine, pos):
    c = ok(propose(org, "set_limits", **LIMITS))
    with make_sessionmaker(engine)() as s:
        with pytest.raises(DBAPIError, match="immutable"):
            s.execute(text("UPDATE org_structure_changes SET change_json = '{}'"))
        s.rollback()
        if s.bind.dialect.name != "sqlite":
            return
        s.execute(text("DROP TRIGGER org_structure_changes_decided"))
        s.execute(text("UPDATE org_structure_changes SET change_json = replace(change_json, '1111100', '1111111')"))
        s.commit()
    refused(approve(org, engine, c), 409, "digest_mismatch")


# ---------- holders: one at a time, dates, history ----------

def test_overlapping_holders_are_refused(org, engine, pos):
    u, d = org.users, pos["d"]
    refused(propose(org, "add_holder", **holder_fields(pos["b"], u["it_head"])), 409, "overlap")
    done(org, engine, "add_holder", **holder_fields(d, u["it_head"], "2026-03-10", "2026-03-20"))
    for starts, ends in ((None, None), (None, "2026-03-10"), ("2026-03-20", None), ("2026-03-12", "2026-03-13")):
        refused(propose(org, "add_holder", **holder_fields(d, u["hr_head"], starts, ends)), 409, "overlap")
    done(org, engine, "add_holder", **holder_fields(d, u["hr_head"], None, "2026-03-09"))
    done(org, engine, "add_holder", **holder_fields(d, u["hr_head"], "2026-03-21"))
    refused(propose(org, "add_holder", **holder_fields(d, u["mkt_head"], "2027-01-01")), 409, "overlap")


def test_two_proposals_for_the_same_vacant_position_give_one_holder(org, engine, pos):
    one = ok(propose(org, "add_holder", **holder_fields(pos["d"], org.users["it_head"])))
    two = ok(propose(org, "add_holder", **holder_fields(pos["d"], org.users["hr_head"])))
    ok(approve(org, engine, one))
    refused(approve(org, engine, two), 409, "overlap")
    assert tree(org)["d"]["holder"]["id"] == org.users["it_head"]


def test_a_replacement_ends_the_current_holding_and_keeps_it(org, engine, pos, now):
    u = org.users
    refused(propose(org, "add_holder", **holder_fields(pos["d"], u["it_head"], replaces=True)), 409, "conflict")
    refused(propose(org, "add_holder", **holder_fields(pos["b"], u["eng_head"], replaces=True)), 409, "conflict")
    now.to(2026, 3, 4, 9)
    done(org, engine, "add_holder", **holder_fields(pos["b"], u["it_head"], replaces=True))
    rows = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['b']}"))["holders"]
    assert [(r["person_id"], r["state"]) for r in rows] == [(u["eng_head"], "ended"), (u["it_head"], "current")]
    assert rows[0]["ends_at"] == rows[1]["starts_at"]
    with make_sessionmaker(engine)() as s:                       # the past is answered from the dated rows
        assert R.holder(s, pos["b"], START).person_id == u["eng_head"]
        assert R.holder(s, pos["b"], now()).person_id == u["it_head"]


def test_a_holding_counts_from_its_first_moment_until_its_end(org, engine, pos):
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["it_head"], "2026-03-10", "2026-03-12"))
    first, end = datetime(2026, 3, 10, tzinfo=UTC), datetime(2026, 3, 13, tzinfo=UTC)
    tick = timedelta(microseconds=1)
    with make_sessionmaker(engine)() as s:
        held = [R.holder(s, pos["d"], at) is not None for at in (first - tick, first, end - tick, end)]
    assert held == [False, True, True, False]


def test_a_deputy_stops_counting_at_the_end_of_the_last_day(org, engine, pos, now):
    done(org, engine, "add_deputy", **deputy_fields(pos["b"], org.users["it_head"], "2026-03-03"))
    who = org.users["it_head"]
    with make_sessionmaker(engine)() as s:
        assert R.may(s, who, pos["b"], R.APPROVE, TC, datetime(2026, 3, 3, 23, 59, 59, tzinfo=UTC))
        assert not R.may(s, who, pos["b"], R.APPROVE, TC, datetime(2026, 3, 4, tzinfo=UTC))
    now.to(2026, 3, 4)
    assert tree(org)["b"]["deputies"] == []
    d = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['b']}"))["deputies"]
    assert [x["state"] for x in d] == ["ended"]
    refused(propose(org, "end_deputy", position_id=pos["b"], deputy_id=d[0]["id"]), 409, "conflict")


def test_a_deputy_is_somebody_else_with_a_last_day(org, engine, pos):
    u = org.users
    refused(propose(org, "add_deputy", **deputy_fields(pos["b"], u["eng_head"])), 409, "overlap")
    done(org, engine, "add_deputy", **deputy_fields(pos["b"], u["it_head"]))
    refused(propose(org, "add_deputy", **deputy_fields(pos["b"], u["it_head"], "2026-04-01")), 409, "overlap")
    refused(propose(org, "add_deputy", **deputy_fields(pos["b"], u["hr_head"], None)), 422, None)


def test_no_period_starts_in_the_past_or_has_ended_when_it_is_approved(org, engine, pos, now):
    u = org.users
    refused(propose(org, "add_holder", **holder_fields(pos["d"], u["it_head"], "2026-03-01")), 422, "expired")
    refused(propose(org, "add_deputy", **deputy_fields(pos["d"], u["it_head"], "2026-03-01")), 409, "expired")
    c = ok(propose(org, "add_deputy", **deputy_fields(pos["d"], u["it_head"], "2026-03-03")))
    late = ok(propose(org, "add_holder", **holder_fields(pos["d"], u["hr_head"], "2026-03-03")))
    now.to(2026, 3, 4, 8)
    refused(approve(org, engine, c), 409, "expired")
    ok(approve(org, engine, late))                               # it starts when it is approved, never before
    with make_sessionmaker(engine)() as s:
        assert R.holder(s, pos["d"], now()).starts_at == now()


def test_one_org_admin_ends_a_holding_or_a_power_at_once(org, engine, pos, now):
    now.at += timedelta(hours=1)
    detail = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['b']}"))
    out = ok(org.as_(ADMIN).post(f"{BASE}/holdings/{detail['holders'][0]['id']}/end"))
    assert out["holders"][0]["state"] == "ended" and tree(org)["b"]["vacant"]
    ok(org.as_(ADMIN).post(f"{BASE}/powers/{detail['powers'][0]['id']}/end"))
    assert tree(org)["b"]["powers"] == [] and version(engine) == 3
    assert [e.action for e in events(engine)[-2:]] == ["org.structure.holding_ended", "org.structure.power_ended"]
    refused(org.as_(ADMIN).post(f"{BASE}/holdings/{detail['holders'][0]['id']}/end"), 409, "conflict")
    assert org.as_(ADMIN).post(f"{BASE}/holdings/999/end").status_code == 404


def test_a_deactivated_person_leaves_the_position_vacant_and_ends_nothing(org, engine, pos):
    with make_sessionmaker(engine)() as s:
        s.get(User, org.users["eng_head"]).active = False
        s.commit()
        assert R.holder(s, pos["b"], START) is None
        assert not R.may(s, org.users["eng_head"], pos["b"], R.APPROVE, TC, START)
        assert R.held_by(s, org.users["eng_head"], START) == set()
        assert s.scalar(select(OrgPositionHolder.closed_at).where(OrgPositionHolder.position_id == pos["b"])) is None
    b = tree(org)["b"]
    assert b["vacant"] and b["holding_open"] and not tree(org)["d"]["holding_open"]      # so it can be replaced
    refused(propose(org, "add_holder", **holder_fields(pos["b"], org.users["it_head"])), 409, "overlap")
    done(org, engine, "add_holder", **holder_fields(pos["b"], org.users["it_head"], replaces=True))
    refused(propose(org, "add_holder", **holder_fields(pos["d"], org.users["eng_head"])), 422, "conflict")


def test_closed_history_cannot_be_edited_or_deleted(org, engine, pos, now):
    u = org.users
    done(org, engine, "add_deputy", **deputy_fields(pos["b"], u["it_head"]))
    now.at += timedelta(hours=1)
    c = ok(propose(org, "add_holder", **holder_fields(pos["b"], u["hr_head"], replaces=True)))
    ok(approve(org, engine, c))
    done(org, engine, "move_position", position_id=pos["d"], above_id=pos["b"])
    done(org, engine, "close_position", position_id=pos["d"])
    statements = ["DELETE FROM org_structure", f"UPDATE org_positions SET title = 'x' WHERE id = {pos['d']}"]
    for t in ("org_positions", "org_reporting_lines", "org_position_holders", "org_position_deputies",
              "org_position_powers", "org_structure_changes"):
        statements.append(f"DELETE FROM {t}")
    for t, other in (("org_reporting_lines", f"above_id = {pos['c']}"), ("org_position_holders", "person_id = 1"),
                     ("org_position_deputies", "person_id = 1"), ("org_position_powers", "action = 'propose'")):
        statements += [f"UPDATE {t} SET {other} WHERE closed_at IS NULL",
                       f"UPDATE {t} SET closed_at = '2026-03-02 12:00:00', starts_at = '2020-01-01 00:00:00' "
                       "WHERE closed_at IS NULL"]
    for t in ("org_reporting_lines", "org_position_holders"):
        statements += [f"UPDATE {t} SET closed_at = NULL WHERE closed_at IS NOT NULL",
                       f"UPDATE {t} SET closed_at = '2026-03-02 12:00:00' WHERE closed_at IS NOT NULL"]
    statements += ["UPDATE org_position_holders SET ends_at = '2030-01-01 00:00:00' WHERE closed_at IS NULL",
                   "UPDATE org_structure_changes SET status = 'rejected', reason = 'x' WHERE status = 'approved'"]
    before = snapshot(engine)
    for q in statements:
        with make_sessionmaker(engine)() as s, pytest.raises(DBAPIError, match="immutable"):
            s.execute(text(q))
    assert snapshot(engine) == before


# ---------- the form of a change ----------

@pytest.mark.parametrize("kind, fields", [
    ("rename_everything", {}),
    ("close_position", {}),
    ("close_position", {"position_id": 1, "force": True}),
    ("close_position", {"position_id": "1"}),
    ("close_position", {"position_id": True}),
    ("add_position", {"title": "  ", "department_id": None, "above_id": 1, "step_limit_days": None}),
    ("add_position", {"title": "x" * 121, "department_id": None, "above_id": 1, "step_limit_days": None}),
    ("add_position", {"title": "two\nlines", "department_id": None, "above_id": 1, "step_limit_days": None}),
    ("add_position", {"title": "N", "department_id": None, "above_id": 1, "step_limit_days": 0}),
    ("add_position", {"title": "N", "department_id": None, "above_id": 1, "step_limit_days": 31}),
    ("set_limits", {**LIMITS, "step_limit_days": None}),
    ("set_limits", {**LIMITS, "use_limit_days": 31}),
    ("set_limits", {**LIMITS, "use_limit_days": 1.5}),
    ("set_limits", {**LIMITS, "working_week": "0000000"}),
    ("set_limits", {**LIMITS, "working_week": "11111"}),
    ("set_limits", {**LIMITS, "working_week": "MTWTF00"}),
    ("set_holidays", {"add": [], "remove": []}),
    ("set_holidays", {"add": [{"day": "2026-02-30", "name": "x"}], "remove": []}),
    ("set_holidays", {"add": [{"day": "20260401", "name": "x"}], "remove": []}),
    ("set_holidays", {"add": [{"day": "2026-04-01", "name": "x"}], "remove": ["2026-04-01"]}),
    ("add_holder", {"position_id": 1, "person_id": 1, "starts_on": "2026-04-01", "ends_on": None,
                    "replaces_current": True}),
    ("add_holder", {"position_id": 1, "person_id": 1, "starts_on": None, "ends_on": None, "replaces_current": 1}),
    ("add_power", {"position_id": 1, "action": "delete", "subject": TC}),
    ("add_power", {"position_id": 1, "action": "approve", "subject": "document"}),
])
def test_a_malformed_change_is_refused_and_stores_nothing(org, engine, kind, fields):
    refused(propose(org, kind, **fields), 422, None)
    with make_sessionmaker(engine)() as s:
        assert s.scalar(select(func.count()).select_from(OrgStructureChange)) == 0


def test_a_change_names_things_that_exist(org, engine, pos):
    u, b = org.users, pos["b"]
    for kind, f in (("close_position", {"position_id": 999}), ("add_position", position_fields(999)),
                    ("add_position", position_fields(b, department=999)), ("add_holder", holder_fields(pos["d"], 999)),
                    ("end_deputy", {"position_id": b, "deputy_id": 999})):
        refused(propose(org, kind, **f), 422, "conflict")
    refused(propose(org, "close_position", position_id=b), 409, "conflict")               # C still reports to it
    refused(propose(org, "move_position", position_id=b, above_id=pos["t"]), 409, "conflict")      # already there
    refused(propose(org, "add_power", position_id=b, action="approve", subject=TC), 409, "conflict")
    done(org, engine, "close_position", position_id=pos["d"])
    refused(propose(org, "add_holder", **holder_fields(pos["d"], u["it_head"])), 409, "position_closed")
    refused(propose(org, "add_position", **position_fields(pos["d"])), 409, "position_closed")


def test_without_a_structure_nothing_can_be_proposed(api, engine, now):
    with make_sessionmaker(engine)() as s:
        s.add(PlatformPermission(user_id=api.users[ADMIN], permission=ORG_ADMIN))
        s.commit()
    r = propose(api, "set_limits", **LIMITS)
    assert r.status_code == 422 and "operator" in r.json()["detail"]
    out = ok(api.as_(ADMIN).get(BASE))
    assert (out["version"], out["positions"], out["limits"]) == (0, [], None)


# ---------- time limits and working days ----------

def test_a_missing_time_limit_is_refused_and_never_defaulted(bare, engine, pos):
    org = bare
    assert ok(org.as_(ADMIN).get(BASE))["limits"] is None
    with make_sessionmaker(engine)() as s:
        with pytest.raises(R.LimitsNotSet):
            R.limits(s)
        assert R.LimitsNotSet.reason == "limits_not_set"
    done(org, engine, "update_position", position_id=pos["b"], title="Position B", department_id=None,
         step_limit_days=9)
    with make_sessionmaker(engine)() as s, pytest.raises(R.LimitsNotSet):
        R.step_days(s, pos["b"])                                 # its own limit does not replace the organisation's
    with make_sessionmaker(engine)() as s:                       # a limit without a working week cannot be stored
        with pytest.raises(IntegrityError):
            s.execute(text("UPDATE org_structure SET step_limit_days = 3, use_limit_days = 7"))
    done(org, engine, "set_limits", **LIMITS)
    with make_sessionmaker(engine)() as s:
        assert (R.step_days(s, pos["b"]), R.step_days(s, pos["c"]), R.limits(s).use_days) == (9, 3, 7)
        assert date(2026, 3, 10) in R.limits(s).holidays


@pytest.mark.parametrize("start, days, week, off, end", [
    ((2026, 3, 2, 10, 30), 3, "1111100", [], (2026, 3, 5, 10, 30)),                # Monday to Thursday
    ((2026, 3, 5, 10, 30), 3, "1111100", [], (2026, 3, 10, 10, 30)),               # over a weekend
    ((2026, 3, 5, 10, 30), 3, "1111100", [(2026, 3, 10)], (2026, 3, 11, 10, 30)),  # and over a holiday
    ((2026, 3, 6, 10, 30), 1, "1111100", [(2026, 3, 9)], (2026, 3, 10, 10, 30)),   # Friday, Monday is a holiday
    ((2026, 3, 7, 10, 30), 1, "1111100", [], (2026, 3, 10, 0, 0)),                 # on a Saturday: from Monday 00:00
    ((2026, 3, 10, 8, 0), 1, "1111100", [(2026, 3, 10)], (2026, 3, 12, 0, 0)),     # on a holiday: from the 11th
    ((2026, 3, 5, 10, 30), 1, "1111001", [], (2026, 3, 8, 10, 30)),                # free on Friday and Saturday
    ((2026, 3, 5, 10, 30), 2, "1111111", [], (2026, 3, 7, 10, 30)),                # no free day
    ((2026, 3, 2, 10, 30), 2, "1000000", [], (2026, 3, 16, 10, 30)),               # Mondays only
])
def test_working_day_limits(start, days, week, off, end):
    assert R.working_deadline(datetime(*start, tzinfo=UTC), days, week, {date(*d) for d in off}, UTC_ZONE) == datetime(
        *end, tzinfo=UTC)


def test_steps_one_after_the_other_equal_one_long_step():
    """The next step starts when the last one ran out (R-155), so nothing is gained or lost between them."""
    off = {date(2026, 3, 10)}
    for hours in range(0, 240, 7):
        start = START + timedelta(hours=hours)
        for zone in (UTC_ZONE, ZoneInfo("Asia/Tokyo"), ZoneInfo("America/New_York")):
            two = R.working_deadline(R.working_deadline(start, 2, "1111100", off, zone), 3, "1111100", off, zone)
            assert two == R.working_deadline(start, 5, "1111100", off, zone), (start, zone)


def test_a_calendar_without_working_days_is_refused():
    every = {date(2026, 1, 1) + timedelta(days=i) for i in range(R.MAX_SEARCH_DAYS + 400)}
    with pytest.raises(RuleViolation, match="too few working days"):
        R.working_deadline(START, 1, "1111100", every, UTC_ZONE)


# ---------- the organisation's time zone (MVP-4 slice 14a; R-160) ----------

def test_a_day_is_a_day_in_the_organisations_time_zone(org, engine, pos, now):
    """From the first moment of the first day to the end of the last one, there; a time that is stored stays."""
    done(org, engine, "add_deputy", **deputy_fields(pos["b"], org.users["it_head"], "2026-03-04"))
    done(org, engine, "set_limits", **{**LIMITS, "time_zone": "Asia/Tokyo"})
    done(org, engine, "add_deputy", **deputy_fields(pos["d"], org.users["it_head"], "2026-03-28", "2026-03-27"))
    done(org, engine, "set_limits", **{**LIMITS, "time_zone": "Europe/Paris"})
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["it_head"], "2026-03-29", "2026-03-29"))
    with make_sessionmaker(engine)() as s:
        old, tokyo = s.scalars(select(OrgPositionDeputy).order_by(OrgPositionDeputy.id))
        assert old.ends_at == datetime(2026, 3, 5, tzinfo=UTC)
        assert (tokyo.starts_at, tokyo.ends_at) == (datetime(2026, 3, 26, 15, tzinfo=UTC),
                                                    datetime(2026, 3, 28, 15, tzinfo=UTC))
        h = s.scalar(select(OrgPositionHolder).where(OrgPositionHolder.position_id == pos["d"]))
        # the day on which the clock is put forward has 23 hours
        assert h.starts_at == datetime(2026, 3, 28, 23, tzinfo=UTC)
        assert h.ends_at == datetime(2026, 3, 29, 22, tzinfo=UTC)


def test_today_is_the_day_there(org, engine, pos, now):
    done(org, engine, "set_limits", **{**LIMITS, "time_zone": "Asia/Tokyo"})
    now.to(2026, 3, 2, 16)                                       # already 3 March there
    fields = holder_fields(pos["d"], org.users["it_head"], "2026-03-02")
    refused(propose(org, "add_holder", **fields), 422, "expired")
    ok(propose(org, "add_holder", **{**fields, "starts_on": "2026-03-03"}))


def test_without_a_time_zone_no_change_with_a_date_is_made(bare, engine, pos):
    org, it = bare, bare.users["it_head"]
    refused(propose(org, "add_deputy", **deputy_fields(pos["b"], it)), 409, "limits_not_set")
    refused(propose(org, "add_holder", **holder_fields(pos["d"], it, "2026-03-03")), 409, "limits_not_set")
    refused(propose(org, "add_holder", **holder_fields(pos["d"], it, None, "2026-03-03")), 409, "limits_not_set")
    with make_sessionmaker(engine)() as s, pytest.raises(S.Conflict) as e:
        OP.add_deputy(s, mail("it_head"), None, "2026-03-31")
    assert e.value.reason == "limits_not_set"
    done(org, engine, "add_holder", **holder_fields(pos["d"], it))                # one from now on needs no day
    done(org, engine, "set_limits", **LIMITS)
    done(org, engine, "add_deputy", **deputy_fields(pos["b"], it))


@pytest.mark.parametrize("name", ["Europe/Paris", "UTC", "America/Argentina/Buenos_Aires", "Asia/Kolkata"])
def test_a_named_time_zone_is_kept_as_it_is(org, engine, name):
    done(org, engine, "set_limits", **{**LIMITS, "time_zone": name})
    with make_sessionmaker(engine)() as s:
        assert (R.zone(s).key, R.limits(s).time_zone) == (name, name)


@pytest.mark.parametrize("name", [None, "", "localtime", "Local", "CET", "EST", "GMT", "+01:00", "UTC+1", "utc",
                                  "europe/paris", "Europe/Nowhere", "../etc/localtime", "posixrules", 1, ["UTC"],
                                  "Europe/Paris ", "/Europe/Paris"])
def test_a_name_that_is_not_one_time_zone_is_refused(org, name):
    r = propose(org, "set_limits", **{**LIMITS, "time_zone": name})
    assert r.status_code == 422 and "time_zone" in r.json()["detail"], name


def test_limits_proposed_before_there_was_a_time_zone_are_proposed_again(org, engine):
    f = {k: v for k, v in LIMITS.items() if k != "time_zone"}
    with make_sessionmaker(engine)() as s:
        s.add(OrgStructureChange(kind="set_limits", change_json=S.dumps(f), base_version=1, status="proposed",
                                 digest=S._digest("set_limits", f, 1), proposed_by_id=org.users[ADMIN],
                                 proposed_at=START))
        s.commit()
        c = {"id": s.scalar(select(OrgStructureChange.id)), "digest": S._digest("set_limits", f, 1)}
    refused(approve(org, engine, c), 409, "conflict")
    with make_sessionmaker(engine)() as s:
        assert R.limits(s).time_zone == "UTC"


def test_the_database_keeps_a_time_zone_with_its_limits(bare, engine):
    with make_sessionmaker(engine)() as s, pytest.raises(IntegrityError):
        s.execute(text("UPDATE org_structure SET time_zone = 'UTC'"))


# ---------- the three questions ----------

def test_who_is_above_and_what_a_position_may_do(org, engine, pos):
    u = org.users
    with make_sessionmaker(engine)() as s:
        assert R.above(s, pos["c"]) == [pos["b"], pos["t"]] and R.above(s, pos["t"]) == []
        assert R.may(s, u["eng_pm"], pos["c"], R.PROPOSE, TC, START)
        assert not R.may(s, u["eng_pm"], pos["c"], R.APPROVE, TC, START)     # the position may only propose
        assert not R.may(s, u["eng_pm"], pos["b"], R.APPROVE, TC, START)     # and it is not their position
        assert R.may(s, u["eng_head"], pos["b"], R.APPROVE, TC, START)
    done(org, engine, "add_deputy", **deputy_fields(pos["c"], u["it_head"]))
    done(org, engine, "add_power", position_id=pos["c"], action="approve", subject=TC)
    with make_sessionmaker(engine)() as s:
        assert not R.may(s, u["it_head"], pos["c"], R.PROPOSE, TC, START)    # a deputy never proposes
        assert R.may(s, u["it_head"], pos["c"], R.APPROVE, TC, START)
        OP.set_holder(s, mail("eng_pm"))
        assert not R.may(s, u["eng_pm"], pos["c"], R.PROPOSE, TC, START)     # nor whoever holds the topmost (OC-1)


def test_a_position_gives_no_read_and_no_quality_approval(org, engine, pos):
    """No module that decides access or a quality approval reads the structure."""
    package = Path(qms_os.__file__).parent
    readers = {p.relative_to(package).as_posix() for p in package.rglob("*.py")
               if re.search(r"from \.+structure|import .*OrgPosition|OrgReportingLine", p.read_text(encoding="utf-8"))
               and "structure/" not in p.as_posix()}
    assert readers == {"api/structure_routes.py", "api/deps.py", "api/auth_routes.py", "api/test_bootstrap_routes.py",
                       "models.py", "connectors/authority.py", "connectors/service.py"}    # technical connections only
    with make_sessionmaker(engine)() as s:
        before = ACC.preview(s, s.get(User, org.users["it_head"]))
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["it_head"]))
    with make_sessionmaker(engine)() as s:
        assert ACC.preview(s, s.get(User, org.users["it_head"])) == before


def test_the_code_knows_no_title():
    """ADR 0012: titles are the organisation's own data."""
    package = Path(qms_os.__file__).parent
    web = package.parents[1] / "admin-web" / "src"
    files = [*(package / "structure").glob("*.py"), package / "api" / "structure_routes.py", *web.glob("*tructure*")]
    assert len(files) > 6
    words = re.compile(r"managing director|chief \w+ officer|\b(cto|ceo|it administrator|department head)\b", re.I)
    assert [f.name for f in files if words.search(f.read_text(encoding="utf-8"))] == []


# ---------- who sees what; access ----------

def test_a_holder_sees_their_own_line_only(org, engine, pos):
    assert set(tree(org, "eng_pm")) == {"t", "b", "c"} and set(tree(org, "eng_head")) == {"t", "b"}
    assert set(tree(org, TOP)) == {"t", "b", "c", "d"}
    assert ok(org.as_("eng_pm").get(f"{BASE}/positions/{pos['b']}"))["title"] == "Position B"
    for who, p in (("eng_pm", pos["d"]), ("eng_head", pos["c"]), (ADMIN, 999)):
        r = org.as_(who).get(f"{BASE}/positions/{p}")
        assert (r.status_code, r.json()["detail"]) == (404, "position not found")
    assert org.as_("eng_head").get(f"{BASE}/changes").status_code == 403
    done(org, engine, "move_position", position_id=pos["c"], above_id=pos["d"])
    lines = ok(org.as_("eng_pm").get(f"{BASE}/positions/{pos['c']}"))["lines"]
    assert [ln["title"] for ln in lines] == [None, "Position D"]              # the earlier one is outside their view


def test_the_hints_for_the_screens_follow_the_rules(org):
    seen = {who: ok(org.as_(who).get(BASE)) for who in (ADMIN, TOP, "eng_head")}
    assert {who: (o["all"], o["may_propose"], o["may_decide"]) for who, o in seen.items()} == {
        ADMIN: (True, True, False), TOP: (True, False, True), "eng_head": (False, False, False)}


def test_the_changes_carry_names_but_no_address(org, engine, pos):
    ok(propose(org, "add_holder", **holder_fields(pos["d"], org.users["it_head"])))
    out = ok(org.as_(TOP).get(f"{BASE}/changes"))
    assert out["people"][str(org.users["it_head"])] == "Fixture IT Head" and len(out["changes"]) == 1
    assert "@" not in json.dumps(out) + json.dumps(ok(org.as_(ADMIN).get(BASE)))


def test_people_without_a_position_and_without_the_permission_get_nothing(org, pos):
    writes = [(f"{BASE}/changes", {"kind": "close_position", "fields": {"position_id": pos["d"]}}),
              (f"{BASE}/changes/1/approve", {"digest": "0", "expected_version": 1}),
              (f"{BASE}/changes/1/reject", {"digest": "0", "reason": "x"}), (f"{BASE}/holdings/1/end", None),
              (f"{BASE}/powers/1/end", None)]
    for who in ("ma", "it_head"):
        for url in (BASE, f"{BASE}/changes", f"{BASE}/positions/{pos['t']}"):
            assert org.as_(who).get(url).status_code == 403
        for url, body in writes:
            assert org.as_(who).post(url, body).status_code == 403
    for url, body in (writes[0], *writes[3:]):                                # a holder is no org admin
        assert org.as_(TOP).post(url, body).status_code == 403


def test_every_route_needs_a_fresh_step_up_and_a_person(org, pos):
    from qms_os.auth.testing import TestIdentityProvider

    for who in (ADMIN, TOP):
        for extra, status in (({"X-Test-Step-Up": "stale"}, 401), ({"X-Test-Principal-Kind": "agent"}, 403)):
            a = org.as_(who)
            a.h = {TestIdentityProvider.header: str(org.users[who]), **extra}
            for r in (a.get(BASE), a.get(f"{BASE}/changes"), a.get(f"{BASE}/positions/{pos['t']}"),
                      a.post(f"{BASE}/changes", {"kind": "set_limits", "fields": LIMITS}),
                      a.post(f"{BASE}/changes/1/approve", {"digest": "0", "expected_version": 1}),
                      a.post(f"{BASE}/changes/1/reject", {"digest": "0", "reason": "x"}),
                      a.post(f"{BASE}/holdings/1/end"), a.post(f"{BASE}/powers/1/end")):
                assert r.status_code == status, (who, extra, r.text)


def test_the_service_itself_refuses_anything_but_a_person(org, engine, pos):
    with make_sessionmaker(engine)() as s:
        admin = s.get(User, org.users[ADMIN])
        for call in (lambda: S.propose(s, admin, "set_limits", LIMITS), lambda: S.end_now(s, admin, "holding", 1),
                     lambda: S.approve(s, s.get(User, org.users[TOP]), 1, given_digest="", expected_version=1)):
            with pytest.raises(S.Forbidden):                                  # no actor kind: not a request
                call()


def test_the_hint_follows_the_holding(org, engine, pos, now):
    def hint(who):
        return ok(org.as_(who).get("/api/v1/auth/session"))["hints"]["position_holder"]
    assert (hint(TOP), hint("it_head")) == (True, False)
    done(org, engine, "add_deputy", **deputy_fields(pos["d"], org.users["it_head"]))
    assert hint("it_head") is False                                           # a deputy is not a holder


# ---------- audit ----------

def test_every_refusal_with_a_reason_is_audited_and_no_event_has_a_name(org, engine, pos):
    refused(propose(org, "move_position", position_id=pos["b"], above_id=pos["c"]), 409, "loop")
    e = events(engine)[-1]
    assert (e.action, e.actor_id, e.entity, e.entity_id) == ("org.structure.refused", org.users[ADMIN], "org_position",
                                                             pos["b"])
    assert e.detail == {"reason": "loop", "attempted": "propose"}
    c = ok(propose(org, "add_holder", **holder_fields(pos["d"], org.users["it_head"])))
    refused(approve(org, engine, c, "eng_head"), 403, "not_topmost_holder")
    e = events(engine)[-1]
    assert (e.entity, e.entity_id, e.detail) == ("org_structure_change", c["id"],
                                                 {"reason": "not_topmost_holder", "attempted": "approve"})
    ok(approve(org, engine, c))
    written = json.dumps([e.detail for e in events(engine)])
    assert "Position" not in written and "Fixture" not in written and "@" not in written


# ---------- the operator's commands ----------

def cli(engine, *argv: str, answer: str = "yes") -> tuple[int, str]:
    out: list[str] = []
    code = CLI.main(list(argv), maker=make_sessionmaker(engine), read_line=lambda _: answer, write=out.append)
    return code, "\n".join(out)


def test_the_operator_makes_the_first_structure_once(api, engine, now, tmp_path):
    f = tmp_path / "structure.json"
    f.write_text(json.dumps({**DOCUMENT, "limits": LIMITS, "holidays": [
        {"day": "2026-03-10", "name": "Known"}, {"day": "2026-05-04", "name": "New"}]}), encoding="utf-8")
    assert cli(engine, "show") == (0, "There is no structure yet.")
    assert cli(engine, "first-structure", "--file", str(f), answer="y") == (1, "Nothing was changed.")
    assert events(engine) == []
    assert cli(engine, "first-structure", "--file", str(f)) == (0, "Done.")
    e = events(engine)[-1]
    assert (e.action, e.actor_id, e.actor_kind, e.channel) == ("org.structure.first_created", None, "operator", "cli")
    assert e.detail == {"positions": 4, "version": 1}
    code, out = cli(engine, "first-structure", "--file", str(f))
    assert code == 1 and "already exists" in out and events(engine)[-1].action == "org.structure.refused"
    with make_sessionmaker(engine)() as s:
        assert R.limits(s).step_days == 3 and date(2026, 5, 4) in R.limits(s).holidays
        assert s.scalar(select(Holiday.name).where(Holiday.day == date(2026, 3, 10))) == "Fixture holiday A"
        assert s.scalar(select(func.count()).select_from(OrgPosition)) == 4


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(extra=1), "must have positions"),
    (lambda d: d["positions"].clear(), "a list of 1 to"),
    (lambda d: d["positions"][0].pop("powers"), "each with exactly"),
    (lambda d: d["positions"][0].update(key="t"), "a key of its own"),
    (lambda d: d["positions"][0].update(above="zz"), "above must be the key"),
    (lambda d: d["positions"][0].update(holder="nobody@fixture-org.example"), "active person"),
    (lambda d: d["positions"][0].update(department="zz"), "active department"),
    (lambda d: d["positions"][0].update(powers=["approve document"]), "powers must be"),
    (lambda d: d["positions"][1].update(powers=[f"propose {TC}"]), "approve but not propose"),
    (lambda d: d["positions"][0].update(step_limit_days=99), "step_limit_days"),
    (lambda d: d.update(limits={"step_limit_days": 3}), "exactly these fields"),
])
def test_a_wrong_first_structure_changes_nothing(api, engine, now, tmp_path, change, message):
    d = json.loads(json.dumps(DOCUMENT))
    change(d)
    f = tmp_path / "structure.json"
    f.write_text(json.dumps(d), encoding="utf-8")
    code, out = cli(engine, "first-structure", "--file", str(f))
    assert code == 1 and message in out, out
    with make_sessionmaker(engine)() as s:
        assert s.get(OrgStructure, 1) is None and s.scalar(select(func.count()).select_from(OrgPosition)) == 0


def test_the_operator_changes_the_topmost_position(org, engine, pos, now):
    u = org.users
    now.at += timedelta(hours=1)
    assert cli(engine, "top-holder", mail(TOP))[0] == 1                       # they hold it already
    assert cli(engine, "top-holder", mail("hr_head")) == (0, "Done.")
    assert tree(org)["t"]["holder"]["id"] == u["hr_head"]
    assert cli(engine, "top-deputy", mail("it_head"), "--to", "2026-03-10")[0] == 0
    assert cli(engine, "top-deputy", mail("hr_head"), "--to", "2026-03-10")[0] == 1
    assert cli(engine, "top-deputy", mail("mkt_head"), "--to", "2026-02-10")[0] == 1
    assert tree(org)["t"]["deputies"][0]["id"] == u["it_head"]
    assert cli(engine, "end-top-deputy", mail("it_head"))[0] == 0
    assert cli(engine, "end-top-deputy", mail("it_head"))[0] == 1
    assert cli(engine, "top-details", "--title", "Position U", "--department", "qa", "--step-limit-days", "4")[0] == 0
    assert cli(engine, "top-power", "on")[0] == 1 and cli(engine, "top-power", "off")[0] == 0
    p = tree(org)["u"]
    assert (p["deputies"], p["step_limit_days"], p["powers"], p["department"]) == ([], 4, [], "Quality (fixture)")
    assert cli(engine, "top-power", "on")[0] == 0
    code, out = cli(engine, "end-top-holder")
    assert code == 0 and "vacant" in out and cli(engine, "end-top-holder")[0] == 1
    assert "vacant" in cli(engine, "show")[1]
    assert {(e.actor_kind, e.channel) for e in events(engine)} == {("operator", "cli")}


def test_a_new_topmost_position_goes_above_the_old_one(org, engine, pos):
    assert cli(engine, "new-top", "--title", "Position V", "--holder", mail("hr_head")) == (0, "Done.")
    t = tree(org)
    assert (t["v"]["topmost"], t["v"]["depth"], t["t"]["topmost"], t["t"]["above_id"], t["c"]["depth"]) == (
        True, 0, False, t["v"]["id"], 3)
    c = ok(propose(org, "add_holder", **holder_fields(pos["t"], org.users["it_head"], replaces=True)))
    refused(approve(org, engine, c, TOP), 403, "not_topmost_holder")
    ok(approve(org, engine, c, "hr_head"))


def test_the_operator_is_told_when_nobody_could_approve(org, engine):
    code, out = cli(engine, "top-holder", mail(ADMIN))
    assert code == 0 and "is an org admin" in out


def test_the_segregation_review_reports_the_structure(org, engine, pos):
    def findings() -> list[str]:
        with make_sessionmaker(engine)() as s:
            out = access_segregation.review(s)
        return [line for line in out if "position" in line and line.startswith("- ")
                and "Quality Manager" not in line]                            # those: tests/test_quality_roles.py
    assert findings() == [f"- position {pos['d']} is vacant -> propose a holder (POST /api/v1/org/structure/changes; "
                          "the operator for the topmost position)"]
    u = org.users
    done(org, engine, "add_holder", **holder_fields(pos["d"], u["eng_pm"]))
    with make_sessionmaker(engine)() as s:
        s.add(OrgPositionPower(position_id=pos["t"], action="propose", kind=TC, starts_at=START))
        s.add(UserCredential(user_id=u[TOP], status="active", totp_enrolled_at=START))
        s.flush()
        AS.grant_account_admin(s, mail(TOP))
        for p in s.scalars(select(PlatformPermission)):
            p.revoked_at = START
        s.commit()
    found = "\n".join(findings())
    assert f"person {u['eng_pm']} holds 2 positions" in found and "may propose technical connections" in found
    assert "holds the topmost position and account admin" in found and "Fixture" not in found
    assert "nobody but the holder of the topmost position could propose" in found


def test_the_refusal_codes_are_public(org):
    codes = set(re.findall(r'Conflict\("(\w+)"', Path(S.__file__).read_text(encoding="utf-8")))
    assert codes and codes <= AuditedRefusal.PUBLIC_REFUSAL_REASONS
