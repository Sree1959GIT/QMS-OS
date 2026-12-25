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
    OrgPosition,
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
def nx(api, engine, now):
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

def test_the_bigger_organisation_moves_up_after_the_limit(nx, now):
    v = nx.propose()
    assert [(st["position_id"], st["limit_days"]) for st in v["steps"]] == [(nx.pos("c"), 3), (nx.pos("t"), 3)]
    assert (v["state"], v["turn_position_id"], when(v["steps"][0]["due_at"])) == ("proposed", nx.pos("c"), FIRST_DUE)
    refused(nx.act("approve", v, TOP), 403, "not_your_turn")
    now.at = FIRST_DUE
    assert nx.turn(v) == nx.pos("t")
    refused(nx.act("approve", v, CHIEF), 403, "not_your_turn")
    after = nx.done("approve", v, TOP)
    assert (after["state"], after["approved_by_id"], after["approving_position_id"], after["approved_as_deputy"]) == (
        "approved", nx.users[TOP], nx.pos("t"), False)
    assert [st["outcome"] for st in after["steps"]] == ["ran_out", "approved"]


def test_the_smaller_organisation_has_one_step_and_then_lapses(make, now):
    nx = make(SMALLER)
    v = nx.propose()
    assert [st["position_id"] for st in v["steps"]] == [nx.pos("t")]
    now.at = FIRST_DUE - US
    assert nx.state(v) == "proposed"
    now.at = FIRST_DUE
    assert (nx.state(v), nx.see(v)["end_reason"]) == ("lapsed", "nobody_approved")
    refused(nx.act("approve", v, TOP), 409, "lapsed")
    refused(nx.act("reject", v, TOP), 409, "lapsed")


def test_the_nearest_position_approves_and_an_it_admin_activates(nx, now):
    v = nx.propose()
    now.to(2026, 3, 3, 9)
    after = nx.done("approve", v)
    assert (after["state"], after["approved_by_id"], when(after["use_by"])) == (
        "approved", nx.users[CHIEF], datetime(2026, 3, 10, 9, tzinfo=UTC))
    assert after["steps"][1]["started_at"] is None and after["turn_position_id"] is None
    assert nx.usable() is None                               # approved is not yet in use
    out = nx.activate(v).json()
    assert (out["state"], out["activated_by_id"]) == ("active", nx.users[IT]) and nx.usable() == 1
    assert [e.action.split(".")[1] for e in nx.events()] == ["proposed", "approved", "activated"]
    assert nx.events()[0].detail == {"connector": "mail", "version": 1, "digest": v["digest"],
                                     "position_id": nx.pos("i"), "route": [nx.pos("c"), nx.pos("t")]}
    assert nx.events()[1].detail == {
        "connector": "mail", "version": 1, "digest": v["digest"], "position_id": nx.pos("c"), "as_deputy": False,
        "use_by": "2026-03-10T09:00:00+00:00", "supersedes": None}


# ---------- time: never an approval, never more time ----------

def test_time_alone_never_approves_anything(nx, now):
    v = nx.propose()
    for days in range(0, 400, 3):
        now.at = START + timedelta(days=days)
        nx.record()
        assert nx.state(v) in ("proposed", "lapsed") and nx.usable() is None
    row = nx.rows()[0]
    assert (row["status"], row["approved_by_id"], row["ended_by_id"], row["ended_at"]) == ("lapsed", None, None,
                                                                                         SECOND_DUE)


@pytest.mark.parametrize("due, who, other", [(FIRST_DUE, CHIEF, TOP), (SECOND_DUE, TOP, CHIEF)])
def test_a_limit_counts_to_the_very_moment(nx, now, due, who, other):
    v = nx.propose()
    now.at = due
    before = nx.tables()
    assert nx.act("approve", v, who).status_code in (403, 409)
    assert nx.tables() == before                             # a refusal writes nothing but its audit event
    now.at = due - US
    refused(nx.act("approve", v, other), 403, "not_your_turn")
    assert nx.done("approve", v, who)["state"] == "approved"


@pytest.mark.parametrize("recorded", [False, True])
def test_a_late_check_gives_no_extra_time(nx, now, recorded):
    """Nobody looked for a week: the second step started when the first ran out, not when somebody noticed."""
    v = nx.propose()
    now.at = SECOND_DUE - timedelta(hours=1)
    if recorded:
        nx.record()
    steps = nx.see(v)["steps"]
    assert [when(st["started_at"]) for st in steps] == [START, FIRST_DUE]
    assert [when(st["due_at"]) for st in steps] == [FIRST_DUE, SECOND_DUE]
    now.at = SECOND_DUE + timedelta(days=30)
    assert (nx.state(v), when(nx.see(v)["ended_at"])) == ("lapsed", SECOND_DUE)
    refused(nx.act("approve", v, TOP), 409, "lapsed")
    nx.record()
    assert (nx.rows()[0]["status"], nx.rows()[0]["ended_at"]) == ("lapsed", SECOND_DUE)


def test_an_own_limit_of_a_position_is_used_and_fixed_with_the_route(make, now):
    nx = make([place("t", None, TOP, APPROVES), place("c", "t", CHIEF, APPROVES, own=1), place("i", "c", IT, PROPOSES)])
    v = nx.propose()
    assert [st["limit_days"] for st in v["steps"]] == [1, 3]
    assert when(v["steps"][0]["due_at"]) == START + timedelta(days=1)
    nx.change("update_position", position_id=nx.pos("c"), title="Position C", department_id=None, step_limit_days=9)
    assert when(nx.see(v)["steps"][0]["due_at"]) == START + timedelta(days=1)


def test_a_change_of_the_settings_moves_no_running_limit(nx, now):
    v = nx.propose()
    nx.change("set_limits", step_limit_days=1, use_limit_days=1, working_week="1111111", time_zone="Asia/Tokyo")
    nx.change("set_holidays", add=[{"day": "2026-03-04", "name": "Fixture holiday E"}], remove=["2026-03-10"])
    now.at = FIRST_DUE
    assert [when(st["due_at"]) for st in nx.see(v)["steps"]] == [FIRST_DUE, SECOND_DUE]
    after = nx.done("approve", v, TOP)
    assert when(after["use_by"]) == FIRST_DUE + timedelta(days=7) and after["time_zone"] == "Europe/Paris"
    two = nx.propose()                                       # the next one starts with the new settings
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
def test_a_step_counts_working_days_on_the_organisations_clock(nx, now, start, due):
    now.at = start
    v = nx.propose()
    assert when(v["steps"][0]["due_at"]) == due
    now.at = due - US
    assert nx.turn(v) == nx.pos("c")
    now.at = due
    assert nx.turn(v) == nx.pos("t")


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

