"""The approval of technical connections up the reporting line (MVP-4 slice 14a; ADR 0012 (2) and (3), OC-1 to OC-7;
R-155, R-156, R-160). Mode ``test``: synthetic people, positions and one synthetic mail connector. The structure is in
``connection_support.py``. Decisions at the same moment and the migration are in ``tests/test_postgres.py``; what may be
named, the digest and the network are in ``tests/test_connectors.py``.
"""
from __future__ import annotations

import ast
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from connection_support import (
    ADMIN_BASE,
    APPROVES,
    BASE,
    BELOW,
    BIGGER,
    CHIEF,
    CONFIG,
    IT,
    IT2,
    LIMITS,
    MA,
    ORG,
    OTHER,
    OTHER2,
    PROPOSES,
    SMALLER,
    START,
    TC,
    TOP,
    Connections,
    mail,
    place,
    refused,
    set_clock,
    set_up,
)
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

import qms_os
from qms_os.auth import service as AS
from qms_os.connectors import __main__ as COMMAND
from qms_os.connectors import authority as A
from qms_os.connectors import service as CS
from qms_os.models import (
    ConnectorApprovalStep,
    ConnectorPause,
    ConnectorVersion,
    OrgPositionPower,
    OrgStructure,
    User,
    UserCredential,
)
from qms_os.structure import operator as OP
from qms_os.structure import rules as R

US = timedelta(microseconds=1)
# From Monday 2 March 11:30 in Paris: three working days, then three more over the weekend and the holiday of 10 March
FIRST_DUE = datetime(2026, 3, 5, 10, 30, tzinfo=UTC)
SECOND_DUE = datetime(2026, 3, 11, 10, 30, tzinfo=UTC)


def iso(at: datetime) -> str:
    return at.isoformat()


def when(value: str) -> datetime:
    return datetime.fromisoformat(value)


@pytest.fixture
def now(monkeypatch):
    return set_clock(monkeypatch)


@pytest.fixture
def cx(api, engine, now):
    c = Connections(api, engine, now)
    c.write(set_up)
    return c


@pytest.fixture
def make(api, engine, now):
    """The same with another structure or other limits."""
    def build(positions=None, limits=None, **kw):
        c = Connections(api, engine, now)
        c.write(lambda s: set_up(s, positions, limits, **kw))
        return c
    return build


# ---------- the two organisations of ADR 0012 ----------

def test_the_bigger_organisation_moves_up_after_the_limit(cx, now):
    v = cx.propose()
    assert [(st["position_id"], st["limit_days"]) for st in v["steps"]] == [(cx.pos("c"), 3), (cx.pos("t"), 3)]
    assert (v["state"], v["turn_position_id"], when(v["steps"][0]["due_at"])) == ("proposed", cx.pos("c"), FIRST_DUE)
    refused(cx.act("approve", v, TOP), 403, "not_your_turn")
    now.at = FIRST_DUE
    assert cx.turn(v) == cx.pos("t")
    refused(cx.act("approve", v, CHIEF), 403, "not_your_turn")
    after = cx.done("approve", v, TOP)
    assert (after["state"], after["approved_by_id"], after["approving_position_id"], after["approved_as_deputy"]) == (
        "approved", cx.users[TOP], cx.pos("t"), False)
    assert [st["outcome"] for st in after["steps"]] == ["ran_out", "approved"]


def test_the_smaller_organisation_has_one_step_and_then_lapses(make, now):
    cx = make(SMALLER)
    v = cx.propose()
    assert [st["position_id"] for st in v["steps"]] == [cx.pos("t")]
    now.at = FIRST_DUE - US
    assert cx.state(v) == "proposed"
    now.at = FIRST_DUE
    assert (cx.state(v), cx.see(v)["end_reason"]) == ("lapsed", "nobody_approved")
    refused(cx.act("approve", v, TOP), 409, "lapsed")
    refused(cx.act("reject", v, TOP), 409, "lapsed")


def test_the_nearest_position_approves_and_an_it_admin_activates(cx, now):
    v = cx.propose()
    now.to(2026, 3, 3, 9)
    after = cx.done("approve", v)
    assert (after["state"], after["approved_by_id"], when(after["use_by"])) == (
        "approved", cx.users[CHIEF], datetime(2026, 3, 10, 9, tzinfo=UTC))
    assert after["steps"][1]["started_at"] is None and after["turn_position_id"] is None
    assert cx.usable() is None                               # approved is not yet in use
    out = cx.activate(v).json()
    assert (out["state"], out["activated_by_id"]) == ("active", cx.users[IT]) and cx.usable() == 1
    assert [e.action.split(".")[1] for e in cx.events()] == ["proposed", "approved", "activated"]
    assert cx.events()[0].detail == {"connector": "mail", "version": 1, "digest": v["digest"],
                                     "position_id": cx.pos("i"), "route": [cx.pos("c"), cx.pos("t")]}
    assert cx.events()[1].detail == {
        "connector": "mail", "version": 1, "digest": v["digest"], "position_id": cx.pos("c"), "as_deputy": False,
        "use_by": "2026-03-10T09:00:00+00:00", "supersedes": None}


# ---------- time: never an approval, never more time ----------

def test_time_alone_never_approves_anything(cx, now):
    v = cx.propose()
    for days in range(0, 400, 3):
        now.at = START + timedelta(days=days)
        cx.record()
        assert cx.state(v) in ("proposed", "lapsed") and cx.usable() is None
    row = cx.rows()[0]
    assert (row["status"], row["approved_by_id"], row["ended_by_id"], row["ended_at"]) == ("lapsed", None, None,
                                                                                         SECOND_DUE)


@pytest.mark.parametrize("due, who, other", [(FIRST_DUE, CHIEF, TOP), (SECOND_DUE, TOP, CHIEF)])
def test_a_limit_counts_to_the_very_moment(cx, now, due, who, other):
    v = cx.propose()
    now.at = due
    before = cx.tables()
    assert cx.act("approve", v, who).status_code in (403, 409)
    assert cx.tables() == before                             # a refusal writes nothing but its audit event
    now.at = due - US
    refused(cx.act("approve", v, other), 403, "not_your_turn")
    assert cx.done("approve", v, who)["state"] == "approved"


@pytest.mark.parametrize("recorded", [False, True])
def test_a_late_check_gives_no_extra_time(cx, now, recorded):
    """Nobody looked for a week: the second step started when the first ran out, not when somebody noticed."""
    v = cx.propose()
    now.at = SECOND_DUE - timedelta(hours=1)
    if recorded:
        cx.record()
    steps = cx.see(v)["steps"]
    assert [when(st["started_at"]) for st in steps] == [START, FIRST_DUE]
    assert [when(st["due_at"]) for st in steps] == [FIRST_DUE, SECOND_DUE]
    now.at = SECOND_DUE + timedelta(days=30)
    assert (cx.state(v), when(cx.see(v)["ended_at"])) == ("lapsed", SECOND_DUE)
    refused(cx.act("approve", v, TOP), 409, "lapsed")
    cx.record()
    assert (cx.rows()[0]["status"], cx.rows()[0]["ended_at"]) == ("lapsed", SECOND_DUE)


