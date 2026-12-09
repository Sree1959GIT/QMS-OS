"""The agent-channel contract, the chat simulator and the spoken-summary consistency check (MVP-2 slice 6; ADR 0009
(e); R-90, R-91, R-100). Mode ``simulated``; synthetic fixtures only (FXD-01 to FXD-07); application clock 2026-12-01
(G8: 2027-01-02).

Exit criteria (ROADMAP, MVP-2 plan, slice 6), one section each below:
- every golden question G1 to G17 is answered through ``POST /api/v1/simulator/chat`` and through the CLI;
- a repeated event id returns the same response with no new audit event;
- a spoken summary with a number absent from the written response is ``held``;
- an unknown or inactive principal is ``refused`` with no text.

On PostgreSQL (``tests/test_postgres.py``) the endpoint and CLI use ``pg-fts``, the test oracle (R-83)."""
from __future__ import annotations

import io
import json
import threading
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from test_answers import _index_all, ax  # noqa: F401  (the fixture corpus, ingested; see test_answers.py)

from qms_os.answers import golden as GS
from qms_os.answers import service as A
from qms_os.auth.testing import TestIdentityProvider
from qms_os.channels import consistency as C
from qms_os.channels import simulator as SIM
from qms_os.channels.__main__ import main as cli
from qms_os.channels.contract import (
    CHANNEL_SIMULATOR,
    DualPayloadAgentResponse,
    InboundAgentEvent,
    PrincipalRef,
)
from qms_os.main import create_app
from qms_os.models import AgentChannelEvent, AgentProfile, AuditEvent, DocumentGrant, User
from qms_os.retrieval.adapters import PgFtsAdapter, ReferenceAdapter

CHAT = "/api/v1/simulator/chat"
TEST_ENV = {"QMS_MODE": "test"}
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _audit_count(s) -> int:
    return s.scalar(select(func.count()).select_from(AuditEvent))


@pytest.fixture
def sim(ax, engine, clock):  # noqa: F811
    clock.d = GS.TODAY
    with ax.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            _index_all(s, PgFtsAdapter(s))                       # pg-fts index entries, committed
            s.commit()
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        emails = {u.email.split("@")[0]: u.email for u in s.scalars(select(User))}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=ax.store)
    client = TestClient(app)

    class Sim:
        session = ax.session
        store = ax.store
        uid = ids
        email = emails
        raw = client

        def post(self, who: str | int, **body):
            uid = ids[who] if isinstance(who, str) else who
            return client.post(CHAT, json=body, headers={TestIdentityProvider.header: str(uid)})

        def ask(self, g: GS.Golden, event_id: str, **extra):
            clock.d = g.clock
            body = {"event_id": event_id, "session_id": "sess-1", "text": g.question, **extra}
            if g.historical:
                body["historical"] = True
            if g.as_of:
                body["as_of"] = g.as_of.isoformat()
            with ax.session() as s:
                _, person, agent_id = GS.access_for(s, g.asker)
            if agent_id is not None:
                body["agent_profile_id"] = agent_id
            return self.post(person.id, **body)

        def cli(self, *args, today=None, env=None):
            out = io.StringIO()
            rc = cli(["chat", *args], env=env or TEST_ENV, today=lambda: today or GS.TODAY, out=out, engine=engine)
            return rc, (json.loads(out.getvalue()) if out.getvalue() else None)

        def cli_ask(self, g: GS.Golden, event_id: str):
            with ax.session() as s:
                _, person, agent_id = GS.access_for(s, g.asker)
            args = [g.question, "--person-email", person.email, "--event-id", event_id]
            if agent_id is not None:
                args += ["--agent-id", str(agent_id)]
            if g.historical:
                args.append("--historical")
            if g.as_of:
                args += ["--as-of", g.as_of.isoformat()]
            return self.cli(*args, today=g.clock)

    return Sim()