def test_the_proposer_never_approves_in_a_second_position(nx, now):
    """They take over the position whose turn it is. It is passed over at once, and they are still refused."""
    v = nx.propose()
    nx.hold("c", IT, replaces=True)
    assert nx.turn(v) == nx.pos("t") and nx.see(v)["steps"][0]["outcome"] == "passed_over"
    refused(nx.act("approve", v, IT), 403, "self")
    refused(nx.act("approve", v, IT, digest="0" * 64), 403, "self")            # whatever digest they send
    assert nx.done("approve", v, TOP)["state"] == "approved"


def test_the_proposer_never_approves_as_a_deputy(nx, now):
    nx.deputise("c", IT, "2026-03-31")
    v = nx.propose()
    refused(nx.act("approve", v, IT), 403, "self")
    nx.end("holding", "c")                                   # now only the proposer is in that position
    assert nx.turn(v) == nx.pos("t")
    nx.operator(lambda s: OP.add_deputy(s, mail(IT), None, "2026-03-31"))
    refused(nx.act("approve", v, IT), 403, "self")
    refused(nx.act("reject", v, IT), 403, "self")
    assert nx.events("refused")[-1].detail == {"reason": "self", "attempted": "reject"}


def test_the_proposer_who_becomes_the_topmost_holder_has_lost_the_right_to_propose(nx, now):
    v = nx.propose()
    nx.operator(lambda s: OP.set_holder(s, mail(IT)))
    assert (nx.state(v), nx.see(v)["end_reason"]) == ("void", "topmost_holder")
    refused(nx.act("approve", v, IT), 403, "self")
    refused(nx.act("approve", v, CHIEF), 409, "void")
    refused(nx.try_propose(), 403, "no_right_to_propose")


def test_a_person_below_the_proposer_does_not_approve_as_a_deputy(nx, now):
    nx.deputise("c", BELOW, "2026-03-31")
    v = nx.propose()
    assert nx.waiting(BELOW)["decide"] == []
    refused(nx.act("approve", v, BELOW), 403, "reports_to_proposer")
    refused(nx.act("reject", v, BELOW), 403, "reports_to_proposer")
    nx.end("holding", "c")                                   # nobody but the person below is left in that position
    assert nx.turn(v) == nx.pos("t")


def test_ending_the_holding_below_the_proposer_does_not_open_the_way(nx, now):
    nx.deputise("c", BELOW, "2026-03-31")
    v = nx.propose()
    now.to(2026, 3, 3, 10)
    nx.end("holding", "u")
    refused(nx.act("approve", v, BELOW), 403, "reports_to_proposer")
    two = nx.propose()                                       # for a later proposal they are not under the proposer
    assert nx.done("approve", two, BELOW)["approved_as_deputy"] is True


def test_moving_the_position_away_from_under_the_proposer_does_not_open_the_way(nx, now):
    nx.deputise("c", BELOW, "2026-03-31")
    v = nx.propose()
    now.to(2026, 3, 3, 10)
    nx.change("move_position", position_id=nx.pos("u"), above_id=nx.pos("t"))
    refused(nx.act("approve", v, BELOW), 403, "reports_to_proposer")
    assert nx.done("approve", nx.propose(), BELOW)["approved_as_deputy"] is True


def test_a_person_two_levels_below_the_proposer_does_not_approve(make, now):
    nx = make([*BIGGER, place("w", "u", OTHER)])
    nx.deputise("c", OTHER, "2026-03-31")
    refused(nx.act("approve", nx.propose(), OTHER), 403, "reports_to_proposer")


def test_somebody_put_below_the_proposer_afterwards_does_not_approve(nx, now):
    v = nx.propose()
    now.to(2026, 3, 3, 10)
    nx.deputise("u", CHIEF, "2026-03-31")                    # a deputy two levels down counts as well
    assert nx.turn(v) == nx.pos("t")
    refused(nx.act("approve", v, CHIEF), 403, "reports_to_proposer")


def test_an_approver_moved_below_another_position_of_the_proposer_does_not_approve(make, now):
    nx = make([*BIGGER, place("s", "t", IT)])                # the proposer holds a second position, beside the line
    v = nx.propose()
    nx.change("add_position", title="Position N", department_id=None, above_id=nx.pos("s"), step_limit_days=None)
    nx.hold("n", CHIEF)
    refused(nx.act("approve", v, CHIEF), 403, "reports_to_proposer")
    assert nx.turn(v) == nx.pos("t")


# ---------- the Quality Manager ----------

def test_the_quality_manager_does_not_approve_whatever_they_hold(make, now):
    nx = make([place("t", None, TOP, APPROVES), place("q", "t", MA, APPROVES), place("i", "q", IT, PROPOSES)])
    v = nx.propose()
    assert [st["outcome"] for st in v["steps"]] == ["passed_over", None] and v["turn_position_id"] == nx.pos("t")
    refused(nx.act("approve", v, MA), 403, "quality_role")
    refused(nx.act("reject", v, MA), 403, "quality_role")
    assert nx.waiting(MA) == {"decide": [], "confirm": [], "resume": [], "in_force": [], "positions": {}, "people": {}}


def test_an_approver_who_becomes_quality_manager_is_passed_over_and_pauses_what_they_approved(nx, now):
    v = nx.in_use()
    two = nx.propose()
    nx.change("give_role", person_id=nx.users[MA], role="MD", current_role="MA")
    nx.change("give_role", person_id=nx.users[CHIEF], role="MA", current_role="AUDITEE")
    assert (nx.state(v), nx.see(v)["pause_reason"], nx.usable()) == ("paused", "quality_role", None)
    assert nx.turn(two) == nx.pos("t")
    refused(nx.act("resume", v, CHIEF), 403, "quality_role")