def test_an_own_limit_of_a_position_is_used_and_fixed_with_the_route(make, now):
    cx = make([place("t", None, TOP, APPROVES), place("c", "t", CHIEF, APPROVES, own=1), place("i", "c", IT, PROPOSES)])
    v = cx.propose()
    assert [st["limit_days"] for st in v["steps"]] == [1, 3]
    assert when(v["steps"][0]["due_at"]) == START + timedelta(days=1)
    cx.change("update_position", position_id=cx.pos("c"), title="Position C", department_id=None, step_limit_days=9)
    assert when(cx.see(v)["steps"][0]["due_at"]) == START + timedelta(days=1)


def test_a_change_of_the_settings_moves_no_running_limit(cx, now):
    v = cx.propose()
    cx.change("set_limits", step_limit_days=1, use_limit_days=1, working_week="1111111", time_zone="Asia/Tokyo")
    cx.change("set_holidays", add=[{"day": "2026-03-04", "name": "Fixture holiday E"}], remove=["2026-03-10"])
    now.at = FIRST_DUE
    assert [when(st["due_at"]) for st in cx.see(v)["steps"]] == [FIRST_DUE, SECOND_DUE]
    after = cx.done("approve", v, TOP)
    assert when(after["use_by"]) == FIRST_DUE + timedelta(days=7) and after["time_zone"] == "Europe/Paris"
    two = cx.propose()                                       # the next one starts with the new settings
    assert (two["time_zone"], two["steps"][0]["limit_days"]) == ("Asia/Tokyo", 1)


@pytest.mark.parametrize("start, due", [
    # Friday evening: the weekend does not count
    (datetime(2026, 3, 6, 17, tzinfo=UTC), datetime(2026, 3, 12, 17, tzinfo=UTC)),
    # Saturday: from the first moment of Monday there; Tuesday 10 March is a holiday
    (datetime(2026, 3, 7, 12, tzinfo=UTC), datetime(2026, 3, 12, 23, tzinfo=UTC)),
    # already Saturday in Paris while it is Friday in UTC
    (datetime(2026, 3, 6, 23, 30, tzinfo=UTC), datetime(2026, 3, 12, 23, tzinfo=UTC)),
    # the first moment of the holiday there, the evening before in UTC: from the day after, over a weekend
    (datetime(2026, 3, 9, 23, tzinfo=UTC), datetime(2026, 3, 15, 23, tzinfo=UTC)),
    # the clock is put forward on Sunday 29 March: the same time of day there is an hour earlier in UTC
    (datetime(2026, 3, 27, 9, tzinfo=UTC), datetime(2026, 4, 1, 8, tzinfo=UTC)),
    # and put back on Sunday 25 October
    (datetime(2026, 10, 23, 8, tzinfo=UTC), datetime(2026, 10, 28, 9, tzinfo=UTC))])
def test_a_step_counts_working_days_on_the_organisations_clock(cx, now, start, due):
    now.at = start
    v = cx.propose()
    assert when(v["steps"][0]["due_at"]) == due
    now.at = due - US
    assert cx.turn(v) == cx.pos("c")
    now.at = due
    assert cx.turn(v) == cx.pos("t")


@pytest.mark.parametrize("start, end, zone", [
    # 02:30 does not exist on 29 March in Paris: it counts as 03:30 summer time
    (datetime(2026, 3, 22, 1, 30, tzinfo=UTC), datetime(2026, 3, 29, 1, 30, tzinfo=UTC), "Europe/Paris"),
    # 02:30 comes twice on 25 October: the first one
    (datetime(2026, 10, 18, 0, 30, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC), "Europe/Paris"),
    (datetime(2026, 3, 25, 12, tzinfo=UTC), datetime(2026, 4, 1, 11, tzinfo=UTC), "Europe/Paris"),
    (datetime(2026, 3, 25, 12, tzinfo=UTC), datetime(2026, 4, 1, 12, tzinfo=UTC), "UTC")])
def test_the_time_to_use_an_approval_is_calendar_days_on_that_clock(start, end, zone):
    assert R.calendar_deadline(start, 7, ZoneInfo(zone)) == end


def test_a_midnight_that_does_not_exist_is_the_moment_the_clock_jumps():
    """Where the clock is put forward at midnight, that day begins at 01:00."""
    where = ZoneInfo("America/Havana")
    first = R.midnight(date(2026, 3, 8), where)
    assert first.astimezone(where).isoformat() == "2026-03-08T01:00:00-04:00"
    assert (first - US).astimezone(where).date() == date(2026, 3, 7)


# ---------- never the proposer, and never for one's own superior ----------

def test_the_proposer_never_approves_in_a_second_position(cx, now):
    """They take over the position whose turn it is. It is passed over at once, and they are still refused."""
    v = cx.propose()
    cx.hold("c", IT, replaces=True)
    assert cx.turn(v) == cx.pos("t") and cx.see(v)["steps"][0]["outcome"] == "passed_over"
    refused(cx.act("approve", v, IT), 403, "self")
    refused(cx.act("approve", v, IT, digest="0" * 64), 403, "self")            # whatever digest they send
    assert cx.done("approve", v, TOP)["state"] == "approved"


def test_the_proposer_never_approves_as_a_deputy(cx, now):
    cx.deputise("c", IT, "2026-03-31")
    v = cx.propose()
    refused(cx.act("approve", v, IT), 403, "self")
    cx.end("holding", "c")                                   # now only the proposer is in that position
    assert cx.turn(v) == cx.pos("t")
    cx.operator(lambda s: OP.add_deputy(s, mail(IT), None, "2026-03-31"))
    refused(cx.act("approve", v, IT), 403, "self")
    refused(cx.act("reject", v, IT), 403, "self")
    assert cx.events("refused")[-1].detail == {"reason": "self", "attempted": "reject"}


def test_the_proposer_who_becomes_the_topmost_holder_has_lost_the_right_to_propose(cx, now):
    v = cx.propose()
    cx.operator(lambda s: OP.set_holder(s, mail(IT)))
    assert (cx.state(v), cx.see(v)["end_reason"]) == ("void", "topmost_holder")
    refused(cx.act("approve", v, IT), 403, "self")
    refused(cx.act("approve", v, CHIEF), 409, "void")
    refused(cx.try_propose(), 403, "no_right_to_propose")


def test_a_person_below_the_proposer_does_not_approve_as_a_deputy(cx, now):
    cx.deputise("c", BELOW, "2026-03-31")
    v = cx.propose()
    assert cx.waiting(BELOW)["decide"] == []
    refused(cx.act("approve", v, BELOW), 403, "reports_to_proposer")
    refused(cx.act("reject", v, BELOW), 403, "reports_to_proposer")
    cx.end("holding", "c")                                   # nobody but the person below is left in that position
    assert cx.turn(v) == cx.pos("t")


