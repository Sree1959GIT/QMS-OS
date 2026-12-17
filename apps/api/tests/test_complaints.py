"""Complaint and CAPA records and transitions (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146). Mode ``test``; synthetic
people and records only (the fixture organisation, a second fixture MA added where a test needs one).

Exit criterion of the slice (ADR 0011, *Slices*, row 6), test by test:
- "Every transition records actor, authority, time, digest and expected version":
  ``test_every_transition_records_actor_authority_time_digests_and_versions`` (a complaint and its CAPA from
  registration to closure), ``test_the_audit_trail_records_each_transition_without_its_text``.
- "a stale expected version is refused": ``test_a_stale_expected_version_is_refused_and_changes_nothing``,
  ``test_the_database_keeps_one_transition_per_version``.
- "owner, approver and verifier must differ (each refused as `self`)":
  ``test_owner_approver_and_verifier_must_be_three_people_each_refused_as_self``.
- "closure before independent verification is refused":
  ``test_closure_before_independent_verification_is_refused_from_every_other_state``,
  ``test_a_complaint_closes_only_when_every_capa_it_raised_is_closed``.
- "no agent route changes state": ``test_no_agent_or_channel_principal_changes_state_on_any_route``,
  ``test_the_service_refuses_anyone_but_a_signed_in_person``,
  ``test_nothing_but_the_complaint_routes_imports_the_complaint_service``, and the mail and router tripwires
  (``tests/test_mail_proposals.py::_tripwires`` lists this module's writers).
R-146 (choices ADR 0011 leaves open): ``test_the_states_are_section_9s_and_overdue_is_read_not_stored``,
``test_each_action_is_taken_only_by_its_authority``, ``test_rework_after_a_rejection_or_a_failed_verification``,
``test_block_and_unblock_return_to_the_state_before``, ``test_a_digest_that_is_not_the_records_is_refused``,
``test_registration_needs_evidence_the_registrant_can_read``, ``test_only_the_people_on_a_record_ma_and_md_read_it``,
``test_payload_fields_are_checked_per_action``, ``test_the_complaint_modules_import_exactly_what_they_need``,
``test_the_audit_modules_corrective_actions_are_untouched``.
"""
from __future__ import annotations

import ast
import hashlib
import json
from datetime import UTC, date, datetime

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from test_mail_sync import API, _imports

from qms_os.auth.testing import TestIdentityProvider
from qms_os.complaints import service as CS
from qms_os.complaints import states as ST
from qms_os.db import Base, make_sessionmaker
from qms_os.main import create_app
from qms_os.models import (
    AgentChannelEvent,
    AuditEvent,
    Capa,
    Complaint,
    ComplaintEvidence,
    CorrectiveAction,
    Delegation,
    Document,
    DocumentGrant,
    DocumentRevision,
    EvidenceObject,
    MailboxMessage,
    MailboxScope,
    User,
    VoiceChannelEnrolment,
    VoiceEvent,
    WorkItemTransition,
)
from qms_os.services.common import Forbidden, NotFound

TODAY = date(2026, 12, 1)
DUE = "2026-12-20"
REGISTRANT, OWNER, CAPA_OWNER, VERIFIER = "mkt_head", "qa_head", "eng_head", "qa_auditor"
TABLES = ("complaints", "capas", "complaint_evidence", "work_item_transitions")
WRITES = ("triage", "propose", "check_evidence", "submit", "approve", "reject", "rework", "execute", "verify", "close",
          "block", "unblock", "raise_capa")