def _legacy_quality_admin(nx, who: str) -> None:
    """An account admin with the role MA, which only data from before R-159 can hold: the trigger is taken away."""
    with nx.db() as s:
        for name in ("users_it_or_quality_new", "users_it_or_quality_change"):
            s.execute(text(f"DROP TRIGGER {name}" + (" ON users" if s.bind.dialect.name == "postgresql" else "")))
        s.execute(update(User).where(User.id == nx.users[who]).values(role="MA"))
        s.commit()


def test_an_it_admin_with_the_quality_role_neither_proposes_nor_activates(nx, now):
    v = nx.propose()
    nx.done("approve", v)
    _legacy_quality_admin(nx, IT)
    refused(nx.try_propose(), 403, "quality_role")
    refused(nx.activate(v), 403, "quality_role")
    assert nx.overview()["my_positions"] == []


# ---------- positions nobody can decide for ----------

def test_a_vacant_position_is_passed_over_at_once(make, now):
    nx = make([place("t", None, TOP, APPROVES), place("c", "t", None, APPROVES), place("i", "c", IT, PROPOSES)])
    v = nx.propose()
    first, second = v["steps"]
    assert (first["outcome"], when(first["ended_at"]), when(second["started_at"])) == ("passed_over", START, START)
    assert when(second["due_at"]) == FIRST_DUE
    assert [e.action.split(".")[1] for e in nx.events()] == ["proposed", "step_passed_over"]
    e = nx.events()[1]
    assert (e.actor_id, e.actor_kind) == (None, "system")
    assert e.detail == {"connector": "mail", "version": 1, "digest": v["digest"], "position_id": nx.pos("c"),
                        "step": 1, "ended_at": iso(START)}


def _leave(nx, how: str) -> None:
    """The holder of position C stops being able to decide."""
    if how == "holding":
        nx.end("holding", "c")
    elif how == "power":
        nx.end("power", "c")
    elif how == "disabled":
        nx.account(CHIEF, False)
    elif how == "reset":
        _reset(nx, CHIEF)
    elif how == "inactive":
        nx.account(CHIEF, False)
        nx.person(CHIEF, False)
    elif how == "closed":
        nx.change("move_position", position_id=nx.pos("i"), above_id=nx.pos("t"))
        nx.change("close_position", position_id=nx.pos("c"))


def _reset(nx, who: str) -> None:
    r = nx.api.as_(IT).post(f"/api/v1/admin/accounts/{nx.users[who]}/reset", {"identity_proof": "seen in person"})
    assert r.status_code == 200, r.text
    r = nx.api.as_(IT2).post(f"/api/v1/admin/account-actions/{r.json()['id']}/approve")
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "reset", "inactive", "closed"])
def test_a_position_that_can_no_longer_decide_is_passed_over_at_once(nx, now, how):
    v = nx.propose()
    now.to(2026, 3, 3, 8)
    _leave(nx, how)
    st = nx.see(v)["steps"]
    assert (st[0]["outcome"], when(st[0]["ended_at"]), nx.turn(v)) == ("passed_over", now.at, nx.pos("t"))
    assert when(st[1]["due_at"]) == datetime(2026, 3, 6, 8, tzinfo=UTC)
    assert len(nx.events("step_passed_over")) == 1           # written down in the same transaction, once
    nx.record()
    assert len(nx.events("step_passed_over")) == 1


def test_a_deputy_keeps_the_turn_when_the_holder_cannot_decide(nx, now):
    nx.deputise("c", OTHER, "2026-03-31")
    v = nx.propose()
    nx.account(CHIEF, False)
    assert nx.turn(v) == nx.pos("c")
    nx.account(OTHER, False)
    assert nx.turn(v) == nx.pos("t")


def test_a_person_or_a_position_that_is_closed_decides_nothing_whatever_else_was_left_open(nx, now):
    """The services end a person's sign-in first and a position's powers with it; the rule does not rely on that."""
    v = nx.propose()
    for model, key in ((User, nx.users[CHIEF]), (OrgPosition, nx.pos("c"))):
        with nx.db() as s:
            row = s.get(model, key)
            if model is User:
                row.active = False
            else:
                row.closed_at = now()
            s.flush()
            stored = s.scalar(select(ConnectorVersion).where(ConnectorVersion.version == v["version"]))
            assert A.Org(s).deciders(stored, nx.pos("c"), now()) == {}
            s.rollback()


def test_a_step_ends_when_its_holder_lost_the_sign_in_and_not_at_an_earlier_change(nx, now):
    v = nx.propose()
    now.to(2026, 3, 3, 10)
    nx.end("holding", "u")                                   # a change elsewhere: the step was looked at and ran on
    now.to(2026, 3, 3, 12)
    nx.account(CHIEF, False)
    first, second = nx.see(v)["steps"]
    assert (first["outcome"], when(first["ended_at"])) == ("passed_over", datetime(2026, 3, 3, 12, tzinfo=UTC))
    assert when(second["started_at"]) == datetime(2026, 3, 3, 12, tzinfo=UTC)


@pytest.mark.parametrize("account", ["none", "invited"])
def test_a_holder_who_never_signed_in_is_passed_over(make, now, account):
    nx = make(accounts=(IT, TOP, IT2, ORG))
    if account == "invited":
        with nx.db() as s:
            s.add(UserCredential(user_id=nx.users[CHIEF], status="invited"))
            s.commit()
    assert nx.propose()["turn_position_id"] == nx.pos("t")


def test_a_short_lockout_does_not_count(nx, now):
    v = nx.propose()
    with nx.db() as s:
        s.get(UserCredential, nx.users[CHIEF]).locked_until = now.at + timedelta(minutes=15)
        s.commit()
    assert nx.turn(v) == nx.pos("c")
    nx.done("approve", v)
    assert nx.state(v) == "approved"


@pytest.mark.parametrize("recorded", [False, True])
def test_a_right_that_comes_back_does_not_give_the_turn_back(nx, now, recorded):
    v = nx.propose()
    now.to(2026, 3, 3, 8)
    nx.account(CHIEF, False)
    now.to(2026, 3, 3, 9)
    nx.account(CHIEF, True)
    if recorded:
        nx.record()
    assert nx.turn(v) == nx.pos("t")
    refused(nx.act("approve", v, CHIEF), 403, "not_your_turn")