def _check_golden(g: GS.Golden, body: dict) -> list[str]:
    """The golden checks on a DualPayloadAgentResponse body (as ``golden.check`` does on an Answer)."""
    problems = []
    if body["integration_mode"] != "simulated" or body["approval_state"] != "not_applicable":
        problems.append("mode or approval state")
    if body["generated_by"] != A.GENERATED_BY:
        problems.append("generated_by")
    if not g.expect:
        if (body["written_response"], body["spoken_summary"], body["citations"], body["policy_status"]) != (
                A.NO_AUTHORISED_SOURCE, A.NO_AUTHORISED_SOURCE_SPOKEN, [], "no_authorised_source"):
            problems.append("expected the exact no-authorised-source reply")
        return problems
    got = tuple(c["citation"] for c in body["citations"])
    if body["policy_status"] != "answered" or got != g.expect:
        problems.append(f"{body['policy_status']} {got!r} != {g.expect!r}")
    quotes = "\n".join(c["quote"] for c in body["citations"])
    problems += [f"quote lacks {t!r}" for t in g.quote_has if t not in quotes]
    problems += [f"quote holds {t!r}" for t in g.quote_lacks if t in quotes]
    if body["spoken_summary"] in ("", body["written_response"]) or \
            any(c["quote"] in body["spoken_summary"] for c in body["citations"]):
        problems.append("the spoken summary is missing or repeats the written text")
    if C.problems(body["spoken_summary"], body["written_response"], body["citations"]):
        problems.append("inconsistent spoken summary")
    if any(c["historical"] != g.historical for c in body["citations"]):
        problems.append("historical label")
    return problems


# ---------- exit criterion 1: every golden question through the endpoint and the CLI ----------

@pytest.mark.parametrize("gid", [g.gid for g in GS.GOLDEN])
def test_golden_question_through_the_simulator_endpoint(sim, gid):
    g = GS.BY_ID[gid]
    r = sim.ask(g, f"http-{gid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert _check_golden(g, body) == [], body
    assert body["event_id"] == f"http-{gid}" and body["response_id"] and body["trace_id"]
    assert body["revision_filter"] == ("historical" if g.historical else "approved_in_effect")


@pytest.mark.parametrize("gid", [g.gid for g in GS.GOLDEN])
def test_golden_question_through_the_cli(sim, gid):
    g = GS.BY_ID[gid]
    rc, body = sim.cli_ask(g, f"cli-{gid}")
    assert rc == 0 and _check_golden(g, body) == [], body
    with sim.session() as s:
        ev = list(s.scalars(select(AuditEvent).where(AuditEvent.action.like("answer.%"))
                            .order_by(AuditEvent.id.desc())))[0]
        assert ev.detail["event_id"] == f"cli-{gid}" and (ev.actor_kind, ev.channel) == ("operator", "cli")


def test_the_endpoint_and_the_cli_give_the_answer_service_response(sim):
    """The simulator adds the channel fields only: written text, spoken summary and citations are the service's."""
    for g in GS.GOLDEN:
        via_http = sim.ask(g, f"eq-http-{g.gid}").json()
        _, via_cli = sim.cli_ask(g, f"eq-cli-{g.gid}")
        with sim.session() as s:
            access, person, agent_id = GS.access_for(s, g.asker)
            a = ReferenceAdapter() if s.get_bind().dialect.name != "postgresql" else PgFtsAdapter(s)
            direct = A.answer(s, _index_all(s, a) if isinstance(a, ReferenceAdapter) else a, access, g.question,
                              actor=person, on=g.clock, historical=g.historical, as_of=g.as_of,
                              store=sim.store).body()
            s.rollback()
        keys = ("written_response", "spoken_summary", "citations", "policy_status", "revision_filter")
        assert {k: via_http[k] for k in keys} == {k: via_cli[k] for k in keys} == {k: direct[k] for k in keys}, g.gid


def test_the_g13_agent_is_answered_as_the_agent_not_as_its_person(sim):
    g10 = GS.BY_ID["G10"]                                        # the MA reads FXD-06 (confidential)
    assert sim.ask(g10, "g10-person").json()["policy_status"] == "answered"
    g13 = sim.ask(GS.BY_ID["G13"], "g13-agent").json()           # the same question as the MA's internal agent
    assert g13["written_response"] == A.NO_AUTHORISED_SOURCE
    with sim.session() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "answer.no_authorised_source")
                       .order_by(AuditEvent.id.desc())).first()
        assert ev.detail["event_id"] == "g13-agent" and ev.detail["agent_id"]