SECRET_WORDS = ("Fixture parcel", "dented", "Replace the crate", "Checked crates", "Swapped crates")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Cx:
    """The API on the fixture organisation, with the application clock at 2026-12-01."""

    def __init__(self, engine, clock):
        clock.d = TODAY
        self.engine, self.clock = engine, clock
        self.app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider())
        self.client = TestClient(self.app)
        self.maker = make_sessionmaker(engine)
        with self.maker() as s:
            self.ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}

    def add_person(self, local: str, role: str, trained: bool = False) -> int:
        with self.maker() as s:
            u = User(name=f"Fixture {local}", email=f"{local}@fixture-org.example", role=role, trained_auditor=trained)
            s.add(u)
            s.commit()
            self.ids[local] = u.id
            return u.id

    def headers(self, who, **extra) -> dict[str, str]:
        uid = self.ids[who] if isinstance(who, str) else who
        return {TestIdentityProvider.header: str(uid), **extra}

    def get(self, who, url):
        return self.client.get(url, headers=self.headers(who))

    def post(self, who, url, body=None, **extra):
        return self.client.post(url, headers=self.headers(who, **extra), json=body or {})

    # ---------- records ----------

    def channel_event(self, who: str) -> int:
        """A chat simulator event of ``who`` (synthetic; written directly, as the simulator would)."""
        with self.maker() as s:
            n = s.scalar(select(func.count()).select_from(AgentChannelEvent)) + 1
            ev = AgentChannelEvent(channel="simulator", event_id=f"cx-{n}", channel_message_id=f"m-{n}",
                                   session_id="sess-cx", person_id=self.ids[who], request_sha256=_sha(f"cx {n}"),
                                   response_id="r" * 8, trace_id="t" * 8, policy_status="answered",
                                   integration_mode="simulated", response={}, received_at=datetime.now(UTC))
            s.add(ev)
            s.commit()
            return ev.id

    def register(self, who: str = REGISTRANT, evidence=None, summary="Fixture parcel arrived dented",
                 detail="The fixture customer reports a dented crate on delivery FX-0001.") -> dict:
        links = evidence if evidence is not None else [{"kind": "channel_event", "ref_id": self.channel_event(who)}]
        r = self.post(who, "/api/v1/complaints", {"summary": summary, "detail": detail, "evidence": links})
        assert r.status_code == 200, r.text
        return r.json()

    def read(self, kind: str, item_id: int, who="ma") -> dict:
        r = self.get(who, f"/api/v1/{CS_PATH[kind]}/{item_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def act(self, kind: str, item_id: int, action: str, who, fields=None, *, version=None, digest=None, **extra):
        cur = self.read(kind, item_id)
        body = {"expected_version": cur["version"] if version is None else version,
                "digest": cur["digest"] if digest is None else digest, **(fields or {})}
        return self.post(who, f"/api/v1/{CS_PATH[kind]}/{item_id}/{action.replace('_', '-')}", body, **extra)

    def ok(self, kind: str, item_id: int, action: str, who, fields=None) -> dict:
        r = self.act(kind, item_id, action, who, fields)
        assert r.status_code == 200, (action, who, r.text)
        return r.json()

    def advance(self, kind: str, item_id: int, upto: str, owner=OWNER, verifier=VERIFIER) -> dict:
        """The plain path, step by step, until the record is in ``upto``."""
        steps = [("triage", "ma", {"owner_id": self.ids[owner]}),
                 ("propose", owner, {"proposal": "Replace the crate supplier's packing", "due_date": DUE}),
                 ("check_evidence", owner, {}), ("submit", owner, {}), ("approve", "ma", {}),
                 ("execute", owner, {"note": "Swapped crates for the next delivery"}),
                 ("verify", verifier, {"note": "Checked crates of two later deliveries"}), ("close", "ma", {})]
        order = ("detected", "triaged", "proposed", "evidence_checked", "human_review", "approved", "executed",
                 "independently_verified", "closed")
        cur = self.read(kind, item_id)
        start = 1 if cur["status"] == "rework" else order.index(cur["status"])
        for action, who, fields in steps[start:]:
            if cur["status"] == upto:
                break
            cur = self.ok(kind, item_id, action, who, fields)
        assert cur["status"] == upto, cur["status"]
        return cur

    def snapshot(self) -> dict[str, list[str]]:
        with self.maker() as s:
            return {t.name: sorted(repr(tuple(row)) for row in s.execute(select(t)).all())
                    for t in Base.metadata.sorted_tables}

    def events(self, after: int = 0) -> list[AuditEvent]:
        with self.maker() as s:
            return list(s.scalars(select(AuditEvent).where(AuditEvent.id > after).order_by(AuditEvent.id)))

    def last_event_id(self) -> int:
        with self.maker() as s:
            return s.scalar(select(func.max(AuditEvent.id))) or 0

    def transitions(self, kind: str, item_id: int) -> list[WorkItemTransition]:
        with self.maker() as s:
            return list(s.scalars(select(WorkItemTransition).where(WorkItemTransition.item_kind == kind,
                                                                   WorkItemTransition.item_id == item_id)
                                  .order_by(WorkItemTransition.version)))


CS_PATH = {"complaint": "complaints", "capa": "capas"}


@pytest.fixture
def cx(engine, clock):
    return Cx(engine, clock)


def _refused(r, status: int, reason: str):
    assert r.status_code == status, r.text
    assert r.json()["reason"] == reason, r.text


def _capa(cx: Cx, complaint_id: int) -> int:
    c = cx.advance("complaint", complaint_id, "triaged")
    after = cx.ok("complaint", c["id"], "raise_capa", "ma",
                  {"summary": "Fixture crate packing", "detail": "Find why crates dent in transit."})
    return after["capa_ids"][-1]


# ---------- the exit: every transition records actor, authority, time, digest and expected version ----------

def test_every_transition_records_actor_authority_time_digests_and_versions(cx):
    started = datetime.now(UTC)
    c = cx.register()
    capa_id = _capa(cx, c["id"])
    cx.advance("capa", capa_id, "closed", owner=CAPA_OWNER)
    cx.advance("complaint", c["id"], "closed")
    ended = datetime.now(UTC)
    expected = {
        "complaint": [("register", None, "detected", REGISTRANT, "registrant"),
                      ("triage", "detected", "triaged", "ma", "MA"),
                      ("raise_capa", "triaged", "triaged", "ma", "MA"),
                      ("propose", "triaged", "proposed", OWNER, "owner"),
                      ("check_evidence", "proposed", "evidence_checked", OWNER, "owner"),
                      ("submit", "evidence_checked", "human_review", OWNER, "owner"),
                      ("approve", "human_review", "approved", "ma", "MA"),
                      ("execute", "approved", "executed", OWNER, "owner"),
                      ("verify", "executed", "independently_verified", VERIFIER, "verifier"),
                      ("close", "independently_verified", "closed", "ma", "MA")],
        "capa": [("raise", None, "detected", "ma", "MA"), ("triage", "detected", "triaged", "ma", "MA"),
                 ("propose", "triaged", "proposed", CAPA_OWNER, "owner"),
                 ("check_evidence", "proposed", "evidence_checked", CAPA_OWNER, "owner"),
                 ("submit", "evidence_checked", "human_review", CAPA_OWNER, "owner"),
                 ("approve", "human_review", "approved", "ma", "MA"),
                 ("execute", "approved", "executed", CAPA_OWNER, "owner"),
                 ("verify", "executed", "independently_verified", VERIFIER, "verifier"),
                 ("close", "independently_verified", "closed", "ma", "MA")],
    }
    for kind, item_id in (("complaint", c["id"]), ("capa", capa_id)):
        rows = cx.transitions(kind, item_id)
        got = [(t.action, t.from_status, t.to_status, t.actor_id, t.authority) for t in rows]
        assert got == [(a, f, to, cx.ids[w], au) for a, f, to, w, au in expected[kind]]
        previous = None
        for n, t in enumerate(rows, start=1):
            assert (t.expected_version, t.version) == (n - 1, n)
            assert started <= t.at <= ended
            assert t.machine == ST.MACHINE
            assert t.payload_digest == _sha(t.payload_json)
            payload = json.loads(t.payload_json)
            assert (payload["kind"], payload["id"], payload["action"], payload["expected_version"]) == \
                (kind, item_id, t.action, n - 1)
            # the digest confirmed is the digest the record had at the expected version: the one the previous
            # transition left
            assert t.confirmed_digest == (previous.result_digest if previous else None)
            previous = t
        final = cx.read(kind, item_id)
        assert final["status"] == "closed" and final["version"] == len(rows)
        assert final["digest"] == rows[-1].result_digest
        listed = cx.get("ma", f"/api/v1/{CS_PATH[kind]}/{item_id}/transitions").json()
        assert [t["version"] for t in listed] == list(range(1, len(rows) + 1))
        assert listed[-1]["payload"] == json.loads(rows[-1].payload_json)
    # the fields the human sent are in the exact payload
    proposal = next(t for t in cx.transitions("complaint", c["id"]) if t.action == "propose")
    assert json.loads(proposal.payload_json)["fields"] == {"proposal": "Replace the crate supplier's packing",
                                                          "due_date": DUE}
    closed = cx.read("complaint", c["id"])
    assert (closed["owner_id"], closed["approved_by_id"], closed["verified_by_id"], closed["closed_by_id"]) == \
        (cx.ids[OWNER], cx.ids["ma"], cx.ids[VERIFIER], cx.ids["ma"])


def test_the_audit_trail_records_each_transition_without_its_text(cx):
    mark = cx.last_event_id()
    c = cx.register()
    capa_id = _capa(cx, c["id"])
    cx.advance("capa", capa_id, "executed", owner=CAPA_OWNER)
    _refused(cx.act("capa", capa_id, "close", "ma"), 409, "not_verified")
    events = [e for e in cx.events(mark) if e.entity in ("complaint", "capa")]
    actions = [(e.entity, e.action) for e in events]
    assert ("complaint", "complaint.register") in actions and ("capa", "capa.raise") in actions
    assert ("capa", "capa.transition_refused") in actions
    keys = {"from_status", "to_status", "expected_version", "version", "authority", "confirmed_digest",
            "payload_digest", "result_digest"}
    for e in events:
        if e.action.endswith("transition_refused"):
            assert e.detail == {"reason": "not_verified", "attempted": "close"}
        else:
            assert set(e.detail) == keys, e.detail
            assert e.actor_kind == "human" and e.actor_id is not None
        flat = json.dumps(e.detail)
        assert not [w for w in SECRET_WORDS if w in flat], e.detail
    by_version = {(e.entity, e.entity_id, e.detail["version"]): e for e in events if "version" in e.detail}
    for kind, item_id in (("complaint", c["id"]), ("capa", capa_id)):
        for t in cx.transitions(kind, item_id):
            e = by_version[(kind, item_id, t.version)]
            assert e.action == f"{kind}.{t.action}" and e.actor_id == t.actor_id
            assert (e.detail["payload_digest"], e.detail["result_digest"]) == (t.payload_digest, t.result_digest)


# ---------- the exit: a stale expected version is refused ----------

def test_a_stale_expected_version_is_refused_and_changes_nothing(cx):
    c = cx.register()
    seen = cx.read("complaint", c["id"])                       # two people read version 1
    cx.ok("complaint", c["id"], "triage", "ma", {"owner_id": cx.ids[OWNER]})
    before, mark = cx.snapshot(), cx.last_event_id()
    for version in (seen["version"], seen["version"] + 5, 0):
        r = cx.act("complaint", c["id"], "block", "ma", {"note": "Waiting for the fixture customer"},
                   version=version, digest=seen["digest"] if version == seen["version"] else None)
        _refused(r, 409, "stale_version")
    after = cx.snapshot()
    assert {k: v for k, v in after.items() if k != "audit_events"} == \
        {k: v for k, v in before.items() if k != "audit_events"}
    assert [(e.action, e.detail) for e in cx.events(mark)] == \
        [("complaint.transition_refused", {"reason": "stale_version", "attempted": "block"})] * 3
    assert cx.read("complaint", c["id"])["version"] == 2
    # the version comes before everything else: a stale request of someone not qualified is still stale
    _refused(cx.act("complaint", c["id"], "close", REGISTRANT, version=1), 409, "stale_version")
    with cx.maker() as s:
        s.info["actor_kind"] = "human"
        ma = s.get(User, cx.ids["ma"])
        current = CS.record_digest(s, "complaint", s.get(Complaint, c["id"]))
        for bad in (True, "2", 2.0, None):
            with pytest.raises(CS.AuditedRefusal) as e:
                CS.transition(s, ma, "complaint", c["id"], "block", expected_version=bad, digest=current,
                              today=TODAY, fields={"note": "x"})
            assert e.value.reason == "stale_version"
            s.rollback()
    # a boolean is not a version, even where it would compare equal (True == 1 on a record at version 1)
    fresh = cx.register()
    assert fresh["version"] == 1
    with cx.maker() as s:
        s.info["actor_kind"] = "human"
        ma = s.get(User, cx.ids["ma"])
        current = CS.record_digest(s, "complaint", s.get(Complaint, fresh["id"]))
        with pytest.raises(CS.AuditedRefusal) as e:
            CS.transition(s, ma, "complaint", fresh["id"], "triage", expected_version=True, digest=current,
                          today=TODAY, fields={"owner_id": cx.ids[OWNER]})
        assert e.value.reason == "stale_version"
        s.rollback()
    assert cx.read("complaint", fresh["id"])["status"] == "detected"


def test_the_database_keeps_one_transition_per_version(cx):
    c = cx.register()
    t = cx.transitions("complaint", c["id"])[0]
    good = {"item_kind": "complaint", "item_id": c["id"], "action": "triage", "from_status": "detected",
            "to_status": "triaged", "expected_version": 1, "version": 2, "actor_id": cx.ids["ma"], "authority": "MA",
            "machine": ST.MACHINE, "confirmed_digest": t.result_digest, "payload_json": "{}",
            "payload_digest": "a" * 64, "result_digest": "b" * 64, "at": datetime.now(UTC)}
    with cx.maker() as s:
        s.execute(insert(WorkItemTransition), good)
        s.commit()
    for bad in ({**good},                                                        # version 2 again
                {**good, "version": 4, "expected_version": 2},                  # skips a version
                {**good, "version": 3, "expected_version": 3},                  # version not expected + 1
                {**good, "version": 3, "expected_version": 2, "confirmed_digest": None},   # confirmed nothing
                {**good, "version": 3, "expected_version": 2, "from_status": None},
                {**good, "item_id": 999, "version": 1, "expected_version": 0},  # starts without register/raise
                {**good, "version": 3, "expected_version": 2, "action": "register"},
                {**good, "version": 3, "expected_version": 2, "authority": "agent"},
                {**good, "version": 3, "expected_version": 2, "item_kind": "finding"},
                {**good, "version": 3, "expected_version": 2, "payload_digest": "short"}):
        with pytest.raises(IntegrityError), cx.maker() as s:
            s.execute(insert(WorkItemTransition), bad)
            s.commit()
    with cx.maker() as s:
        for bad_record in ({"status": "blocked", "blocked_from": None},
                           {"status": "triaged", "blocked_from": "triaged"},
                           {"status": "blocked", "blocked_from": "closed"}, {"status": "overdue"}, {"version": 0}):
            row = {"version": 1, "status": "detected", "summary": "s", "detail": "d",
                   "created_by_id": cx.ids["ma"], "created_at": datetime.now(UTC), "updated_at": datetime.now(UTC),
                   "blocked_from": None,
                   **bad_record}
            with pytest.raises(IntegrityError):
                s.execute(insert(Complaint), row)
                s.flush()
            s.rollback()


# ---------- the exit: owner, approver and verifier must differ ----------

def test_owner_approver_and_verifier_must_be_three_people_each_refused_as_self(cx):
    cx.add_person("ma_two", "MA")                     # a second fixture MA, so the owner may hold MA's role too
    c = cx.register()
    cx.advance("complaint", c["id"], "human_review", owner="ma_two")
    mark = cx.last_event_id()
    _refused(cx.act("complaint", c["id"], "approve", "ma_two"), 403, "self")          # the owner approves
    _refused(cx.act("complaint", c["id"], "reject", "ma_two", {"note": "No"}), 403, "self")
    cx.ok("complaint", c["id"], "approve", "ma")
    cx.ok("complaint", c["id"], "execute", "ma_two", {"note": "Swapped crates for the next delivery"})
    _refused(cx.act("complaint", c["id"], "verify", "ma_two", {"note": "Fine"}), 403, "self")   # the owner
    _refused(cx.act("complaint", c["id"], "verify", "ma", {"note": "Fine"}), 403, "self")       # the approver
    _refused(cx.act("complaint", c["id"], "rework", "ma", {"note": "Not effective"}), 403, "self")
    _refused(cx.act("complaint", c["id"], "rework", "ma_two", {"note": "Not effective"}), 403, "self")
    cx.ok("complaint", c["id"], "verify", VERIFIER, {"note": "Checked crates of two later deliveries"})
    _refused(cx.act("complaint", c["id"], "close", "ma_two"), 403, "self")            # the owner closes
    assert [e.detail for e in cx.events(mark) if e.action == "complaint.transition_refused"] == [
        {"reason": "self", "attempted": a} for a in ("approve", "reject", "verify", "verify", "rework", "rework",
                                                       "close")]
    closed = cx.ok("complaint", c["id"], "close", "ma")
    assert len({closed["owner_id"], closed["approved_by_id"], closed["verified_by_id"]}) == 3
    # a trained auditor who owns the record cannot verify it either
    d = cx.register()
    cx.advance("complaint", d["id"], "executed", owner="eng_head")
    _refused(cx.act("complaint", d["id"], "verify", "eng_head", {"note": "Fine"}), 403, "self")


# ---------- the exit: closure before independent verification is refused ----------

def test_closure_before_independent_verification_is_refused_from_every_other_state(cx):
    c = cx.register()
    seen = []
    for upto in ("detected", "triaged", "proposed", "evidence_checked", "human_review", "approved", "executed"):
        cx.advance("complaint", c["id"], upto)
        before = cx.snapshot()
        _refused(cx.act("complaint", c["id"], "close", "ma"), 409, "not_verified")
        after = cx.snapshot()
        assert {k: v for k, v in after.items() if k != "audit_events"} == \
            {k: v for k, v in before.items() if k != "audit_events"}
        seen.append(upto)
    cx.ok("complaint", c["id"], "block", "ma", {"note": "Waiting for the fixture customer"})
    _refused(cx.act("complaint", c["id"], "close", "ma"), 409, "not_verified")
    cx.ok("complaint", c["id"], "unblock", "ma")
    r = cx.register()
    cx.advance("complaint", r["id"], "human_review")
    cx.ok("complaint", r["id"], "reject", "ma", {"note": "Proposal too vague"})
    _refused(cx.act("complaint", r["id"], "close", "ma"), 409, "not_verified")
    cx.ok("complaint", r["id"], "rework", OWNER, {"note": "Rewrite the proposal"})
    _refused(cx.act("complaint", r["id"], "close", "ma"), 409, "not_verified")
    cx.advance("complaint", c["id"], "independently_verified")
    assert cx.ok("complaint", c["id"], "close", "ma")["status"] == "closed"
    # closed is final: nothing more, closing again included (wrong_state is never a second closure)
    for action in WRITES:
        if action == "close":
            _refused(cx.act("complaint", c["id"], action, "ma"), 409, "not_verified")
        else:
            assert cx.act("complaint", c["id"], action, "ma", {"note": "x"}).status_code in (409, 422)
    assert cx.read("complaint", c["id"])["status"] == "closed"


def test_a_complaint_closes_only_when_every_capa_it_raised_is_closed(cx):
    c = cx.register()
    first = _capa(cx, c["id"])
    second = cx.ok("complaint", c["id"], "raise_capa", "ma", {"summary": "Second fixture CAPA",
                                                               "detail": "Check the pallets too."})["capa_ids"][-1]
    cx.advance("complaint", c["id"], "independently_verified")
    _refused(cx.act("complaint", c["id"], "close", "ma"), 409, "capa_open")
    cx.advance("capa", first, "closed", owner=CAPA_OWNER)
    _refused(cx.act("complaint", c["id"], "close", "ma"), 409, "capa_open")
    cx.advance("capa", second, "closed", owner=CAPA_OWNER)
    assert cx.ok("complaint", c["id"], "close", "ma")["status"] == "closed"
    capa = cx.read("capa", first)
    assert capa["complaint_id"] == c["id"] and capa["created_by_id"] == cx.ids["ma"]


# ---------- the exit: no agent route changes state ----------

def _write_routes(cx: Cx) -> list[APIRoute]:
    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)
    return [r for r in walk(cx.app.routes) if "POST" in r.methods
            and (r.path.startswith("/api/v1/complaints") or r.path.startswith("/api/v1/capas"))]