def test_a_turn_that_came_while_nobody_could_sign_in_is_passed_over_although_nobody_looked(make, now):
    """The second step started on Thursday; its only holder's sign-in works from Friday on. Whoever looks on Friday
    learns that the step was passed over on Thursday, because the change of the account wrote it down first."""
    nx = make([place("t", None, OTHER2, APPROVES), place("c", "t", CHIEF, APPROVES), place("i", "c", IT, PROPOSES)])
    v = nx.propose()
    nx.account(OTHER2, False)
    now.at = FIRST_DUE + timedelta(days=1)
    nx.account(OTHER2, True)
    assert (nx.state(v), when(nx.see(v)["ended_at"])) == ("lapsed", FIRST_DUE)


def test_a_gap_between_two_dated_terms_is_found_afterwards(nx, now):
    """A holding that ends on a day, and another that starts two days later: in between nobody could decide."""
    nx.hold("c", OTHER, replaces=True, end="2026-03-02")
    v = nx.propose()
    nx.hold("c", OTHER, start="2026-03-04")
    now.to(2026, 3, 4, 12)
    st = nx.see(v)["steps"][0]
    assert (st["outcome"], when(st["ended_at"])) == ("passed_over", datetime(2026, 3, 2, 23, tzinfo=UTC))
    refused(nx.act("approve", v, OTHER), 403, "not_your_turn")


def test_nobody_above_refuses_the_proposal(make, now):
    nx = make([place("t", None, TOP), place("c", "t", CHIEF), place("i", "c", IT, PROPOSES)])
    refused(nx.try_propose(), 409, "no_approver")
    assert nx.tables() == [[], [], []] and nx.events("refused")[-1].detail == {"reason": "no_approver",
                                                                              "attempted": "propose"}


@pytest.mark.parametrize("why", ["vacant", "account", "self"])
def test_a_line_in_which_nobody_can_decide_refuses_the_proposal(make, now, why):
    nx = make([place("t", None, None if why == "vacant" else TOP, APPROVES),
               place("c", "t", IT if why == "self" else CHIEF), place("i", "c", IT, PROPOSES)])
    if why == "account":
        nx.account(TOP, False)
    if why == "self":
        nx.operator(lambda s: OP.set_approval_power(s, False))
    refused(nx.try_propose(), 409, "no_approver")
    assert nx.rows() == []


def test_the_last_position_that_becomes_vacant_ends_the_proposal(make, now):
    nx = make(SMALLER)
    v = nx.propose()
    now.to(2026, 3, 3, 8)
    nx.operator(OP.end_holder)
    assert (nx.state(v), nx.see(v)["end_reason"], when(nx.see(v)["ended_at"])) == ("lapsed", "nobody_approved", now.at)


# ---------- who may propose ----------

def test_only_the_holder_of_a_position_with_the_power_proposes(nx, now):
    refused(nx.try_propose(IT2), 403, "no_right_to_propose")                    # an account admin without a position
    refused(nx.try_propose(position="c"), 403, "no_right_to_propose")           # a position they do not hold
    refused(nx.try_propose(position=10**6), 403, "no_right_to_propose")
    nx.deputise("i", IT2, "2026-03-31")
    refused(nx.try_propose(IT2), 403, "no_right_to_propose")                    # a deputy may not
    nx.end("power", "i", action="propose")
    refused(nx.try_propose(), 403, "no_right_to_propose")
    assert nx.rows() == []
    for who in (CHIEF, TOP, ORG, MA):
        assert nx.try_propose(who).status_code == 403


def test_without_a_structure_nothing_is_proposed(make):
    nx = make(False)
    refused(nx.try_propose(position=1), 409, "no_structure")
    assert nx.waiting(CHIEF)["decide"] == []


@pytest.mark.parametrize("missing", ["limits", "time_zone"])
def test_without_limits_or_a_time_zone_nothing_is_proposed(make, missing):
    nx = make(None, False)
    if missing == "time_zone":                               # limits saved in slice 13b, before there was a zone
        with nx.db() as s:
            row = s.get(OrgStructure, 1)
            row.step_limit_days, row.use_limit_days, row.working_week = 3, 7, "1111100"
            s.commit()
    refused(nx.try_propose(), 409, "limits_not_set")
    assert nx.rows() == []
    nx.change("set_limits", **LIMITS)
    assert nx.propose()["state"] == "proposed"


# ---------- the proposer loses the right ----------

def _proposer_leaves(nx, how: str) -> str:
    """Takes the right to propose away; returns the reason to expect."""
    if how == "holding":
        nx.end("holding", "i")
    elif how == "power":
        nx.end("power", "i", action="propose")
    elif how == "disabled":
        nx.account(IT, False)
    elif how == "inactive":
        nx.account(IT, False)
        nx.person(IT, False)
    elif how == "admin":
        nx.operator(lambda s: AS.revoke_account_admin(s, mail(IT)))
    elif how == "closed":
        nx.change("move_position", position_id=nx.pos("u"), above_id=nx.pos("t"))
        nx.change("close_position", position_id=nx.pos("i"))
    elif how == "replaced":
        nx.hold("i", OTHER, replaces=True)
    return {"holding": "holding_ended", "power": "power_ended", "disabled": "account_inactive",
            "inactive": "account_inactive", "admin": "account_admin_lost", "closed": "position_closed",
            "replaced": "holding_ended"}[how]


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "inactive", "admin", "closed", "replaced"])
def test_a_proposal_is_void_when_its_proposer_loses_the_right(nx, now, how):
    v = nx.propose()
    now.to(2026, 3, 3, 8)
    reason = _proposer_leaves(nx, how)
    seen = nx.see(v)
    assert (seen["status"], seen["state"], seen["end_reason"], when(seen["ended_at"])) == ("void", "void", reason,
                                                                                         now.at)
    refused(nx.act("approve", v, CHIEF), 409, "void")
    assert nx.waiting(CHIEF)["decide"] == []
    e = nx.events("void")
    assert len(e) == 1 and e[0].detail == {"connector": "mail", "version": 1, "digest": v["digest"], "reason": reason,
                                           "ended_at": iso(now.at)}


def test_a_void_proposal_stays_void_when_the_right_comes_back(nx, now):
    v = nx.propose()
    now.to(2026, 3, 3, 8)
    nx.account(IT, False)
    nx.account(IT, True)
    nx.end("holding", "i")
    nx.hold("i", IT)
    assert nx.state(v) == "void"
    refused(nx.act("approve", v, CHIEF), 409, "void")
    assert nx.propose()["version"] == 2