def test_ending_the_holding_below_the_proposer_does_not_open_the_way(cx, now):
    cx.deputise("c", BELOW, "2026-03-31")
    v = cx.propose()
    now.to(2026, 3, 3, 10)
    cx.end("holding", "u")
    refused(cx.act("approve", v, BELOW), 403, "reports_to_proposer")
    two = cx.propose()                                       # for a later proposal they are not under the proposer
    assert cx.done("approve", two, BELOW)["approved_as_deputy"] is True


def test_somebody_put_below_the_proposer_afterwards_does_not_approve(cx, now):
    v = cx.propose()
    now.to(2026, 3, 3, 10)
    cx.deputise("u", CHIEF, "2026-03-31")                    # a deputy two levels down counts as well
    assert cx.turn(v) == cx.pos("t")
    refused(cx.act("approve", v, CHIEF), 403, "reports_to_proposer")


def test_an_approver_moved_below_another_position_of_the_proposer_does_not_approve(make, now):
    cx = make([*BIGGER, place("s", "t", IT)])                # the proposer holds a second position, beside the line
    v = cx.propose()
    cx.change("add_position", title="Position N", department_id=None, above_id=cx.pos("s"), step_limit_days=None)
    cx.hold("n", CHIEF)
    refused(cx.act("approve", v, CHIEF), 403, "reports_to_proposer")
    assert cx.turn(v) == cx.pos("t")


# ---------- the Quality Manager ----------

def test_the_quality_manager_does_not_approve_whatever_they_hold(make, now):
    cx = make([place("t", None, TOP, APPROVES), place("q", "t", MA, APPROVES), place("i", "q", IT, PROPOSES)])
    v = cx.propose()
    assert [st["outcome"] for st in v["steps"]] == ["passed_over", None] and v["turn_position_id"] == cx.pos("t")
    refused(cx.act("approve", v, MA), 403, "quality_role")
    refused(cx.act("reject", v, MA), 403, "quality_role")
    assert cx.waiting(MA) == {"decide": [], "confirm": [], "resume": [], "in_force": [], "positions": {}, "people": {}}


def test_an_approver_who_becomes_quality_manager_is_passed_over_and_pauses_what_they_approved(cx, now):
    v = cx.in_use()
    two = cx.propose()
    cx.change("give_role", person_id=cx.users[MA], role="MD", current_role="MA")
    cx.change("give_role", person_id=cx.users[CHIEF], role="MA", current_role="AUDITEE")
    assert (cx.state(v), cx.see(v)["pause_reason"], cx.usable()) == ("paused", "quality_role", None)
    assert cx.turn(two) == cx.pos("t")
    refused(cx.act("resume", v, CHIEF), 403, "quality_role")


def _legacy_quality_admin(cx, who: str) -> None:
    """An account admin with the role MA, which only data from before R-159 can hold: the trigger is taken away."""
    with cx.db() as s:
        for name in ("users_it_or_quality_new", "users_it_or_quality_change"):
            s.execute(text(f"DROP TRIGGER {name}" + (" ON users" if s.bind.dialect.name == "postgresql" else "")))
        s.execute(update(User).where(User.id == cx.users[who]).values(role="MA"))
        s.commit()


def test_an_it_admin_with_the_quality_role_neither_proposes_nor_activates(cx, now):
    v = cx.propose()
    cx.done("approve", v)
    _legacy_quality_admin(cx, IT)
    refused(cx.try_propose(), 403, "quality_role")
    refused(cx.activate(v), 403, "quality_role")
    assert cx.overview()["my_positions"] == []


# ---------- positions nobody can decide for ----------

def test_a_vacant_position_is_passed_over_at_once(make, now):
    cx = make([place("t", None, TOP, APPROVES), place("c", "t", None, APPROVES), place("i", "c", IT, PROPOSES)])
    v = cx.propose()
    first, second = v["steps"]
    assert (first["outcome"], when(first["ended_at"]), when(second["started_at"])) == ("passed_over", START, START)
    assert when(second["due_at"]) == FIRST_DUE
    assert [e.action.split(".")[1] for e in cx.events()] == ["proposed", "step_passed_over"]
    e = cx.events()[1]
    assert (e.actor_id, e.actor_kind) == (None, "system")
    assert e.detail == {"connector": "mail", "version": 1, "digest": v["digest"], "position_id": cx.pos("c"),
                        "step": 1, "ended_at": iso(START)}


def _leave(cx, how: str) -> None:
    """The holder of position C stops being able to decide."""
    if how == "holding":
        cx.end("holding", "c")
    elif how == "power":
        cx.end("power", "c")
    elif how == "disabled":
        cx.account(CHIEF, False)
    elif how == "reset":
        _reset(cx, CHIEF)
    elif how == "inactive":
        cx.account(CHIEF, False)
        cx.person(CHIEF, False)
    elif how == "closed":
        cx.change("move_position", position_id=cx.pos("i"), above_id=cx.pos("t"))
        cx.change("close_position", position_id=cx.pos("c"))


def _reset(cx, who: str) -> None:
    r = cx.api.as_(IT).post(f"/api/v1/admin/accounts/{cx.users[who]}/reset", {"identity_proof": "seen in person"})
    assert r.status_code == 200, r.text
    r = cx.api.as_(IT2).post(f"/api/v1/admin/account-actions/{r.json()['id']}/approve")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "reset", "inactive", "closed"])
def test_a_position_that_can_no_longer_decide_is_passed_over_at_once(cx, now, how):
    v = cx.propose()
    now.to(2026, 3, 3, 8)
    _leave(cx, how)
    st = cx.see(v)["steps"]
    assert (st[0]["outcome"], when(st[0]["ended_at"]), cx.turn(v)) == ("passed_over", now.at, cx.pos("t"))
    assert when(st[1]["due_at"]) == datetime(2026, 3, 6, 8, tzinfo=UTC)
    assert len(cx.events("step_passed_over")) == 1           # written down in the same transaction, once
    cx.record()
    assert len(cx.events("step_passed_over")) == 1


def test_a_deputy_keeps_the_turn_when_the_holder_cannot_decide(cx, now):
    cx.deputise("c", OTHER, "2026-03-31")
    v = cx.propose()
    cx.account(CHIEF, False)
    assert cx.turn(v) == cx.pos("c")
    cx.account(OTHER, False)
    assert cx.turn(v) == cx.pos("t")


@pytest.mark.parametrize("account", ["none", "invited"])
def test_a_holder_who_never_signed_in_is_passed_over(make, now, account):
    cx = make(accounts=(IT, TOP, IT2, ORG))
    if account == "invited":
        with cx.db() as s:
            s.add(UserCredential(user_id=cx.users[CHIEF], status="invited"))
            s.commit()
    assert cx.propose()["turn_position_id"] == cx.pos("t")


def test_a_short_lockout_does_not_count(cx, now):
    v = cx.propose()
    with cx.db() as s:
        s.get(UserCredential, cx.users[CHIEF]).locked_until = now.at + timedelta(minutes=15)
        s.commit()
    assert cx.turn(v) == cx.pos("c")
    cx.done("approve", v)
    assert cx.state(v) == "approved"