def test_no_agent_or_channel_principal_changes_state_on_any_route(cx):
    c = cx.register()
    capa_id = _capa(cx, c["id"])
    routes = _write_routes(cx)
    # 26 of slice 6, and slice 11's two (from a mail proposal; a reply draft), refused the same way
    assert len(routes) == 1 + len(ST.COMPLAINT_ACTIONS) + len(ST.CAPA_ACTIONS) + 2 == 28
    before, mark = cx.snapshot(), cx.last_event_id()
    for route in routes:
        url = route.path.replace("{item_id}", str(capa_id if route.path.startswith("/api/v1/capas") else c["id"]))
        kind = "capa" if "/capas" in url else "complaint"
        cur = cx.read(kind, capa_id if kind == "capa" else c["id"])
        body = {"expected_version": cur["version"], "digest": cur["digest"], "note": "x"} if url.count("/") > 3 \
            else {"summary": "s", "detail": "d", "evidence": [{"kind": "channel_event", "ref_id": 1}]}
        for principal in ("agent", "telegram"):
            for who in ("ma", OWNER, REGISTRANT):
                r = cx.post(who, url, body, **{"X-Test-Principal-Kind": principal})
                assert r.status_code == 403, (url, principal, r.text)
        assert cx.post("ma", url, body, **{"X-Test-Step-Up": "stale"}).status_code == 401, url
    assert cx.snapshot() == before
    assert cx.events(mark) == []