def test_a_holding_with_an_end_makes_the_proposal_void_at_that_moment_whoever_looks(nx, now):
    nx.hold("i", IT2, replaces=True, end="2026-03-03")
    v = nx.propose(IT2)
    nx.hold("i", IT2, start="2026-03-05")
    now.to(2026, 3, 5, 9)                                    # they hold it again, and nobody looked in between
    assert (nx.state(v), when(nx.see(v)["ended_at"])) == ("void", datetime(2026, 3, 3, 23, tzinfo=UTC))
    refused(nx.act("approve", v, CHIEF), 409, "void")


def test_the_limit_that_ran_out_before_the_right_was_lost_counts_first(make, now):
    nx = make(SMALLER)
    v = nx.propose()
    now.at = FIRST_DUE + timedelta(days=1)
    nx.account(IT, False)
    assert (nx.state(v), when(nx.see(v)["ended_at"])) == ("lapsed", FIRST_DUE)


@pytest.mark.parametrize("how", ["holding", "power", "disabled", "admin"])
def test_losing_the_right_to_propose_after_the_approval_changes_nothing(nx, now, how):
    nx.in_use()
    now.to(2026, 3, 3, 8)
    _proposer_leaves(nx, how)
    assert nx.usable() == 1


# ---------- using the approval ----------

def test_an_approval_not_used_in_time_lapses(nx, now):
    v = nx.propose()
    nx.done("approve", v)
    now.at = START + timedelta(days=7)
    assert (nx.state(v), nx.see(v)["end_reason"], when(nx.see(v)["ended_at"])) == ("lapsed", "not_used", now.at)
    refused(nx.activate(v), 409, "lapsed")
    refused(nx.revoke(v), 409, "lapsed")
    assert nx.overview()["approved_version"] is None
    nx.record()
    assert nx.rows()[0]["status"] == "lapsed" and nx.events("lapsed")[0].detail["reason"] == "not_used"


def test_an_approval_is_used_until_the_last_moment_and_then_has_no_limit(nx, now):
    v = nx.propose()
    nx.done("approve", v)
    now.at = START + timedelta(days=7) - US
    assert nx.activate(v).status_code == 200
    now.at = START + timedelta(days=300)
    assert (nx.state(v), nx.usable()) == ("active", 1)


def test_who_activates_and_what(nx, now):
    v = nx.propose()
    refused(nx.activate(v), 409, "wrong_state")                                 # not approved
    nx.done("approve", v)
    refused(nx.activate(v, digest="0" * 64), 409, "digest_mismatch")
    refused(nx.activate(v, IT2), 403, "no_right_to_propose")
    assert nx.activate(v, CHIEF).status_code == 403 and nx.activate(v, TOP).status_code == 403
    nx.hold("i", IT2, replaces=True)
    assert nx.activate(v, IT2).json()["activated_by_id"] == nx.users[IT2]
    refused(nx.activate(v, IT2), 409, "wrong_state")                            # once


# ---------- the approver loses the right: the connector stands still ----------

@pytest.mark.parametrize("how, reason", [("holding", "holding_ended"), ("power", "power_ended"),
                                         ("disabled", "account_inactive"), ("reset", "account_inactive"),
                                         ("inactive", "account_inactive"), ("closed", "position_closed")])
def test_a_connector_pauses_when_its_approver_loses_the_right(nx, now, how, reason):
    v = nx.in_use()
    now.to(2026, 3, 20, 8)
    _leave(nx, how)
    seen = nx.see(v)
    assert (seen["status"], seen["state"], seen["pause_reason"], when(seen["paused_at"])) == ("approved", "paused",
                                                                                            reason, now.at)
    assert nx.usable() is None
    assert [(p["reason"], p["paused_at"], p["resumed_at"]) for p in nx.rows(ConnectorPause)] == [(reason, now.at, None)]
    assert len(nx.events("paused")) == 1 and nx.events("paused")[0].detail["reason"] == reason


def test_a_right_that_comes_back_does_not_resume_the_connector(nx, now):
    v = nx.in_use()
    for off, on in ((lambda: nx.account(CHIEF, False), lambda: nx.account(CHIEF, True)),
                    (lambda: nx.end("holding", "c"), lambda: nx.hold("c", CHIEF)),
                    (lambda: nx.end("power", "c"),
                     lambda: nx.change("add_power", position_id=nx.pos("c"), action="approve", subject=TC))):
        now.at += timedelta(hours=1)
        off()
        on()
        assert (nx.state(v), nx.usable()) == ("paused", None)
        now.at += timedelta(hours=1)
        assert nx.usable() is None
        assert nx.done("resume", v)["state"] == "active" and nx.usable() == 1
    assert len(nx.rows(ConnectorPause)) == 3 and len(nx.see(v)["resumed"]) == 3


def test_a_gap_in_the_approvers_dated_terms_pauses_the_connector_whoever_looks(nx, now):
    nx.hold("c", OTHER, replaces=True, end="2026-03-03")
    v = nx.in_use(OTHER)
    nx.hold("c", OTHER, start="2026-03-05")
    now.to(2026, 3, 5, 9)
    assert (nx.state(v), when(nx.see(v)["paused_at"])) == ("paused", datetime(2026, 3, 3, 23, tzinfo=UTC))
    assert nx.usable() is None
    assert nx.done("resume", v, OTHER)["state"] == "active"


def test_only_the_present_holder_resumes_a_paused_connector(nx, now):
    v = nx.in_use()
    refused(nx.act("resume", v), 409, "wrong_state")                            # it is not paused
    nx.hold("c", OTHER, replaces=True)
    nx.deputise("c", OTHER2, "2026-03-31")
    assert nx.act("resume", v, CHIEF).status_code == 404                        # no longer in a position of the route
    refused(nx.act("resume", v, OTHER2), 403, "not_your_turn")                  # a deputy does not
    refused(nx.act("resume", v, TOP), 403, "not_your_turn")                     # and it never moves up
    refused(nx.act("resume", v, OTHER, digest="0" * 64), 409, "digest_mismatch")
    assert [x["version"] for x in nx.waiting(OTHER)["resume"]] == [1] and nx.waiting(OTHER2)["resume"] == []
    after = nx.done("resume", v, OTHER)
    assert (after["state"], after["resumed"][0]["by_id"], after["approved_by_id"]) == ("active", nx.users[OTHER],
                                                                                     nx.users[CHIEF])
    nx.account(OTHER, False)                                 # the connector now stands on the one who resumed it
    assert nx.state(v) == "paused"