@pytest.mark.parametrize("recorded", [False, True])
def test_a_right_that_comes_back_does_not_give_the_turn_back(cx, now, recorded):
    v = cx.propose()
    now.to(2026, 3, 3, 8)
    cx.account(CHIEF, False)
    now.to(2026, 3, 3, 9)
    cx.account(CHIEF, True)
    if recorded:
        cx.record()
    assert cx.turn(v) == cx.pos("t")
    refused(cx.act("approve", v, CHIEF), 403, "not_your_turn")


def test_a_turn_that_came_while_nobody_could_sign_in_is_passed_over_although_nobody_looked(make, now):
    """The second step started on Thursday; its only holder's sign-in works from Friday on. Whoever looks on Friday
    learns that the step was passed over on Thursday, because the change of the account wrote it down first."""
    cx = make([place("t", None, OTHER2, APPROVES), place("c", "t", CHIEF, APPROVES), place("i", "c", IT, PROPOSES)])
    v = cx.propose()
    cx.account(OTHER2, False)
    now.at = FIRST_DUE + timedelta(days=1)
    cx.account(OTHER2, True)
    assert (cx.state(v), when(cx.see(v)["ended_at"])) == ("lapsed", FIRST_DUE)


def test_a_gap_between_two_dated_terms_is_found_afterwards(cx, now):
    """A holding that ends on a day, and another that starts two days later: in between nobody could decide."""
    cx.hold("c", OTHER, replaces=True, end="2026-03-02")
    v = cx.propose()
    cx.hold("c", OTHER, start="2026-03-04")
    now.to(2026, 3, 4, 12)
    st = cx.see(v)["steps"][0]
    assert (st["outcome"], when(st["ended_at"])) == ("passed_over", datetime(2026, 3, 2, 23, tzinfo=UTC))
    refused(cx.act("approve", v, OTHER), 403, "not_your_turn")


def test_nobody_above_refuses_the_proposal(make, now):
    cx = make([place("t", None, TOP), place("c", "t", CHIEF), place("i", "c", IT, PROPOSES)])
    refused(cx.try_propose(), 409, "no_approver")
    assert cx.tables() == [[], [], []] and cx.events("refused")[-1].detail == {"reason": "no_approver",
                                                                              "attempted": "propose"}


@pytest.mark.parametrize("why", ["vacant", "account", "self"])
def test_a_line_in_which_nobody_can_decide_refuses_the_proposal(make, now, why):
    cx = make([place("t", None, None if why == "vacant" else TOP, APPROVES),
               place("c", "t", IT if why == "self" else CHIEF), place("i", "c", IT, PROPOSES)])
    if why == "account":
        cx.account(TOP, False)
    if why == "self":
        cx.operator(lambda s: OP.set_approval_power(s, False))
    refused(cx.try_propose(), 409, "no_approver")
    assert cx.rows() == []


def test_the_last_position_that_becomes_vacant_ends_the_proposal(make, now):
    cx = make(SMALLER)
    v = cx.propose()
    now.to(2026, 3, 3, 8)
    cx.operator(OP.end_holder)
    assert (cx.state(v), cx.see(v)["end_reason"], when(cx.see(v)["ended_at"])) == ("lapsed", "nobody_approved", now.at)


# ---------- who may propose ----------

def test_only_the_holder_of_a_position_with_the_power_proposes(cx, now):
    refused(cx.try_propose(IT2), 403, "no_right_to_propose")                    # an account admin without a position
    refused(cx.try_propose(position="c"), 403, "no_right_to_propose")           # a position they do not hold
    refused(cx.try_propose(position=10**6), 403, "no_right_to_propose")
    cx.deputise("i", IT2, "2026-03-31")
    refused(cx.try_propose(IT2), 403, "no_right_to_propose")                    # a deputy may not
    cx.end("power", "i", action="propose")
    refused(cx.try_propose(), 403, "no_right_to_propose")
    assert cx.rows() == []
    for who in (CHIEF, TOP, ORG, MA):
        assert cx.try_propose(who).status_code == 403


def test_without_a_structure_nothing_is_proposed(make):
    cx = make(False)
    refused(cx.try_propose(position=1), 409, "no_structure")
    assert cx.waiting(CHIEF)["decide"] == []


@pytest.mark.parametrize("missing", ["limits", "time_zone"])
def test_without_limits_or_a_time_zone_nothing_is_proposed(make, missing):
    cx = make(None, False)
    if missing == "time_zone":                               # limits saved in slice 13b, before there was a zone
        with cx.db() as s:
            row = s.get(OrgStructure, 1)
            row.step_limit_days, row.use_limit_days, row.working_week = 3, 7, "1111100"
            s.commit()
    refused(cx.try_propose(), 409, "limits_not_set")
    assert cx.rows() == []
    cx.change("set_limits", **LIMITS)
    assert cx.propose()["state"] == "proposed"


# ---------- the proposer loses the right ----------

def _proposer_leaves(cx, how: str) -> str:
    """Takes the right to propose away; returns the reason to expect."""
    if how == "holding":
        cx.end("holding", "i")
    elif how == "power":
        cx.end("power", "i", action="propose")
    elif how == "disabled":
        cx.account(IT, False)
    elif how == "inactive":
        cx.account(IT, False)
        cx.person(IT, False)
    elif how == "admin":
        cx.operator(lambda s: AS.revoke_account_admin(s, mail(IT)))
    elif how == "closed":
        cx.change("move_position", position_id=cx.pos("u"), above_id=cx.pos("t"))
        cx.change("close_position", position_id=cx.pos("i"))
    elif how == "replaced":
        cx.hold("i", OTHER, replaces=True)
    return {"holding": "holding_ended", "power": "power_ended", "disabled": "account_inactive",
            "inactive": "account_inactive", "admin": "account_admin_lost", "closed": "position_closed",
            "replaced": "holding_ended"}[how]


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "inactive", "admin", "closed", "replaced"])
def test_a_proposal_is_void_when_its_proposer_loses_the_right(cx, now, how):
    v = cx.propose()
    now.to(2026, 3, 3, 8)
    reason = _proposer_leaves(cx, how)
    seen = cx.see(v)
    assert (seen["status"], seen["state"], seen["end_reason"], when(seen["ended_at"])) == ("void", "void", reason,
                                                                                         now.at)
    refused(cx.act("approve", v, CHIEF), 409, "void")
    assert cx.waiting(CHIEF)["decide"] == []
    e = cx.events("void")
    assert len(e) == 1 and e[0].detail == {"connector": "mail", "version": 1, "digest": v["digest"], "reason": reason,
                                           "ended_at": iso(now.at)}


def test_a_void_proposal_stays_void_when_the_right_comes_back(cx, now):
    v = cx.propose()
    now.to(2026, 3, 3, 8)
    cx.account(IT, False)
    cx.account(IT, True)
    cx.end("holding", "i")
    cx.hold("i", IT)
    assert cx.state(v) == "void"
    refused(cx.act("approve", v, CHIEF), 409, "void")
    assert cx.propose()["version"] == 2