def test_the_service_refuses_anyone_but_a_signed_in_person(cx):
    c = cx.register()
    with cx.maker() as s:
        item = s.get(Complaint, c["id"])
        ma = s.get(User, cx.ids["ma"])
        digest = CS.record_digest(s, "complaint", item)
        for kind in (None, "agent", "telegram", "system"):
            s.info.pop("actor_kind", None)
            if kind is not None:
                s.info["actor_kind"] = kind
            with pytest.raises(Forbidden):
                CS.transition(s, ma, "complaint", item.id, "triage", expected_version=1, digest=digest, today=TODAY,
                              fields={"owner_id": cx.ids[OWNER]})
            with pytest.raises(Forbidden):
                CS.register(s, ma, summary="s", detail="d", evidence=[])
        s.info["actor_kind"] = "human"
        ma.active = False
        with pytest.raises(Forbidden):
            CS.transition(s, ma, "complaint", item.id, "triage", expected_version=1, digest=digest, today=TODAY,
                          fields={"owner_id": cx.ids[OWNER]})
        s.rollback()
    assert cx.read("complaint", c["id"])["status"] == "detected"


def test_nothing_but_the_complaint_routes_imports_the_complaint_service():
    """No agent, channel, mail, router, voice or other module reaches the writers; the routes are the one door
    (slice 6's, and slice 11's for the journey)."""
    users = []
    for path in (API / "qms_os").rglob("*.py"):
        rel = path.relative_to(API / "qms_os")
        if rel.parts[0] == "complaints":
            continue
        package = ".".join(path.relative_to(API).with_suffix("").parts)
        if any(n == "qms_os.complaints" or n.startswith("qms_os.complaints.") for n in _imports(path, package)):
            users.append(rel.as_posix())
    assert sorted(users) == ["api/complaint_routes.py", "api/journey_routes.py"]   # rglob has no fixed order