def test_the_proposer_does_not_resume_their_own_connector(nx, now):
    v = nx.in_use()
    nx.hold("c", IT, replaces=True)
    refused(nx.act("resume", v, IT), 403, "self")
    assert nx.waiting(IT)["resume"] == [] and nx.usable() is None


def test_a_person_below_the_proposer_does_not_resume_it(nx, now):
    v = nx.in_use()
    nx.hold("c", BELOW, replaces=True)
    refused(nx.act("resume", v, BELOW), 403, "reports_to_proposer")


def test_a_connector_whose_position_is_vacant_stays_paused_and_a_new_version_is_the_way_out(nx, now):
    v = nx.in_use()
    nx.end("holding", "c")
    now.at += timedelta(days=200)
    assert nx.state(v) == "paused"
    refused(nx.act("resume", v, TOP), 403, "not_your_turn")
    two = nx.propose()
    assert nx.turn(two) == nx.pos("t")
    nx.done("approve", two, TOP)
    assert (nx.state(v), nx.state(two)) == ("superseded", "approved")


def test_a_pause_before_the_first_use_blocks_the_activation_and_stops_no_limit(nx, now):
    v = nx.propose()
    use_by = when(nx.done("approve", v)["use_by"])
    nx.account(CHIEF, False)
    refused(nx.activate(v), 409, "paused")
    nx.account(CHIEF, True)
    refused(nx.activate(v), 409, "paused")
    now.at = use_by - timedelta(hours=1)
    assert when(nx.done("resume", v)["use_by"]) == use_by
    nx.account(CHIEF, False)
    now.at = use_by
    assert nx.state(v) == "lapsed"
    nx.account(CHIEF, True)
    refused(nx.act("resume", v), 409, "lapsed")


# ---------- a deputy's approval ----------

@pytest.fixture
def deputy(nx, now):
    """A version approved by a deputy whose term ends with 4 March, and activated."""
    nx.deputise("c", OTHER, "2026-03-04")
    v = nx.in_use(OTHER)
    assert v["approved_as_deputy"] is True
    return v


TERM_END = datetime(2026, 3, 4, 23, tzinfo=UTC)


def test_a_deputys_approval_pauses_when_the_term_ends(nx, now, deputy):
    now.at = TERM_END - US
    assert nx.usable() == 1
    now.at = TERM_END
    assert (nx.usable(), nx.state(deputy), nx.see(deputy)["pause_reason"]) == (None, "paused", "term_ended")
    assert nx.done("resume", deputy, CHIEF)["state"] == "active"                # the holder approves it again


def test_the_holder_confirms_a_deputys_approval_before_the_term_ends(nx, now, deputy):
    waits = nx.waiting(CHIEF)["confirm"]
    assert [(x["version"], when(x["term_ends_at"])) for x in waits] == [(1, TERM_END)]
    now.at = TERM_END - US
    refused(nx.act("confirm", deputy, digest="0" * 64), 409, "digest_mismatch")
    after = nx.done("confirm", deputy)
    assert (after["state"], after["confirmed_by_id"], after["use_by"]) == ("active", nx.users[CHIEF], deputy["use_by"])
    assert nx.waiting(CHIEF)["confirm"] == [] and [x["version"] for x in nx.waiting(CHIEF)["in_force"]] == [1]
    now.at = TERM_END + timedelta(days=50)
    assert nx.usable() == 1
    refused(nx.act("confirm", deputy), 409, "wrong_state")                      # nothing is left to confirm
    nx.account(CHIEF, False)                                 # the holder counts as the approver from here
    assert nx.see(deputy)["pause_reason"] == "account_inactive"


def test_a_confirmation_is_the_holders_and_comes_in_time(nx, now, deputy):
    for who in (OTHER, TOP):
        refused(nx.act("confirm", deputy, who), 403, "not_your_turn")
    now.at = TERM_END
    refused(nx.act("confirm", deputy), 409, "paused")
    assert nx.rows()[0]["confirmed_by_id"] is None


def test_the_proposer_and_a_person_below_them_do_not_confirm(nx, now, deputy):
    nx.hold("c", IT, replaces=True)
    refused(nx.act("confirm", deputy, IT), 403, "self")
    nx.hold("c", BELOW, replaces=True)
    refused(nx.act("confirm", deputy, BELOW), 403, "reports_to_proposer")


def test_a_deputys_end_by_hand_pauses_too(nx, now, deputy):
    with nx.db() as s:
        term = s.scalar(select(A.OrgPositionDeputy.id))
    nx.change("end_deputy", position_id=nx.pos("c"), deputy_id=term)
    assert nx.usable() is None


def test_an_approval_by_a_holder_needs_no_confirmation(nx, now):
    v = nx.in_use()
    refused(nx.act("confirm", v), 409, "wrong_state")
    two = nx.propose()
    refused(nx.act("confirm", two), 409, "wrong_state")


def test_a_deputy_who_becomes_the_holder_still_stands_on_the_deputys_term(nx, now, deputy):
    now.to(2026, 3, 4, 9)
    nx.hold("c", OTHER, replaces=True)
    now.at = TERM_END
    assert nx.state(deputy) == "paused"
    assert nx.done("resume", deputy, OTHER)["state"] == "active"


# ---------- rejection, a newer proposal, revocation ----------

def test_a_rejection_is_final_and_does_not_move_up(nx, now):
    v = nx.propose()
    for bad in ("", "   ", "x" * 501):
        assert nx.act("reject", v, reason=bad).status_code == 422
    refused(nx.act("reject", v, digest="0" * 64), 409, "digest_mismatch")
    refused(nx.act("reject", v, TOP), 403, "not_your_turn")
    after = nx.done("reject", v)
    assert (after["state"], after["ended_by_id"], after["rejection_reason"]) == ("rejected", nx.users[CHIEF],
                                                                               "Not needed now (fixture)")
    now.at = FIRST_DUE
    for who in (CHIEF, TOP):
        refused(nx.act("approve", v, who), 409, "wrong_state")
        refused(nx.act("reject", v, who), 409, "wrong_state")
    assert "Not needed" not in json.dumps([e.detail for e in nx.events()])      # the words stay in the version
    assert nx.waiting(TOP)["decide"] == []