def test_a_holding_with_an_end_makes_the_proposal_void_at_that_moment_whoever_looks(cx, now):
    cx.hold("i", IT2, replaces=True, end="2026-03-03")
    v = cx.propose(IT2)
    cx.hold("i", IT2, start="2026-03-05")
    now.to(2026, 3, 5, 9)                                    # they hold it again, and nobody looked in between
    assert (cx.state(v), when(cx.see(v)["ended_at"])) == ("void", datetime(2026, 3, 3, 23, tzinfo=UTC))
    refused(cx.act("approve", v, CHIEF), 409, "void")


def test_the_limit_that_ran_out_before_the_right_was_lost_counts_first(make, now):
    cx = make(SMALLER)
    v = cx.propose()
    now.at = FIRST_DUE + timedelta(days=1)
    cx.account(IT, False)
    assert (cx.state(v), when(cx.see(v)["ended_at"])) == ("lapsed", FIRST_DUE)


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "admin"])
def test_losing_the_right_to_propose_after_the_approval_changes_nothing(cx, now, how):
    cx.in_use()
    now.to(2026, 3, 3, 8)
    _proposer_leaves(cx, how)
    assert cx.usable() == 1


# ---------- using the approval ----------

def test_an_approval_not_used_in_time_lapses(cx, now):
    v = cx.propose()
    cx.done("approve", v)
    now.at = START + timedelta(days=7)
    assert (cx.state(v), cx.see(v)["end_reason"], when(cx.see(v)["ended_at"])) == ("lapsed", "not_used", now.at)
    refused(cx.activate(v), 409, "lapsed")
    refused(cx.revoke(v), 409, "lapsed")
    assert cx.overview()["approved_version"] is None
    cx.record()
    assert cx.rows()[0]["status"] == "lapsed" and cx.events("lapsed")[0].detail["reason"] == "not_used"


def test_an_approval_is_used_until_the_last_moment_and_then_has_no_limit(cx, now):
    v = cx.propose()
    cx.done("approve", v)
    now.at = START + timedelta(days=7) - US
    assert cx.activate(v).status_code == 200
    now.at = START + timedelta(days=300)
    assert (cx.state(v), cx.usable()) == ("active", 1)


def test_who_activates_and_what(cx, now):
    v = cx.propose()
    refused(cx.activate(v), 409, "wrong_state")                                 # not approved
    cx.done("approve", v)
    refused(cx.activate(v, digest="0" * 64), 409, "digest_mismatch")
    refused(cx.activate(v, IT2), 403, "no_right_to_propose")
    assert cx.activate(v, CHIEF).status_code == 403 and cx.activate(v, TOP).status_code == 403
    cx.hold("i", IT2, replaces=True)
    assert cx.activate(v, IT2).json()["activated_by_id"] == cx.users[IT2]
    refused(cx.activate(v, IT2), 409, "wrong_state")                            # once


# ---------- the approver loses the right: the connector stands still ----------

@pytest.mark.parametrize("how, reason", [("holding", "holding_ended"), ("power", "power_ended"),
                                         ("disabled", "account_inactive"), ("reset", "account_inactive"),
                                         ("inactive", "account_inactive"), ("closed", "position_closed")])
def test_a_connector_pauses_when_its_approver_loses_the_right(cx, now, how, reason):
    v = cx.in_use()
    now.to(2026, 3, 20, 8)
    _leave(cx, how)
    seen = cx.see(v)
    assert (seen["status"], seen["state"], seen["pause_reason"], when(seen["paused_at"])) == ("approved", "paused",
                                                                                            reason, now.at)
    assert cx.usable() is None
    assert [(p["reason"], p["paused_at"], p["resumed_at"]) for p in cx.rows(ConnectorPause)] == [(reason, now.at, None)]
    assert len(cx.events("paused")) == 1 and cx.events("paused")[0].detail["reason"] == reason


def test_a_right_that_comes_back_does_not_resume_the_connector(cx, now):
    v = cx.in_use()
    for off, on in ((lambda: cx.account(CHIEF, False), lambda: cx.account(CHIEF, True)),
                    (lambda: cx.end("holding", "c"), lambda: cx.hold("c", CHIEF)),
                    (lambda: cx.end("power", "c"),
                     lambda: cx.change("add_power", position_id=cx.pos("c"), action="approve", subject=TC))):
        now.at += timedelta(hours=1)
        off()
        on()
        assert (cx.state(v), cx.usable()) == ("paused", None)
        now.at += timedelta(hours=1)
        assert cx.usable() is None
        assert cx.done("resume", v)["state"] == "active" and cx.usable() == 1
    assert len(cx.rows(ConnectorPause)) == 3 and len(cx.see(v)["resumed"]) == 3


def test_a_gap_in_the_approvers_dated_terms_pauses_the_connector_whoever_looks(cx, now):
    cx.hold("c", OTHER, replaces=True, end="2026-03-03")
    v = cx.in_use(OTHER)
    cx.hold("c", OTHER, start="2026-03-05")
    now.to(2026, 3, 5, 9)
    assert (cx.state(v), when(cx.see(v)["paused_at"])) == ("paused", datetime(2026, 3, 3, 23, tzinfo=UTC))
    assert cx.usable() is None
    assert cx.done("resume", v, OTHER)["state"] == "active"


def test_only_the_present_holder_resumes_a_paused_connector(cx, now):
    v = cx.in_use()
    refused(cx.act("resume", v), 409, "wrong_state")                            # it is not paused
    cx.hold("c", OTHER, replaces=True)
    cx.deputise("c", OTHER2, "2026-03-31")
    assert cx.act("resume", v, CHIEF).status_code == 404                        # no longer in a position of the route
    refused(cx.act("resume", v, OTHER2), 403, "not_your_turn")                  # a deputy does not
    refused(cx.act("resume", v, TOP), 403, "not_your_turn")                     # and it never moves up
    refused(cx.act("resume", v, OTHER, digest="0" * 64), 409, "digest_mismatch")
    assert [x["version"] for x in cx.waiting(OTHER)["resume"]] == [1] and cx.waiting(OTHER2)["resume"] == []
    after = cx.done("resume", v, OTHER)
    assert (after["state"], after["resumed"][0]["by_id"], after["approved_by_id"]) == ("active", cx.users[OTHER],
                                                                                     cx.users[CHIEF])
    cx.account(OTHER, False)                                 # the connector now stands on the one who resumed it
    assert cx.state(v) == "paused"


def test_the_proposer_does_not_resume_their_own_connector(cx, now):
    v = cx.in_use()
    cx.hold("c", IT, replaces=True)
    refused(cx.act("resume", v, IT), 403, "self")
    assert cx.waiting(IT)["resume"] == [] and cx.usable() is None


def test_a_person_below_the_proposer_does_not_resume_it(cx, now):
    v = cx.in_use()
    cx.hold("c", BELOW, replaces=True)
    refused(cx.act("resume", v, BELOW), 403, "reports_to_proposer")