def test_the_endpoint_validates_the_message(sim):
    ok = {"event_id": "v-1", "session_id": "s", "text": "How often?"}
    assert sim.post(GS.AUDITOR, **ok).status_code == 200
    assert sim.post(GS.AUDITOR, **{**ok, "event_id": "v 2"}).status_code == 422             # id pattern
    assert sim.post(GS.AUDITOR, **{**ok, "event_id": "x" * 129}).status_code == 422
    assert sim.post(GS.AUDITOR, **{**ok, "event_id": "v-3", "text": "x" * 501}).status_code == 422
    assert sim.post(GS.AUDITOR, **{**ok, "event_id": "v-4", "as_of": "2025-06-01"}).status_code == 422
    for extra in ({"person_id": 1}, {"principal_ref": {"person_id": 1}}, {"channel": "telegram"},
                  {"integration_mode": "live"}, {"received_at": "2026-12-01T00:00:00Z"}):
        assert sim.post(GS.AUDITOR, **{**ok, "event_id": "v-5", **extra}).status_code == 422, extra


def test_the_contract_types():
    ev = dict(event_id="e-1", channel=CHANNEL_SIMULATOR, channel_message_id="m-1", session_id="s-1",
              principal_ref=PrincipalRef(1), received_at=NOW, text="How often?")
    assert InboundAgentEvent(**ev).integration_mode == "simulated"
    assert "How often" not in repr(InboundAgentEvent(**ev))                   # the text is not in the repr
    for bad in ({"received_at": NOW.replace(tzinfo=None)}, {"as_of": date(2025, 1, 1)}, {"integration_mode": "live"},
                {"event_id": ""}, {"session_id": "a b"}, {"text": ""}, {"text": "x" * 501}):
        with pytest.raises(ValueError):
            InboundAgentEvent(**{**ev, **bad})
    with pytest.raises(AssertionError):
        DualPayloadAgentResponse("e", "r", "text", "", (), "refused", "not_applicable", "approved_in_effect", "none",
                                 "simulated", "t")
    with pytest.raises(AssertionError):
        DualPayloadAgentResponse("e", "r", "", "", (), "maybe", "not_applicable", "approved_in_effect", "none",
                                 "simulated", "t")
    r = DualPayloadAgentResponse("e", "r", "w", "s", ({"a": 1},), "answered", "not_applicable", "historical",
                                 "extractive/1", "simulated", "t")
    assert DualPayloadAgentResponse.from_body(r.body()) == r


# ---------- exit criterion 2: a repeated event id returns the same response with no new audit event ----------

def test_a_repeated_event_id_returns_the_same_response_with_no_new_audit_event(sim):
    g1 = GS.BY_ID["G1"]
    first = sim.ask(g1, "repeat-1")
    with sim.session() as s:
        before = _audit_count(s)
    again = sim.ask(g1, "repeat-1")
    assert again.status_code == 200 and again.content == first.content            # byte for byte, same ids
    with sim.session() as s:
        assert _audit_count(s) == before
        assert s.scalar(select(func.count()).select_from(AgentChannelEvent)
                        .where(AgentChannelEvent.event_id == "repeat-1")) == 1


def test_a_repeated_event_id_through_the_cli_replays_with_no_new_audit_event(sim):
    g5 = GS.BY_ID["G5"]
    rc1, first = sim.cli_ask(g5, "cli-repeat")
    with sim.session() as s:
        before = _audit_count(s)
    rc2, again = sim.cli_ask(g5, "cli-repeat")
    assert rc1 == rc2 == 0 and again == first
    with sim.session() as s:
        assert _audit_count(s) == before


def test_a_no_source_reply_is_replayed_too(sim):
    g11 = GS.BY_ID["G11"]
    first = sim.ask(g11, "repeat-nas")
    with sim.session() as s:
        before = _audit_count(s)
    assert sim.ask(g11, "repeat-nas").content == first.content
    with sim.session() as s:
        assert _audit_count(s) == before


def test_a_reused_event_id_from_another_principal_or_request_is_refused_not_replayed(sim):
    g1 = GS.BY_ID["G1"]
    assert sim.ask(g1, "reuse-1").json()["policy_status"] == "answered"
    other = sim.post(GS.MA, event_id="reuse-1", session_id="sess-1", text=g1.question)      # another person
    changed = sim.post(GS.AUDITOR, event_id="reuse-1", session_id="sess-1", text="Another question?")
    other_session = sim.post(GS.AUDITOR, event_id="reuse-1", session_id="sess-2", text=g1.question)
    for r in (other, changed, other_session):
        assert r.status_code == 403
        b = r.json()
        assert (b["policy_status"], b["written_response"], b["spoken_summary"], b["citations"]) == (
            "refused", "", "", [])
    with sim.session() as s:
        reasons = [e.detail["reason"] for e in s.scalars(select(AuditEvent).where(
            AuditEvent.action == "channel.event.refused"))]
        assert reasons == ["event_conflict"] * 3