def test_a_newer_proposal_ends_the_one_that_waits_and_no_approval(nx, now):
    one = nx.in_use()
    two = nx.propose(secret_ref="other-mail-secret")
    now.to(2026, 3, 3, 8)
    three = nx.propose()
    assert [nx.state(v) for v in (one, two, three)] == ["active", "superseded", "proposed"]
    assert nx.see(two)["ended_by_id"] == nx.users[IT] and nx.see(two)["steps"][0]["outcome"] == "ended"
    refused(nx.act("approve", two), 409, "wrong_state")
    refused(nx.act("approve", three, digest=two["digest"]), 409, "digest_mismatch")
    assert [x["version"] for x in nx.waiting(CHIEF)["decide"]] == [3] and nx.usable() == 1
    assert nx.events("superseded")[0].detail["by_version"] == 3
    nx.done("approve", three)
    assert (nx.state(one), nx.usable()) == ("superseded", None)
    assert nx.activate(three).status_code == 200 and nx.usable() == 3


def test_a_refused_proposal_does_not_end_the_one_that_waits(nx, now):
    v = nx.propose()
    refused(nx.try_propose(IT2), 403, "no_right_to_propose")
    refused(nx.try_propose(expected=0), 409, "stale_version")
    assert nx.try_propose(mailbox="intake@fixture-org.com").status_code == 422
    assert nx.state(v) == "proposed"


def test_a_proposal_that_ran_out_unnoticed_is_lapsed_not_superseded(nx, now):
    nx.propose()
    now.at = SECOND_DUE + timedelta(days=1)
    nx.propose()
    assert [(r["status"], r["ended_at"]) for r in nx.rows()] == [("lapsed", SECOND_DUE), ("proposed", None)]


@pytest.mark.parametrize("who", [IT, IT2, CHIEF])
def test_an_account_admin_or_the_holder_of_the_approving_position_revokes(nx, now, who):
    v = nx.in_use()
    r = nx.act("revoke", v, who) if who == CHIEF else nx.revoke(v, who)
    assert r.status_code == 200 and (r.json()["state"], r.json()["ended_by_id"]) == ("revoked", nx.users[who])
    assert nx.usable() is None
    refused(nx.revoke(v), 409, "wrong_state")
    refused(nx.act("resume", v), 409, "wrong_state")
    refused(nx.activate(v), 409, "wrong_state")


def test_nobody_else_revokes(nx, now, deputy):
    for who in (TOP, OTHER):
        refused(nx.act("revoke", deputy, who), 403, "not_your_turn")
    assert nx.act("revoke", deputy, BELOW).status_code == 404 and nx.usable() == 1


def test_a_paused_connector_can_be_revoked(nx, now):
    v = nx.in_use()
    nx.account(CHIEF, False)
    assert nx.revoke(v).json()["state"] == "revoked"
    nx.account(CHIEF, True)
    refused(nx.act("resume", v), 409, "wrong_state")


# ---------- approvals of the old rule ----------

def test_an_approval_of_slice_13_is_history_and_never_usable(nx, now):
    with nx.db() as s:
        s.add(ConnectorVersion(connector="mail", version=1, config_json=CS.dumps(CONFIG),
                               digest=CS._digest("mail", 1, CONFIG), status="approved", proposed_by_id=nx.users[IT],
                               proposed_at=START, approved_by_id=nx.users[IT2], approved_at=START))
        s.add(ConnectorVersion(connector="mail", version=2, config_json=CS.dumps(CONFIG),
                               digest=CS._digest("mail", 2, CONFIG), status="proposed", proposed_by_id=nx.users[IT],
                               proposed_at=START))
        s.commit()
    one, two = nx.overview()["versions"]
    assert (one["state"], two["state"], nx.usable(), nx.overview()["approved_version"]) == ("old_rule", "old_rule",
                                                                                          None, None)
    refused(nx.activate(one), 409, "wrong_state")
    refused(nx.revoke(one), 409, "wrong_state")
    for v in (one, two):
        for what in ("approve", "resume", "confirm"):
            assert nx.act(what, v).status_code == 404        # it has no route: nobody but an account admin sees it
    assert nx.waiting(CHIEF) == {"decide": [], "confirm": [], "resume": [], "in_force": [], "positions": {},
                                 "people": {}}
    three = nx.propose()
    nx.done("approve", three)
    assert [r["status"] for r in nx.rows()] == ["superseded", "superseded", "approved"]


# ---------- what an approver sees ----------

def test_an_approver_reads_exactly_what_they_decide_and_nobody_else_does(nx, now):
    v = nx.propose()
    mine = nx.waiting(CHIEF)
    assert [(x["version"], x["digest"], x["configuration"]) for x in mine["decide"]] == [(1, v["digest"], CONFIG)]
    assert mine["positions"][str(nx.pos("c"))] == "Position C" and mine["people"] == {
        str(nx.users[IT]): "Fixture IT Head"}
    assert "fixture-org.example" not in json.dumps({k: x for k, x in mine.items() if k in ("positions", "people")})
    for who in (TOP, IT, IT2, BELOW, MA, ORG, OTHER):
        assert nx.waiting(who)["decide"] == [], who
    for who in (BELOW, MA, ORG, OTHER):
        for what in ("approve", "reject", "confirm", "resume", "revoke"):
            assert nx.act(what, v, who).status_code == 404, (who, what)
        assert nx.api.as_(who).get(ADMIN_BASE).status_code == 403
    now.at = FIRST_DUE
    assert nx.waiting(CHIEF)["decide"] == [] and [x["version"] for x in nx.waiting(TOP)["decide"]] == [1]


def test_the_session_hints_at_the_list_for_those_who_may_find_something_there(nx, now):
    def hint(who: str) -> bool:
        return nx.as_(who).get("/api/v1/auth/session").json()["hints"]["connection_approver"]
    assert [hint(w) for w in (CHIEF, TOP, OTHER, ORG)] == [True, True, False, False]
    nx.deputise("c", OTHER, "2026-03-31")
    assert hint(OTHER) is True