def test_a_connector_whose_position_is_vacant_stays_paused_and_a_new_version_is_the_way_out(cx, now):
    v = cx.in_use()
    cx.end("holding", "c")
    now.at += timedelta(days=200)
    assert cx.state(v) == "paused"
    refused(cx.act("resume", v, TOP), 403, "not_your_turn")
    two = cx.propose()
    assert cx.turn(two) == cx.pos("t")
    cx.done("approve", two, TOP)
    assert (cx.state(v), cx.state(two)) == ("superseded", "approved")


def test_a_pause_before_the_first_use_blocks_the_activation_and_stops_no_limit(cx, now):
    v = cx.propose()
    use_by = when(cx.done("approve", v)["use_by"])
    cx.account(CHIEF, False)
    refused(cx.activate(v), 409, "paused")
    cx.account(CHIEF, True)
    refused(cx.activate(v), 409, "paused")
    now.at = use_by - timedelta(hours=1)
    assert when(cx.done("resume", v)["use_by"]) == use_by
    cx.account(CHIEF, False)
    now.at = use_by
    assert cx.state(v) == "lapsed"
    cx.account(CHIEF, True)
    refused(cx.act("resume", v), 409, "lapsed")


# ---------- a deputy's approval ----------

@pytest.fixture
def deputy(cx, now):
    """A version approved by a deputy whose term ends with 4 March, and activated."""
    cx.deputise("c", OTHER, "2026-03-04")
    v = cx.in_use(OTHER)
    assert v["approved_as_deputy"] is True
    return v


TERM_END = datetime(2026, 3, 4, 23, tzinfo=UTC)


def test_a_deputys_approval_pauses_when_the_term_ends(cx, now, deputy):
    now.at = TERM_END - US
    assert cx.usable() == 1
    now.at = TERM_END
    assert (cx.usable(), cx.state(deputy), cx.see(deputy)["pause_reason"]) == (None, "paused", "term_ended")
    assert cx.done("resume", deputy, CHIEF)["state"] == "active"                # the holder approves it again


def test_the_holder_confirms_a_deputys_approval_before_the_term_ends(cx, now, deputy):
    waits = cx.waiting(CHIEF)["confirm"]
    assert [(x["version"], when(x["term_ends_at"])) for x in waits] == [(1, TERM_END)]
    now.at = TERM_END - US
    refused(cx.act("confirm", deputy, digest="0" * 64), 409, "digest_mismatch")
    after = cx.done("confirm", deputy)
    assert (after["state"], after["confirmed_by_id"], after["use_by"]) == ("active", cx.users[CHIEF], deputy["use_by"])
    assert cx.waiting(CHIEF)["confirm"] == [] and [x["version"] for x in cx.waiting(CHIEF)["in_force"]] == [1]
    now.at = TERM_END + timedelta(days=50)
    assert cx.usable() == 1
    refused(cx.act("confirm", deputy), 409, "wrong_state")                      # nothing is left to confirm
    cx.account(CHIEF, False)                                 # the holder counts as the approver from here
    assert cx.see(deputy)["pause_reason"] == "account_inactive"


def test_a_confirmation_is_the_holders_and_comes_in_time(cx, now, deputy):
    for who in (OTHER, TOP):
        refused(cx.act("confirm", deputy, who), 403, "not_your_turn")
    now.at = TERM_END
    refused(cx.act("confirm", deputy), 409, "paused")
    assert cx.rows()[0]["confirmed_by_id"] is None


def test_the_proposer_and_a_person_below_them_do_not_confirm(cx, now, deputy):
    cx.hold("c", IT, replaces=True)
    refused(cx.act("confirm", deputy, IT), 403, "self")
    cx.hold("c", BELOW, replaces=True)
    refused(cx.act("confirm", deputy, BELOW), 403, "reports_to_proposer")


def test_a_deputys_end_by_hand_pauses_too(cx, now, deputy):
    with cx.db() as s:
        term = s.scalar(select(A.OrgPositionDeputy.id))
    cx.change("end_deputy", position_id=cx.pos("c"), deputy_id=term)
    assert cx.usable() is None


def test_an_approval_by_a_holder_needs_no_confirmation(cx, now):
    v = cx.in_use()
    refused(cx.act("confirm", v), 409, "wrong_state")
    two = cx.propose()
    refused(cx.act("confirm", two), 409, "wrong_state")


def test_a_deputy_who_becomes_the_holder_still_stands_on_the_deputys_term(cx, now, deputy):
    now.to(2026, 3, 4, 9)
    cx.hold("c", OTHER, replaces=True)
    now.at = TERM_END
    assert cx.state(deputy) == "paused"
    assert cx.done("resume", deputy, OTHER)["state"] == "active"


# ---------- rejection, a newer proposal, revocation ----------

def test_a_rejection_is_final_and_does_not_move_up(cx, now):
    v = cx.propose()
    for bad in ("", "   ", "x" * 501):
        assert cx.act("reject", v, reason=bad).status_code == 422
    refused(cx.act("reject", v, digest="0" * 64), 409, "digest_mismatch")
    refused(cx.act("reject", v, TOP), 403, "not_your_turn")
    after = cx.done("reject", v)
    assert (after["state"], after["ended_by_id"], after["rejection_reason"]) == ("rejected", cx.users[CHIEF],
                                                                               "Not needed now (fixture)")
    now.at = FIRST_DUE
    for who in (CHIEF, TOP):
        refused(cx.act("approve", v, who), 409, "wrong_state")
        refused(cx.act("reject", v, who), 409, "wrong_state")
    assert "Not needed" not in json.dumps([e.detail for e in cx.events()])      # the words stay in the version
    assert cx.waiting(TOP)["decide"] == []


def test_a_newer_proposal_ends_the_one_that_waits_and_no_approval(cx, now):
    one = cx.in_use()
    two = cx.propose(secret_ref="other-mail-secret")
    now.to(2026, 3, 3, 8)
    three = cx.propose()
    assert [cx.state(v) for v in (one, two, three)] == ["active", "superseded", "proposed"]
    assert cx.see(two)["ended_by_id"] == cx.users[IT] and cx.see(two)["steps"][0]["outcome"] == "ended"
    refused(cx.act("approve", two), 409, "wrong_state")
    refused(cx.act("approve", three, digest=two["digest"]), 409, "digest_mismatch")
    assert [x["version"] for x in cx.waiting(CHIEF)["decide"]] == [3] and cx.usable() == 1
    assert cx.events("superseded")[0].detail["by_version"] == 3
    cx.done("approve", three)
    assert (cx.state(one), cx.usable()) == ("superseded", None)
    assert cx.activate(three).status_code == 200 and cx.usable() == 3


def test_a_refused_proposal_does_not_end_the_one_that_waits(cx, now):
    v = cx.propose()
    refused(cx.try_propose(IT2), 403, "no_right_to_propose")
    refused(cx.try_propose(expected=0), 409, "stale_version")
    assert cx.try_propose(mailbox="intake@fixture-org.com").status_code == 422
    assert cx.state(v) == "proposed"