# ---------- R-146: states, authority, rework, block ----------

def test_the_states_are_section_9s_and_overdue_is_read_not_stored(cx):
    assert ST.STATES == ("detected", "triaged", "proposed", "evidence_checked", "human_review", "approved",
                         "rejected", "executed", "independently_verified", "closed", "rework", "blocked")
    assert "overdue" not in ST.STATES
    from qms_os.models import WORK_ITEM_BLOCKABLE, WORK_ITEM_STATES
    assert WORK_ITEM_STATES == ", ".join(f"'{st}'" for st in ST.STATES)
    assert WORK_ITEM_BLOCKABLE == ", ".join(f"'{st}'" for st in ST.BLOCKABLE)
    # the table itself, written out: section 9's starting states for each action
    blockable = {st for st in ST.STATES if st not in ("closed", "blocked")}
    assert {a: set(froms) for a, (froms, _) in ST.ACTIONS.items()} == {
        "triage": {"detected"}, "propose": {"triaged", "rework"}, "check_evidence": {"proposed"},
        "submit": {"evidence_checked"}, "approve": {"human_review"}, "reject": {"human_review"},
        "rework": {"rejected", "executed"}, "execute": {"approved"}, "verify": {"executed"},
        "close": {"independently_verified"}, "block": blockable, "unblock": {"blocked"},
        "raise_capa": {"triaged", "proposed", "evidence_checked", "human_review", "approved", "executed", "rework"}}
    # every action from every state: allowed exactly where the table says
    for action, (froms, _) in ST.ACTIONS.items():
        for st in ST.STATES:
            assert ST.may_start(action, st) == (st in froms)
    assert ST.target("unblock", "blocked", "approved") == "approved"
    assert ST.target("raise_capa", "executed", None) == "executed"
    assert ST.CAPA_ACTIONS == tuple(a for a in ST.COMPLAINT_ACTIONS if a != "raise_capa")
    c = cx.register()
    cx.advance("complaint", c["id"], "proposed")
    assert cx.read("complaint", c["id"])["overdue"] is False
    cx.clock.d = date(2026, 12, 20)
    assert cx.read("complaint", c["id"])["overdue"] is False            # due today is not overdue
    cx.clock.d = date(2026, 12, 21)
    before = cx.snapshot()
    listed = cx.get("ma", "/api/v1/complaints").json()
    assert [(i["id"], i["overdue"], i["status"]) for i in listed] == [(c["id"], True, "proposed")]
    assert cx.snapshot() == before                                       # reading wrote nothing
    cx.advance("complaint", c["id"], "closed")
    assert cx.read("complaint", c["id"])["overdue"] is False
    # a CAPA is raised from a triaged complaint at the earliest, never from detected
    d = cx.register()
    _refused(cx.act("complaint", d["id"], "raise_capa", "ma", {"summary": "s", "detail": "d"}), 409, "wrong_state")