def test_every_new_action_needs_a_fresh_step_up_and_a_person(nx, now):
    v = nx.propose()
    calls = [("get", BASE, None), ("post", f"{ADMIN_BASE}/versions/1/activate", {"digest": v["digest"]})]
    calls += [("post", f"{BASE}/mail/versions/1/{w}", {"digest": v["digest"], **({"reason": "No"} if w == "reject"
                                                                                 else {})})
              for w in ("approve", "reject", "confirm", "resume", "revoke")]
    before = nx.tables()
    for who in (CHIEF, IT):
        for method, url, body in calls:
            for headers, status in (({"X-Test-Step-Up": "stale"}, 401), ({"X-Test-Principal-Kind": "agent"}, 403),
                                    ({"X-Test-Principal-Kind": "telegram"}, 403)):
                p = nx.api.as_(who)
                p.h = p.h | headers
                r = p.get(url) if method == "get" else p.post(url, body)
                assert r.status_code == status, (who, url, headers, r.text)
    assert nx.tables() == before


def test_the_service_refuses_an_actor_who_is_not_a_signed_in_person(nx, now):
    v = nx.propose()
    with nx.db() as s:
        chief, it = s.get(User, nx.users[CHIEF]), s.get(User, nx.users[IT])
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

def test_a_waiting_proposal_keeps_its_route(nx, now):
    v = nx.propose()
    nx.change("add_position", title="Position N", department_id=None, above_id=nx.pos("t"), step_limit_days=None)
    nx.hold("n", OTHER)
    nx.change("add_power", position_id=nx.pos("n"), action="approve", subject=TC)
    nx.change("move_position", position_id=nx.pos("i"), above_id=nx.pos("n"))
    assert [st["position_id"] for st in nx.see(v)["steps"]] == [nx.pos("c"), nx.pos("t")]
    assert nx.act("approve", v, OTHER).status_code == 404
    assert nx.done("approve", v, CHIEF)["state"] == "approved"


def test_a_position_that_gets_the_power_later_does_not_join_the_route(make, now):
    nx = make([place("t", None, TOP, APPROVES), place("c", "t", CHIEF), place("i", "c", IT, PROPOSES)])
    v = nx.propose()
    nx.change("add_power", position_id=nx.pos("c"), action="approve", subject=TC)
    assert nx.act("approve", v, CHIEF).status_code == 404 and nx.turn(v) == nx.pos("t")


def test_a_new_holder_decides_for_the_position(nx, now):
    v = nx.propose()
    nx.hold("c", OTHER, replaces=True)
    assert nx.act("approve", v, CHIEF).status_code == 404
    assert nx.done("approve", v, OTHER)["approved_by_id"] == nx.users[OTHER]


def test_a_new_topmost_position_does_not_join_a_running_route(nx, now):
    v = nx.propose()
    nx.operator(lambda s: OP.new_topmost(s, "Position Z", mail(OTHER)))
    now.at = FIRST_DUE
    assert nx.turn(v) == nx.pos("t")
    now.at = SECOND_DUE
    assert nx.state(v) == "lapsed"


# ---------- every change of a right is noticed in its own transaction ----------

def test_a_change_and_what_it_does_to_the_connector_are_one_transaction(nx, now):
    nx.in_use()
    with nx.db() as s:
        s.info["actor_kind"] = "human"
        AS.set_disabled(s, nx.api.as_(IT).c.app.state.auth, s.get(User, nx.users[IT2]), nx.users[CHIEF], True)
        assert s.scalar(select(ConnectorPause.id)) is not None
        s.rollback()
    assert nx.rows(ConnectorPause) == [] and nx.usable() == 1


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


def test_nothing_else_writes_a_persons_role_or_account(nx):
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

def test_the_command_writes_down_what_time_has_decided_and_decides_nothing(nx, now):
    v = nx.propose()
    now.at = FIRST_DUE
    said: list[str] = []
    assert COMMAND.main(["record"], maker=nx.db, write=said.append) == 0
    assert said == ["Open versions of connectors looked at: 1."]
    assert [e.detail["position_id"] for e in nx.events("step_ran_out")] == [nx.pos("c")]
    e = nx.events("step_ran_out")[0]
    assert (e.actor_id, e.actor_kind, e.channel) == (None, "system", "cli")
    assert nx.state(v) == "proposed"
    now.at = SECOND_DUE
    COMMAND.main(["record"], maker=nx.db, write=said.append)
    COMMAND.main(["record"], maker=nx.db, write=said.append)
    assert said[1:] == ["Open versions of connectors looked at: 1.", "Open versions of connectors looked at: 0."]
    assert len(nx.events("lapsed")) == 1


@pytest.mark.parametrize("values", [
    {"status": "approved"}, {"status": "lapsed"}, {"status": "void", "ended_at": START},
    {"status": "rejected", "ended_at": START, "end_reason": "x"},
    {"status": "approved", "approved_at": START}, {"checked_at": None}, {"calendar_json": None},
    {"activated_at": START}, {"use_by": START}, {"status": "asleep"}])
def test_the_database_refuses_a_version_that_does_not_add_up(nx, now, values):
    nx.propose()
    with nx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(**values))


def test_the_database_refuses_an_approval_by_the_proposer_and_a_second_open_pause(nx, now):
    nx.in_use()
    with nx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(approved_by_id=nx.users[IT]))
    with nx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorVersion).values(activated_at=START + timedelta(days=8)))
    with nx.db() as s, pytest.raises(IntegrityError):
        s.add_all([ConnectorPause(version_id=1, reason="x", paused_at=START) for _ in range(2)])
        s.flush()
    with nx.db() as s, pytest.raises(IntegrityError):
        s.execute(update(ConnectorApprovalStep).values(outcome="approved", decided_by_id=None))


def test_a_power_or_a_holding_that_lies_in_the_future_gives_no_turn(nx, now):
    nx.end("holding", "c")
    nx.hold("c", OTHER, start="2026-03-03")
    v = nx.propose()
    assert nx.turn(v) == nx.pos("t")
    with nx.db() as s:
        assert s.scalar(select(OrgPositionPower.id).where(OrgPositionPower.position_id == nx.pos("c"))) is not None