def test_a_proposal_that_ran_out_unnoticed_is_lapsed_not_superseded(cx, now):
    cx.propose()
    now.at = SECOND_DUE + timedelta(days=1)
    cx.propose()
    assert [(r["status"], r["ended_at"]) for r in cx.rows()] == [("lapsed", SECOND_DUE), ("proposed", None)]


@pytest.mark.parametrize("who", [IT, IT2, CHIEF])
def test_an_account_admin_or_the_holder_of_the_approving_position_revokes(cx, now, who):
    v = cx.in_use()
    r = cx.act("revoke", v, who) if who == CHIEF else cx.revoke(v, who)
    assert r.status_code == 200 and (r.json()["state"], r.json()["ended_by_id"]) == ("revoked", cx.users[who])
    assert cx.usable() is None
    refused(cx.revoke(v), 409, "wrong_state")
    refused(cx.act("resume", v), 409, "wrong_state")
    refused(cx.activate(v), 409, "wrong_state")


def test_nobody_else_revokes(cx, now, deputy):
    for who in (TOP, OTHER):
        refused(cx.act("revoke", deputy, who), 403, "not_your_turn")
    assert cx.act("revoke", deputy, BELOW).status_code == 404 and cx.usable() == 1


def test_a_paused_connector_can_be_revoked(cx, now):
    v = cx.in_use()
    cx.account(CHIEF, False)
    assert cx.revoke(v).json()["state"] == "revoked"
    cx.account(CHIEF, True)
    refused(cx.act("resume", v), 409, "wrong_state")


# ---------- approvals of the old rule ----------

def test_an_approval_of_slice_13_is_history_and_never_usable(cx, now):
    with cx.db() as s:
        s.add(ConnectorVersion(connector="mail", version=1, config_json=CS.dumps(CONFIG),
                               digest=CS._digest("mail", 1, CONFIG), status="approved", proposed_by_id=cx.users[IT],
                               proposed_at=START, approved_by_id=cx.users[IT2], approved_at=START))
        s.add(ConnectorVersion(connector="mail", version=2, config_json=CS.dumps(CONFIG),
                               digest=CS._digest("mail", 2, CONFIG), status="proposed", proposed_by_id=cx.users[IT],
                               proposed_at=START))
        s.commit()
    one, two = cx.overview()["versions"]
    assert (one["state"], two["state"], cx.usable(), cx.overview()["approved_version"]) == ("old_rule", "old_rule",
                                                                                          None, None)
    refused(cx.activate(one), 409, "wrong_state")
    refused(cx.revoke(one), 409, "wrong_state")
    for v in (one, two):
        for what in ("approve", "resume", "confirm"):
            assert cx.act(what, v).status_code == 404        # it has no route: nobody but an account admin sees it
    assert cx.waiting(CHIEF) == {"decide": [], "confirm": [], "resume": [], "in_force": [], "positions": {},
                                 "people": {}}
    three = cx.propose()
    cx.done("approve", three)
    assert [r["status"] for r in cx.rows()] == ["superseded", "superseded", "approved"]


# ---------- what an approver sees ----------

def test_an_approver_reads_exactly_what_they_decide_and_nobody_else_does(cx, now):
    v = cx.propose()
    mine = cx.waiting(CHIEF)
    assert [(x["version"], x["digest"], x["configuration"]) for x in mine["decide"]] == [(1, v["digest"], CONFIG)]
    assert mine["positions"][str(cx.pos("c"))] == "Position C" and mine["people"] == {
        str(cx.users[IT]): "Fixture IT Head"}
    assert "fixture-org.example" not in json.dumps({k: x for k, x in mine.items() if k in ("positions", "people")})
    for who in (TOP, IT, IT2, BELOW, MA, ORG, OTHER):
        assert cx.waiting(who)["decide"] == [], who
    for who in (BELOW, MA, ORG, OTHER):
        for what in ("approve", "reject", "confirm", "resume", "revoke"):
            assert cx.act(what, v, who).status_code == 404, (who, what)
        assert cx.api.as_(who).get(ADMIN_BASE).status_code == 403
    now.at = FIRST_DUE
    assert cx.waiting(CHIEF)["decide"] == [] and [x["version"] for x in cx.waiting(TOP)["decide"]] == [1]


def test_every_new_action_needs_a_fresh_step_up_and_a_person(cx, now):
    v = cx.propose()
    calls = [("get", BASE, None), ("post", f"{ADMIN_BASE}/versions/1/activate", {"digest": v["digest"]})]
    calls += [("post", f"{BASE}/mail/versions/1/{w}", {"digest": v["digest"], **({"reason": "No"} if w == "reject"
                                                                                 else {})})
              for w in ("approve", "reject", "confirm", "resume", "revoke")]
    before = cx.tables()
    for who in (CHIEF, IT):
        for method, url, body in calls:
            for headers, status in (({"X-Test-Step-Up": "stale"}, 401), ({"X-Test-Principal-Kind": "agent"}, 403),
                                    ({"X-Test-Principal-Kind": "telegram"}, 403)):
                p = cx.api.as_(who)
                p.h = p.h | headers
                r = p.get(url) if method == "get" else p.post(url, body)
                assert r.status_code == status, (who, url, headers, r.text)
    assert cx.tables() == before


def test_the_service_refuses_an_actor_who_is_not_a_signed_in_person(cx, now):
    v = cx.propose()
    with cx.db() as s:
        chief, it = s.get(User, cx.users[CHIEF]), s.get(User, cx.users[IT])
        for kind in ("agent", "telegram", "system", None):
            s.info["actor_kind"] = kind
            for fn in (lambda: CS.approve(s, chief, "mail", 1, digest=v["digest"]),
                       lambda: CS.reject(s, chief, "mail", 1, digest=v["digest"], reason="No"),
                       lambda: CS.confirm(s, chief, "mail", 1, digest=v["digest"]),
                       lambda: CS.resume(s, chief, "mail", 1, digest=v["digest"]),
                       lambda: CS.revoke(s, chief, "mail", 1),
                       lambda: CS.activate(s, it, "mail", 1, digest=v["digest"])):
                with pytest.raises(CS.Forbidden):
                    fn()


# ---------- the structure changes while a proposal waits ----------

def test_a_waiting_proposal_keeps_its_route(cx, now):
    v = cx.propose()
    cx.change("add_position", title="Position N", department_id=None, above_id=cx.pos("t"), step_limit_days=None)
    cx.hold("n", OTHER)
    cx.change("add_power", position_id=cx.pos("n"), action="approve", subject=TC)
    cx.change("move_position", position_id=cx.pos("i"), above_id=cx.pos("n"))
    assert [st["position_id"] for st in cx.see(v)["steps"]] == [cx.pos("c"), cx.pos("t")]
    assert cx.act("approve", v, OTHER).status_code == 404
    assert cx.done("approve", v, CHIEF)["state"] == "approved"