def test_each_action_is_taken_only_by_its_authority(cx):
    c = cx.register()
    mark = cx.last_event_id()
    _refused(cx.act("complaint", c["id"], "triage", REGISTRANT, {"owner_id": cx.ids[OWNER]}), 403,
             "not_qualified")
    _refused(cx.act("complaint", c["id"], "block", REGISTRANT, {"note": "x"}), 403, "not_qualified")
    cx.ok("complaint", c["id"], "triage", "ma", {"owner_id": cx.ids[OWNER]})
    _refused(cx.act("complaint", c["id"], "raise_capa", OWNER, {"summary": "s", "detail": "d"}), 403, "not_qualified")
    _refused(cx.act("complaint", c["id"], "propose", "ma", {"proposal": "p", "due_date": DUE}), 403, "not_qualified")
    _refused(cx.act("complaint", c["id"], "propose", REGISTRANT, {"proposal": "p", "due_date": DUE}), 403,
             "not_qualified")
    cx.advance("complaint", c["id"], "human_review")
    _refused(cx.act("complaint", c["id"], "approve", "md"), 403, "not_qualified")
    _refused(cx.act("complaint", c["id"], "reject", REGISTRANT, {"note": "x"}), 403, "not_qualified")
    with cx.maker() as s:                                               # a delegation stops an approval (as MVP-2)
        s.add(Delegation(from_user_id=cx.ids["ma"], to_user_id=cx.ids["md"], starts_at=datetime.now(UTC),
                         ends_at=datetime(2027, 1, 1, tzinfo=UTC)))
        s.commit()
    _refused(cx.act("complaint", c["id"], "approve", "ma"), 403, "delegation")
    with cx.maker() as s:
        for d in s.scalars(select(Delegation)):
            s.delete(d)
        s.commit()
    cx.ok("complaint", c["id"], "approve", "ma")
    _refused(cx.act("complaint", c["id"], "execute", "ma", {"note": "x"}), 403, "not_qualified")
    cx.ok("complaint", c["id"], "execute", OWNER, {"note": "Swapped crates for the next delivery"})
    # an untrained auditor is no verifier, so cannot even read the record (the 404 of a missing one)
    assert cx.act("complaint", c["id"], "verify", "untrained_auditor", {"note": "x"}).status_code == 404
    _refused(cx.act("complaint", c["id"], "verify", "md", {"note": "x"}), 403, "not_qualified")
    _refused(cx.act("complaint", c["id"], "rework", "md", {"note": "x"}), 403, "not_qualified")
    cx.ok("complaint", c["id"], "verify", "eng_auditor", {"note": "Checked"})
    _refused(cx.act("complaint", c["id"], "close", REGISTRANT), 403, "not_qualified")
    _refused(cx.act("complaint", c["id"], "close", "md"), 403, "not_qualified")
    assert cx.ok("complaint", c["id"], "close", "ma")["status"] == "closed"
    refusals = [e.detail["reason"] for e in cx.events(mark) if e.action == "complaint.transition_refused"]
    assert refusals.count("not_qualified") == 12 and refusals.count("delegation") == 1
    # owner or MA blocks and unblocks; the authority recorded is the one taken
    d = cx.register()
    cx.advance("complaint", d["id"], "triaged")
    cx.ok("complaint", d["id"], "block", OWNER, {"note": "x"})
    cx.ok("complaint", d["id"], "unblock", "ma")
    assert [t.authority for t in cx.transitions("complaint", d["id"])][-2:] == ["owner", "MA"]


def test_rework_after_a_rejection_or_a_failed_verification(cx):
    c = cx.register()
    cx.advance("complaint", c["id"], "human_review")
    assert cx.act("complaint", c["id"], "reject", "ma").status_code == 422           # a rejection needs a note
    cx.ok("complaint", c["id"], "reject", "ma", {"note": "Proposal too vague"})
    _refused(cx.act("complaint", c["id"], "rework", "ma", {"note": "x"}), 403, "not_qualified")
    cx.ok("complaint", c["id"], "rework", OWNER, {"note": "Rewrite the proposal"})
    _refused(cx.act("complaint", c["id"], "submit", OWNER), 409, "wrong_state")
    cx.ok("complaint", c["id"], "propose", OWNER, {"proposal": "Replace the crate supplier", "due_date": DUE})
    cx.advance("complaint", c["id"], "executed")
    first = cx.read("complaint", c["id"])
    assert first["approved_by_id"] == cx.ids["ma"]
    cx.ok("complaint", c["id"], "rework", VERIFIER, {"note": "Crates still dented"})       # verification failed
    assert cx.transitions("complaint", c["id"])[-1].authority == "verifier"
    again = cx.ok("complaint", c["id"], "propose", OWNER, {"proposal": "Change the carrier", "due_date": DUE})
    assert (again["approved_by_id"], again["verified_by_id"]) == (None, None)   # a new proposal needs a new approval
    cx.advance("complaint", c["id"], "closed")
    assert [t.action for t in cx.transitions("complaint", c["id"])].count("approve") == 2


def test_block_and_unblock_return_to_the_state_before(cx):
    c = cx.register()
    for upto in ("detected", "triaged", "proposed", "evidence_checked", "human_review", "approved", "executed",
                 "independently_verified"):
        cx.advance("complaint", c["id"], upto)
        blocked = cx.ok("complaint", c["id"], "block", "ma", {"note": "Waiting for the fixture customer"})
        assert (blocked["status"], blocked["blocked_from"]) == ("blocked", upto)
        _refused(cx.act("complaint", c["id"], "block", "ma", {"note": "again"}), 409, "wrong_state")
        for action in ("triage", "propose", "submit", "approve", "execute", "verify"):
            assert cx.act("complaint", c["id"], action, "ma", {}).status_code in (409, 422)
        back = cx.ok("complaint", c["id"], "unblock", "ma")
        assert (back["status"], back["blocked_from"]) == (upto, None)
    assert cx.act("complaint", c["id"], "unblock", "ma").json()["reason"] == "wrong_state"


def test_a_digest_that_is_not_the_records_is_refused(cx):
    c = cx.register()
    before, mark = cx.snapshot(), cx.last_event_id()
    for digest in ("0" * 64, c["digest"][::-1]):
        _refused(cx.act("complaint", c["id"], "triage", "ma", {"owner_id": cx.ids[OWNER]}, digest=digest), 409,
                 "digest_mismatch")
    assert {k: v for k, v in cx.snapshot().items() if k != "audit_events"} == \
        {k: v for k, v in before.items() if k != "audit_events"}
    assert [e.detail for e in cx.events(mark)] == [{"reason": "digest_mismatch", "attempted": "triage"}] * 2
    # the digest pins the content: the same record with another summary has another digest
    with cx.maker() as s:
        item = s.get(Complaint, c["id"])
        d1 = CS.record_digest(s, "complaint", item)
        item.summary = "Another summary"
        assert CS.record_digest(s, "complaint", item) != d1
        s.rollback()


# ---------- R-146: registration and evidence ----------