def test_a_replay_is_refused_when_the_principal_may_no_longer_read_the_source(sim):
    g10 = GS.BY_ID["G10"]                                          # MA, FXD-06 confidential
    assert sim.ask(g10, "replay-revoked").json()["policy_status"] == "answered"
    with sim.session() as s:
        for grant in s.scalars(select(DocumentGrant).where(DocumentGrant.role == "MA",
                                                           DocumentGrant.revoked_at.is_(None))):
            grant.revoked_at = NOW
        s.commit()
    r = sim.ask(g10, "replay-revoked")
    assert r.status_code == 403 and r.json()["written_response"] == "" and r.json()["citations"] == []
    with sim.session() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "channel.event.refused")).one()
        assert ev.detail["reason"] == "not_readable_now"


def test_the_idempotency_record_is_immutable_and_holds_no_question_text(sim):
    from sqlalchemy.exc import DBAPIError

    g1 = GS.BY_ID["G1"]
    sim.ask(g1, "immutable-1")
    with sim.session() as s:
        row = s.scalars(select(AgentChannelEvent).where(AgentChannelEvent.event_id == "immutable-1")).one()
        assert row.integration_mode == "simulated" and len(row.request_sha256) == 64
        assert g1.question not in json.dumps(row.response) and g1.question not in repr(vars(row))
    for change in ("update agent_channel_events set policy_status = 'held'", "delete from agent_channel_events"):
        with sim.session() as s, pytest.raises(DBAPIError):
            s.execute(text(change))
            s.flush()


# ---------- exit criterion 3: a number absent from the written response is held ----------

def _with_extra_number(monkeypatch):
    original = A.spoken_summary
    monkeypatch.setattr(A, "spoken_summary", lambda cites: original(cites) + " Allow 45 days.")


def test_a_spoken_summary_with_a_number_absent_from_the_written_response_is_held(sim, monkeypatch):
    _with_extra_number(monkeypatch)
    r = sim.ask(GS.BY_ID["G1"], "held-1")
    assert r.status_code == 200
    b = r.json()
    assert (b["policy_status"], b["written_response"], b["spoken_summary"], b["citations"]) == ("held", "", "", [])
    with sim.session() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "channel.response.held")).one()
        assert ev.detail == {"rules": ["number"], "channel": "simulator", "event_id": "held-1"}
        before = _audit_count(s)
    assert sim.ask(GS.BY_ID["G1"], "held-1").content == r.content                # a held response is replayed
    with sim.session() as s:
        assert _audit_count(s) == before


def test_mutation_removing_the_consistency_check_is_caught(sim, monkeypatch):
    """Without the check the contradicting summary is released: the held test above would fail."""
    _with_extra_number(monkeypatch)
    monkeypatch.setattr(C, "problems", lambda *_a, **_k: [])
    b = sim.ask(GS.BY_ID["G1"], "mutation-1").json()
    assert b["policy_status"] == "answered" and "45 days" in b["spoken_summary"]


def test_a_held_response_through_the_cli(sim, monkeypatch):
    _with_extra_number(monkeypatch)
    rc, b = sim.cli_ask(GS.BY_ID["G4"], "cli-held")
    assert rc == 3 and b["policy_status"] == "held" and b["written_response"] == b["spoken_summary"] == ""


def test_the_shipped_spoken_templates_pass_for_every_golden_answer(sim):
    """Every golden answer is released (none held) with the templates as they are: the check does not hold good
    answers."""
    for g in GS.GOLDEN:
        assert sim.ask(g, f"tpl-{g.gid}").json()["policy_status"] in ("answered", "no_authorised_source"), g.gid


def _cite(**kw):
    return {"document_id": 1, "historical": False, "revision_status": "approved", **kw}


@pytest.mark.parametrize("spoken,expect", [
    ("This comes from X, revision B, in effect since 2026-03-01. The written reply has the exact wording.", []),
    ("This comes from X, revision B, in effect since 2026-03-01. Allow 45 days.", ["number"]),
    ("Reviewed every twenty-four months.", []),
    ("Reviewed every thirty-six months.", ["number"]),
    ("Reviewed every 24 months.", []),
    ("Reviewed every 36 months.", ["number"]),
    ("Revision C applies.", ["revision_label"]),
    ("In effect since 2026-04-01.", ["date"]),
    ("In effect since March 2026.", ["month"]),
    ("You may read it.", []),
    ("See section 4.2.", []),
    ("See section 4.3.", ["number"]),
    ("Two documents answer this: X and Y. The written reply quotes both.", ["count"]),
])
def test_the_consistency_rules(spoken, expect):
    written = ('"Documents are reviewed at least every 24 months." [FXD-01 rev B, §4.2, chars 147–221, '
               'sha256:1e974a012962]\n\nSources:\n- X, revision B, effective 2026-03-01')
    assert C.problems(spoken, written, [_cite()]) == expect