def test_a_position_that_gets_the_power_later_does_not_join_the_route(make, now):
    cx = make([place("t", None, TOP, APPROVES), place("c", "t", CHIEF), place("i", "c", IT, PROPOSES)])
    v = cx.propose()
    cx.change("add_power", position_id=cx.pos("c"), action="approve", subject=TC)
    assert cx.act("approve", v, CHIEF).status_code == 404 and cx.turn(v) == cx.pos("t")


def test_a_new_holder_decides_for_the_position(cx, now):
    v = cx.propose()
    cx.hold("c", OTHER, replaces=True)
    assert cx.act("approve", v, CHIEF).status_code == 404
    assert cx.done("approve", v, OTHER)["approved_by_id"] == cx.users[OTHER]


def test_a_new_topmost_position_does_not_join_a_running_route(cx, now):
    v = cx.propose()
    cx.operator(lambda s: OP.new_topmost(s, "Position Z", mail(OTHER)))
    now.at = FIRST_DUE
    assert cx.turn(v) == cx.pos("t")
    now.at = SECOND_DUE
    assert cx.state(v) == "lapsed"


# ---------- every change of a right is noticed in its own transaction ----------

def test_a_change_and_what_it_does_to_the_connector_are_one_transaction(cx, now):
    cx.in_use()
    with cx.db() as s:
        s.info["actor_kind"] = "human"
        AS.set_disabled(s, cx.api.as_(IT).c.app.state.auth, s.get(User, cx.users[IT2]), cx.users[CHIEF], True)
        assert s.scalar(select(ConnectorPause.id)) is not None
        s.rollback()
    assert cx.rows(ConnectorPause) == [] and cx.usable() == 1


# What decides whether a person may decide, and has no date. Every function that writes one of these does it inside
# ``changing_rights``; the exceptions make a person or the very first account, who has nothing to lose yet.
UNDATED = {"active", "role", "platform_role", "status", "closed_at", "topmost"}
WRITERS = {"auth/service.py", "services/org.py", "structure/service.py", "structure/operator.py"}
EXEMPT = {
    ("auth/service.py", "_issue_link"), ("auth/service.py", "_supersede_open_actions"),        # an account request
    ("auth/service.py", "_open_link"), ("auth/service.py", "setup_confirm:action"),
    ("auth/service.py", "bootstrap_admin"), ("auth/service.py", "bootstrap_admin:user"),
    ("services/org.py", "deactivate_department"), ("services/org.py", "reactivate_department"),  # not a person
    ("structure/service.py", "_apply_person"), ("structure/service.py", "_apply"),             # called inside it
    ("structure/service.py", "_close_all"), ("structure/service.py", "set_line"),
    ("structure/service.py", "approve:c"), ("structure/service.py", "reject:c"),               # the change's own status
    ("structure/service.py", "save_holidays"),
}


def _unguarded(path: Path, name: str) -> set[tuple[str, str]]:
    """The functions of a module that write one of ``UNDATED`` outside a ``with changing_rights(...)``."""
    found: set[tuple[str, str]] = set()

    def visit(node: ast.AST, function: str, guarded: bool) -> None:
        if isinstance(node, ast.FunctionDef):
            function, guarded = node.name, False
        if isinstance(node, ast.With) and any(isinstance(i.context_expr, ast.Call) and ast.unparse(
                i.context_expr.func).endswith("changing_rights") for i in node.items):
            guarded = True
        if isinstance(node, ast.Assign) and not guarded:
            for t in node.targets:
                for e in t.elts if isinstance(t, ast.Tuple) else [t]:
                    if isinstance(e, ast.Attribute) and e.attr in UNDATED:
                        found.add((name, function if (name, function) in EXEMPT
                                   else f"{function}:{ast.unparse(e.value)}"))
        for child in ast.iter_child_nodes(node):
            visit(child, function, guarded)
    visit(ast.parse(path.read_text(encoding="utf-8")), "", False)
    return found


def test_every_function_that_changes_a_right_says_so():
    package = Path(qms_os.__file__).parent
    found = set().union(*(_unguarded(package / n, n) for n in WRITERS))
    assert found - EXEMPT == set()
    source = {n: (package / n).read_text(encoding="utf-8") for n in WRITERS}
    assert {n: t.count("changing_rights(s):") for n, t in source.items()} == {
        "auth/service.py": 6, "services/org.py": 3, "structure/service.py": 2, "structure/operator.py": 7}


def test_nothing_else_writes_a_persons_role_or_account(cx):
    """Any other module that starts to do so must be looked at here."""
    package = Path(qms_os.__file__).parent
    writers = set()
    for p in package.rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and n.attr in ("platform_role", "role",
                                                                                           "active"):
                writers.add(p.relative_to(package).as_posix())
    assert writers <= WRITERS


# ---------- the operator's command, the database ----------

def test_the_command_writes_down_what_time_has_decided_and_decides_nothing(cx, now):
    v = cx.propose()
    now.at = FIRST_DUE
    said: list[str] = []
    assert COMMAND.main(["record"], maker=cx.db, write=said.append) == 0
    assert said == ["Open versions of connectors looked at: 1."]
    assert [e.detail["position_id"] for e in cx.events("step_ran_out")] == [cx.pos("c")]
    e = cx.events("step_ran_out")[0]
    assert (e.actor_id, e.actor_kind, e.channel) == (None, "system", "cli")
    assert cx.state(v) == "proposed"
    now.at = SECOND_DUE
    COMMAND.main(["record"], maker=cx.db, write=said.append)
    COMMAND.main(["record"], maker=cx.db, write=said.append)
    assert said[1:] == ["Open versions of connectors looked at: 1.", "Open versions of connectors looked at: 0."]
    assert len(cx.events("lapsed")) == 1


@pytest.mark.parametrize("values", [
    {"status": "approved"}, {"status": "lapsed"}, {"status": "void", "ended_at": START},
    {"status": "rejected", "ended_at": START, "end_reason": "x"},
    {"status": "approved", "approved_at": START}, {"checked_at": None}, {"calendar_json": None},
    {"activated_at": START}, {"use_by": START}, {"status": "asleep"}])
def test_the_database_refuses_a_version_that_does_not_add_up(cx, now, values):
    cx.propose()
    with cx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(**values))


def test_the_database_refuses_an_approval_by_the_proposer_and_a_second_open_pause(cx, now):
    cx.in_use()
    with cx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(approved_by_id=cx.users[IT]))
    with cx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(activated_at=START + timedelta(days=8)))
    with cx.db() as s, pytest.raises(IntegrityError):
        s.add_all([ConnectorPause(version_id=1, reason="x", paused_at=START) for _ in range(2)])
        s.flush()
    with cx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorApprovalStep).values(outcome="approved", decided_by_id=None))


def test_a_power_or_a_holding_that_lies_in_the_future_gives_no_turn(cx, now):
    cx.end("holding", "c")
    cx.hold("c", OTHER, start="2026-03-03")
    v = cx.propose()
    assert cx.turn(v) == cx.pos("t")
    with cx.db() as s:
        assert s.scalar(select(OrgPositionPower.id).where(OrgPositionPower.position_id == cx.pos("c"))) is not None