def _evidence_of_each_kind(cx: Cx, who: str) -> list[dict]:
    with cx.maker() as s:
        uid = cx.ids[who]
        mail_sha, audio_sha, doc_sha = _sha("mail"), _sha("audio"), _sha("document")
        for sha, mime in ((mail_sha, "message/rfc822"), (audio_sha, "audio/ogg"), (doc_sha, "text/plain")):
            s.add(EvidenceObject(sha256=sha, size=10, mime=mime, owner_id=uid, classification="internal",
                                 synthetic=True))
        mailbox = f"{who}@fixture-org.example"
        s.add(MailboxScope(user_id=uid, mailbox_ref=mailbox, granted_by_id=cx.ids["ma"],
                           opted_in_at=datetime.now(UTC)))
        s.flush()
        m = MailboxMessage(mailbox_ref=mailbox, folder="Inbox", sha256=mail_sha)
        enrol = VoiceChannelEnrolment(channel="simulator-voice", channel_user_id="4242", person_id=uid)
        s.add_all([m, enrol])
        s.flush()
        v = VoiceEvent(channel="simulator-voice", event_id="cx-voice-1", channel_message_id="u-1", session_id="s",
                       enrolment_id=enrol.id, person_id=uid, audio_sha256=audio_sha, audio_mime="audio/ogg",
                       duration_ms=1000, request_sha256=_sha("voice"), integration_mode="simulated", receipt={},
                       received_at=datetime.now(UTC))
        dept = s.get(User, uid).department_id
        s.add(DocumentGrant(role="AUDITEE", max_classification="internal"))
        doc = Document(doc_ref="SYN-CX-01", title="Fixture packing instruction", owning_department_id=dept,
                       classification="internal", created_by_id=uid)
        s.add_all([v, doc])
        s.flush()
        r = DocumentRevision(document_id=doc.id, revision_label="A", status="approved", effective_date=TODAY,
                             classification="internal", evidence_sha256=doc_sha, mime_type="text/plain",
                             submitted_digest=_sha("submitted"), created_by_id=uid)
        s.add(r)
        s.commit()
        return [{"kind": "mail_message", "ref_id": m.id}, {"kind": "voice_event", "ref_id": v.id},
                {"kind": "document_revision", "ref_id": r.id},
                {"kind": "channel_event", "ref_id": cx.channel_event(who)}]


def test_registration_needs_evidence_the_registrant_can_read(cx):
    links = _evidence_of_each_kind(cx, REGISTRANT)
    c = cx.register(evidence=links)
    assert c["status"] == "detected" and c["version"] == 1 and c["created_by_id"] == cx.ids[REGISTRANT]
    assert {(e["kind"], e["ref_id"]) for e in c["evidence"]} == {(e["kind"], e["ref_id"]) for e in links}
    shas = {e["kind"]: e["sha256"] for e in c["evidence"]}
    assert shas["mail_message"] == _sha("mail") and shas["voice_event"] == _sha("audio")
    assert shas["document_revision"] == _sha("document")
    before = cx.snapshot()
    refusals = set()
    # another person cannot cite the registrant's mail, voice or chat; a missing id is the same refusal
    for link in [*links[:2], links[3], {"kind": "channel_event", "ref_id": 9999},
                 {"kind": "mail_message", "ref_id": 9999}, {"kind": "document_revision", "ref_id": 9999}]:
        r = cx.post("pur_head", "/api/v1/complaints", {"summary": "s", "detail": "d", "evidence": [link]})
        assert r.status_code == 422, (link, r.text)
        refusals.add(r.text)
    assert refusals == {json.dumps({"detail": CS.EVIDENCE_REFUSED}, separators=(",", ":"))}
    for bad in ([], [links[3], links[3]], [{"kind": "audit_finding", "ref_id": 1}],
                [{"kind": "channel_event", "ref_id": links[3]["ref_id"]}] * 11):
        assert cx.post(REGISTRANT, "/api/v1/complaints", {"summary": "s", "detail": "d",
                                                          "evidence": bad}).status_code == 422, bad
    for summary, detail in (("", "d"), ("s", ""), ("   ", "d")):
        assert cx.post(REGISTRANT, "/api/v1/complaints", {"summary": summary, "detail": detail,
                                                          "evidence": [links[3]]}).status_code == 422
    assert cx.snapshot() == before
    with cx.maker() as s:
        assert s.scalar(select(func.count()).select_from(ComplaintEvidence)) == 4


def test_only_the_people_on_a_record_ma_and_md_read_it(cx):
    c = cx.register()
    capa_id = _capa(cx, c["id"])
    missing = cx.get("pur_head", "/api/v1/complaints/9999")
    assert missing.status_code == 404
    readers = {"ma", "md", REGISTRANT, OWNER}
    for who in cx.ids:
        r = cx.get(who, f"/api/v1/complaints/{c['id']}")
        t = cx.get(who, f"/api/v1/complaints/{c['id']}/transitions")
        listed = [i["id"] for i in cx.get(who, "/api/v1/complaints").json()]
        if who in readers:
            assert r.status_code == t.status_code == 200 and listed == [c["id"]], who
        else:
            assert (r.status_code, r.json()) == (404, missing.json()), who
            assert (t.status_code, t.json()) == (404, missing.json()) and listed == [], who
    # the CAPA: MA (who raised it), MD; its owner once triaged; a qualified verifier only while it is executed
    assert cx.get(CAPA_OWNER, f"/api/v1/capas/{capa_id}").status_code == 404
    cx.advance("capa", capa_id, "approved", owner=CAPA_OWNER)
    assert cx.get(CAPA_OWNER, f"/api/v1/capas/{capa_id}").status_code == 200
    assert cx.get(VERIFIER, f"/api/v1/capas/{capa_id}").status_code == 404
    assert cx.get(REGISTRANT, f"/api/v1/capas/{capa_id}").status_code == 404
    cx.ok("capa", capa_id, "execute", CAPA_OWNER, {"note": "Done"})
    for who in ("qa_auditor", "eng_auditor", "qa_head"):                        # trained auditors
        assert cx.get(who, f"/api/v1/capas/{capa_id}").status_code == 200, who
    assert cx.get("untrained_auditor", f"/api/v1/capas/{capa_id}").status_code == 404
    cx.ok("capa", capa_id, "verify", VERIFIER, {"note": "Checked"})
    assert cx.get(VERIFIER, f"/api/v1/capas/{capa_id}").status_code == 200       # a past actor still reads it
    assert cx.get("eng_auditor", f"/api/v1/capas/{capa_id}").status_code == 404
    # someone who cannot read a record cannot act on it either: the same 404
    r = cx.act("capa", capa_id, "block", "eng_auditor", {"note": "x"})
    assert (r.status_code, r.json()) == (404, {"detail": "CAPA not found"})
    with cx.maker() as s:
        s.get(User, cx.ids["md"]).active = False
        s.commit()
    assert cx.get("md", f"/api/v1/complaints/{c['id']}").status_code == 404