def test_the_count_phrase_is_checked_against_the_cited_documents():
    s = "Two documents answer this: X and Y. The written reply quotes both."
    assert C.problems(s, "w", [_cite(document_id=1), _cite(document_id=2)]) == []
    assert C.problems(s, "w", [_cite(document_id=1), _cite(document_id=1)]) == ["count"]


def test_a_historical_or_superseded_source_is_never_called_approved_or_current():
    written = "rev A, effective 2025-01-01"
    for cite in (_cite(historical=True), _cite(revision_status="superseded"), _cite(revision_status="obsolete")):
        assert C.problems("Revision A is approved.", written, [cite]) == ["not_current"]
        assert C.problems("Revision A is the current one.", written, [cite]) == ["not_current"]
        assert C.problems("Revision A took effect on 2025-01-01.", written, [cite]) == []
    assert C.problems("Revision A is approved.", written, [_cite()]) == []


def test_number_reading():
    assert C.numbers("1,200 characters, 8,5 and 8.5, 007, twenty-four, Two") == {"1200", "8.5", "7", "24", "2"}
    assert C.numbers("sha256:1e974a012962 on 2026-03-01") == set()          # hex and ISO dates are not numbers


# ---------- exit criterion 4: an unknown or inactive principal is refused with no text ----------

def _event(person_id: int, agent_id: int | None = None, event_id: str = "svc-1", text: str = "How often?"):
    return InboundAgentEvent(event_id, CHANNEL_SIMULATOR, event_id, "s-1", PrincipalRef(person_id, agent_id), NOW,
                             text)


def _assert_refused(b: dict, reason: str, s) -> None:
    assert (b["policy_status"], b["written_response"], b["spoken_summary"], b["citations"], b["generated_by"]) == (
        "refused", "", "", [], "none")
    ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "channel.event.refused")
                   .order_by(AuditEvent.id.desc())).first()
    assert ev.detail["reason"] == reason


def test_an_unknown_or_inactive_principal_is_refused_by_the_service(sim):
    with sim.session() as s:
        a = ReferenceAdapter()
        _assert_refused(SIM.handle(s, _event(999_999), a, on=GS.TODAY).body(), "unknown_principal", s)
        auditor = s.get(User, sim.uid[GS.AUDITOR])
        auditor.active = False
        s.flush()
        _assert_refused(SIM.handle(s, _event(auditor.id, event_id="svc-2"), a, on=GS.TODAY).body(),
                        "inactive_principal", s)
        assert s.scalar(select(func.count()).select_from(AgentChannelEvent)) == 0       # refusals are not stored
        s.rollback()


def test_an_unknown_or_inactive_principal_is_refused_by_the_endpoint(sim):
    g1 = GS.BY_ID["G1"]
    body = {"event_id": "p-1", "session_id": "s", "text": g1.question}
    with sim.session() as s:
        ma_agent = s.scalars(select(AgentProfile).where(AgentProfile.person_id == sim.uid[GS.MA])).one()
        aud = s.get(User, sim.uid[GS.AUDITOR])
        own = AgentProfile(label="Synthetic agent (fixture)", person_id=aud.id, max_classification="internal",
                           enrolled_by_id=sim.uid["md"], revoked_at=NOW, revoked_by_id=sim.uid["md"])
        s.add(own)
        s.commit()
        own_id = own.id
    cases = [({"agent_profile_id": 999_999}, GS.AUDITOR, "unknown_agent"),
             ({"agent_profile_id": ma_agent.id}, GS.AUDITOR, "unknown_agent"),        # another person's agent
             ({"agent_profile_id": own_id}, GS.AUDITOR, "inactive_agent")]           # revoked
    for i, (extra, who, reason) in enumerate(cases):
        r = sim.post(who, **{**body, "event_id": f"p-{i}", **extra})
        assert r.status_code == 403, r.text
        with sim.session() as s:
            _assert_refused(r.json(), reason, s)
    with sim.session() as s:
        s.get(User, sim.uid[GS.VIEWER]).active = False
        s.commit()
    r = sim.post(GS.VIEWER, **{**body, "event_id": "p-inactive"})
    assert r.status_code == 403
    with sim.session() as s:
        _assert_refused(r.json(), "inactive_principal", s)
    for headers in ({}, {TestIdentityProvider.header: "999999"}):                   # nobody signed in; unknown id
        r = sim.raw.post(CHAT, json={**body, "event_id": "p-anon"}, headers=headers)
        assert r.status_code == 401 and "written_response" not in r.json()
    with sim.session() as s:
        assert s.scalar(select(func.count()).select_from(AgentChannelEvent)) == 0