def test_payload_fields_are_checked_per_action(cx):
    c = cx.register()
    before = cx.snapshot()
    for fields in ({}, {"owner_id": 9999}, {"owner_id": cx.ids[OWNER], "proposal": "p"},
                   {"owner_id": cx.ids[OWNER], "note": " "}):
        assert cx.act("complaint", c["id"], "triage", "ma", fields).status_code == 422, fields
    with cx.maker() as s:
        s.get(User, cx.ids["pur_head"]).active = False
        s.commit()
    assert cx.act("complaint", c["id"], "triage", "ma", {"owner_id": cx.ids["pur_head"]}).status_code == 422
    assert {k: v for k, v in cx.snapshot().items() if k not in ("audit_events", "users")} == \
        {k: v for k, v in before.items() if k not in ("audit_events", "users")}
    cx.ok("complaint", c["id"], "triage", "ma", {"owner_id": cx.ids[OWNER]})
    for fields in ({"proposal": "p"}, {"due_date": DUE}, {"proposal": "p", "due_date": "2026-12-01"},
                   {"proposal": "p", "due_date": "2026-11-30"}, {"proposal": " ", "due_date": DUE},
                   {"proposal": "p", "due_date": DUE, "note": "n"}):
        assert cx.act("complaint", c["id"], "propose", OWNER, fields).status_code == 422, fields
    assert cx.act("complaint", c["id"], "propose", OWNER, {"proposal": "p", "due_date": DUE,
                                                           "unknown": 1}).status_code == 422
    assert cx.read("complaint", c["id"])["status"] == "triaged"
    with cx.maker() as s:
        s.info["actor_kind"] = "human"
        ma = s.get(User, cx.ids["ma"])
        item = s.get(Complaint, c["id"])
        with pytest.raises(CS.RuleViolation):
            CS.transition(s, ma, "capa", item.id, "raise_capa", expected_version=item.version,
                          digest=CS.record_digest(s, "complaint", item), today=TODAY, fields={})
        with pytest.raises(NotFound):
            CS.transition(s, ma, "complaint", 9999, "block", expected_version=1, digest="0" * 64, today=TODAY,
                          fields={"note": "x"})


# ---------- R-146: what the modules import; the audit module untouched ----------

def test_the_complaint_modules_import_exactly_what_they_need():
    pkg = API / "qms_os" / "complaints"
    assert sorted(p.name for p in pkg.glob("*.py")) == ["__init__.py", "journey.py", "service.py", "states.py"]
    # journey.py (slice 11): tests/test_complaint_journey.py
    assert _imports(pkg / "states.py", "qms_os.complaints.states") == {"__future__", "__future__.annotations"}
    ours = {n for n in _imports(pkg / "service.py", "qms_os.complaints.service") if n.startswith("qms_os")}
    # exactly these: the state machine, the models, the read checks of the four evidence sources (documents, access,
    # mailbox), the role codes, the refusal types and the audit log, the clock and the canonical JSON of R-59;
    # nothing that grants, approves documents or skills, sends, drafts, routes, answers or remembers
    assert ours == {
        "qms_os.complaints", "qms_os.complaints.states", "qms_os.documents", "qms_os.documents.service",
        "qms_os.models", *(f"qms_os.models.{m}" for m in ("AgentChannelEvent", "Capa", "Complaint",
                                                           "ComplaintEvidence", "ComplaintMailSource", "Document",
                                                           "DocumentRevision", "MailboxMessage", "User",
                                                           "VoiceEvent", "WorkItemTransition")),
        "qms_os.rules.findings", "qms_os.rules.findings.Role", "qms_os.services", "qms_os.services.access",
        "qms_os.services.mailbox", "qms_os.services.common",
        *(f"qms_os.services.common.{n}" for n in ("AuditedRefusal", "Forbidden", "NotFound", "RuleViolation", "log")),
        "qms_os.timeutil", "qms_os.timeutil.utcnow", "qms_os.workflow.digest", "qms_os.workflow.digest._normalise",
        "qms_os.workflow.digest.dumps"}, sorted(ours)
    routes = {n for n in _imports(API / "qms_os" / "api" / "complaint_routes.py", "qms_os.api.complaint_routes")
              if n.startswith("qms_os")}
    assert routes == {"qms_os.api.deps", "qms_os.api.deps.DB_SESSION", "qms_os.api.deps.current_user",
                      "qms_os.api.deps.step_up_user", "qms_os.api.deps.today", "qms_os.complaints",
                      "qms_os.complaints.service", "qms_os.complaints.states", "qms_os.models",
                      "qms_os.models.User"}, sorted(routes)
    # only the reads and the one check each source already has: no writer of the sources is called
    tree = ast.parse((pkg / "service.py").read_text(encoding="utf-8"))
    calls = {f"{n.value.id}.{n.attr}" for n in ast.walk(tree) if isinstance(n, ast.Attribute)
             and isinstance(n.value, ast.Name) and n.value.id in ("D", "ACC", "MB")}
    assert calls == {"D.can_read_revision", "D.has_delegation", "ACC.effective_access", "MB.can_read_original"}


def test_the_audit_modules_corrective_actions_are_untouched(cx):
    c = cx.register()
    _capa(cx, c["id"])
    with cx.maker() as s:
        assert s.scalar(select(func.count()).select_from(CorrectiveAction)) == 0
    for name in ("service.py", "states.py"):
        text = (API / "qms_os" / "complaints" / name).read_text(encoding="utf-8")
        assert "CorrectiveAction" not in text and "corrective_actions" not in text and "Finding" not in text
    assert Capa.__tablename__ == "capas" and CorrectiveAction.__tablename__ == "corrective_actions"