def test_an_unknown_or_inactive_principal_is_refused_by_the_cli(sim):
    q = GS.BY_ID["G1"].question
    rc, b = sim.cli(q, "--person-email", "nobody@fixture-org.example", "--event-id", "cli-unknown")
    assert rc == 2
    with sim.session() as s:
        _assert_refused(b, "unknown_principal", s)
    rc, b = sim.cli(q, "--person-email", sim.email[GS.AUDITOR], "--agent-id", "999999", "--event-id", "cli-agent")
    assert rc == 2
    with sim.session() as s:
        _assert_refused(b, "unknown_agent", s)
        s.get(User, sim.uid[GS.AUDITOR]).active = False
        s.commit()
    rc, b = sim.cli(q, "--person-email", sim.email[GS.AUDITOR], "--event-id", "cli-inactive")
    assert rc == 2
    with sim.session() as s:
        _assert_refused(b, "inactive_principal", s)


def test_the_cli_refuses_operational_mode_and_bad_input(sim, capsys):
    q = GS.BY_ID["G1"].question
    assert sim.cli(q, "--person-email", sim.email[GS.AUDITOR], env={"QMS_MODE": "operational"}) == (2, None)
    assert sim.cli("", "--person-email", sim.email[GS.AUDITOR]) == (2, None)                  # empty text
    assert sim.cli(q, "--person-email", sim.email[GS.AUDITOR], "--as-of", "2025-06-01") == (2, None)
    assert "refused:" in capsys.readouterr().err


def test_the_cli_runs_on_a_database_named_by_the_environment(tmp_path):
    """Without an injected engine: QMS_DATABASE_URL names a fresh SQLite file with the person fixture only."""
    from qms_os.db import create_all, make_engine, make_sessionmaker
    from qms_os.fixtures import load

    url = f"sqlite:///{(tmp_path / 'sim.db').as_posix()}"
    eng = make_engine(url)
    create_all(eng)
    with make_sessionmaker(eng)() as s:
        load(s)
        s.commit()
        email = s.scalars(select(User.email).where(User.email.like("qa_auditor@%"))).one()
    eng.dispose()
    out = io.StringIO()
    rc = cli(["chat", "What colour are the office walls?", "--person-email", email, "--event-id", "env-1"],
             env={**TEST_ENV, "QMS_DATABASE_URL": url}, out=out)
    assert rc == 0 and json.loads(out.getvalue())["written_response"] == A.NO_AUTHORISED_SOURCE


# ---------- concurrency (PostgreSQL only) ----------

def test_two_concurrent_sends_of_one_event_id_record_one_response(sim):
    """The unique (channel, event_id) key decides: the second request waits, then gets 409 and changes nothing;
    sent again, it gets the stored response."""
    with sim.session() as s:
        if s.get_bind().dialect.name != "postgresql":
            pytest.skip("needs two real connections (PostgreSQL)")
        person = s.get(User, sim.uid[GS.AUDITOR])
    first = sim.session()
    second = sim.session()
    try:
        ev = _event(person.id, event_id="race-1", text=GS.BY_ID["G1"].question)
        r1 = SIM.handle(first, ev, PgFtsAdapter(first), on=GS.TODAY)
        errors = []

        def other():
            try:
                SIM.handle(second, ev, PgFtsAdapter(second), on=GS.TODAY)
            except SIM.EventInProgress as e:
                errors.append(e)
                second.rollback()

        t = threading.Thread(target=other)
        t.start()
        t.join(1.0)
        assert t.is_alive()                            # waiting on the first transaction's unique key
        first.commit()
        t.join(10)
        assert len(errors) == 1
    finally:
        first.close()
        second.close()
    with sim.session() as s:
        assert SIM.handle(s, ev, PgFtsAdapter(s), on=GS.TODAY) == r1
        assert s.scalar(select(func.count()).select_from(AgentChannelEvent)) == 1
