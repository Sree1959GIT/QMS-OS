"""PostgreSQL integration tests (marker ``postgres``). Not run in CI.

Skipped unless QMS_TEST_POSTGRES_URL names a local database ending in ``_test`` (see pg_support.py). They drop and
rebuild that database's schema with ``alembic upgrade head`` and use only the synthetic fixture.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pg_support as PG
import pytest

URL = PG.checked_url()
pytestmark = pytest.mark.postgres
if URL is None:
    pytest.skip(f"{PG.ENV} is not set", allow_module_level=True)

import test_auth as TA  # noqa: E402  (sign-in harness; its tests are not collected here)
from alembic import command  # noqa: E402
from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from argon2 import PasswordHasher  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, delete, select, text  # noqa: E402
from sqlalchemy.exc import DBAPIError, StatementError  # noqa: E402

# Representative existing flows, collected again here so they run on PostgreSQL through the `engine` fixture below.
from test_api_risk_reports import test_owner_assesses_ma_co_approves_top_management_signs_off  # noqa: E402,F401
from test_api_workflow import test_full_nc_lifecycle, test_programme_plan_validate_approve  # noqa: E402,F401
from test_knowledge_module import test_governance_flow  # noqa: E402,F401
from test_no_retention import test_records_survive_ten_years_of_normal_operation  # noqa: E402,F401
from test_risk_signoff import (  # noqa: E402,F401
    test_reassessment_keeps_last_approved_visible_and_distinct_from_the_new_draft,
)
from test_timestamps import test_api_timestamps_are_timezone_aware_utc  # noqa: E402,F401

from qms_os.auth import service as AS  # noqa: E402
from qms_os.db import (  # noqa: E402
    Base,
    DatabaseSchemaError,
    make_engine,
    make_sessionmaker,
    normalise_url,
    require_schema_at_head,
)
from qms_os.fixtures import load  # noqa: E402
from qms_os.knowledge.store import KnowledgeBase  # noqa: E402
from qms_os.main import create_app  # noqa: E402
from qms_os.models import AccountAction, AuditEvent, AuthSession, User, UserCredential  # noqa: E402


@pytest.fixture(scope="module")
def pg():
    eng = make_engine(URL)
    PG.rebuild_schema(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def engine(pg):
    """Overrides conftest's engine: the migrated PostgreSQL test database, emptied and loaded with the fixture."""
    PG.empty_tables(pg)
    with make_sessionmaker(pg)() as s:
        load(s)
        s.commit()
    return pg


def test_migrated_schema_matches_the_models(pg):
    """``alembic upgrade head`` builds the schema the models describe (compare_type=True).

    Known gaps of Alembic autogenerate, so this test cannot catch them: table and column renames (seen as
    drop + add), changes to anonymous constraint names, CHECK constraints, some server-default changes, enum
    value changes, sequences, triggers and functions. Python-side rules on a TypeDecorator (the UTC rule in
    ``UTCDateTime``) are not in the schema at all; the column type is compared through the decorator's impl.
    """
    from qms_os.models import PG_ONLY_SCHEMA

    def include(obj, name, type_, reflected, compare_to):
        """Leave out only the PostgreSQL-only full-text column and its index (R-83; ``PG_ONLY_SCHEMA``)."""
        full = f"{obj.table.name}.{name}" if type_ == "column" else name
        return (type_, full) not in PG_ONLY_SCHEMA

    with pg.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True,
                                                                      "include_object": include}),
                                [Base.metadata, KnowledgeBase.metadata])
    assert diff == []
    with pg.connect() as conn:                     # and the PostgreSQL-only objects do exist
        assert conn.scalar(text("select generation_expression from information_schema.columns where table_name = "
                                "'document_chunks' and column_name = 'search_vector'")) is not None
        assert conn.scalar(text("select indexdef from pg_indexes where indexname = "
                                "'ix_document_chunks_search_vector'")).find("USING gin") > 0


def test_every_timestamp_column_is_timestamptz(pg):
    with pg.connect() as conn:
        types = set(conn.scalars(text(
            "select data_type from information_schema.columns where table_schema = 'public' "
            "and data_type like 'timestamp%'")))
    assert types == {"timestamp with time zone"}


def test_schema_is_at_head_and_downgrade_refuses(pg):
    require_schema_at_head(pg)
    with pytest.raises(NotImplementedError, match="downgrade is not supported"):
        with pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "base")
    require_schema_at_head(pg)            # the failed downgrade changed nothing


def test_workflow_grants_migration_upgrades_additively_and_refuses_downgrade(pg):
    """Migration f06d2c9357ad (R-74): from its parent, an existing guideline gets classification 'internal'; both
    tables' CHECK constraints refuse bad values; the downgrade raises and changes nothing. The module's schema is
    rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    def constraints(conn) -> set[str]:
        return set(conn.scalars(text(
            "select conname from pg_constraint where conname like 'ck_workflow_g%' and contype = 'c'")))

    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "03c084021bfa")
            assert constraints(conn) == set()
            dept = conn.scalar(text("insert into departments (code, name) values ('syn', 'Synthetic (fixture)') "
                                    "returning id"))
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            conn.execute(text("insert into workflow_guidelines (title, department_id, \"references\", active, "
                              "created_by_id, created_at) values ('Existing (fixture)', :d, '[]', true, :u, now())"),
                         {"d": dept, "u": user})
            command.upgrade(PG.alembic_config(conn), "f06d2c9357ad")
            assert conn.scalar(text("select classification from workflow_guidelines")) == "internal"
            assert constraints(conn) == {"ck_workflow_grants_role", "ck_workflow_grants_max_classification",
                                         "ck_workflow_guidelines_classification"}
        for sql in ("update workflow_guidelines set classification = 'secret'",
                    "insert into workflow_grants (role, max_classification, granted_at) values ('MA', 'secret', now())",
                    "insert into workflow_grants (role, max_classification, granted_at) values ('X', 'public', now())"):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "03c084021bfa")
        with pg.connect() as conn:
            assert constraints(conn) == {"ck_workflow_grants_role", "ck_workflow_grants_max_classification",
                                         "ck_workflow_guidelines_classification"}
            assert conn.scalar(text("select version_num from alembic_version")) == "f06d2c9357ad"
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_app_refuses_to_start_unless_schema_is_at_head(pg, clock):
    with pg.begin() as conn:
        command.stamp(PG.alembic_config(conn), "base")
    try:
        with pytest.raises(DatabaseSchemaError, match="no revision"):
            create_app(engine=pg, today=clock, mode="test")
    finally:
        with pg.begin() as conn:
            command.stamp(PG.alembic_config(conn), "head")
    assert TestClient(create_app(engine=pg, today=clock, mode="test")).get("/api/v1/health").status_code == 200


def test_timestamps_stay_utc_when_the_session_time_zone_is_not_utc(pg):
    PG.empty_tables(pg)
    eng = create_engine(normalise_url(URL), connect_args={"options": "-c TimeZone=America/St_Johns"})
    try:
        maker = make_sessionmaker(eng)
        with maker() as s:
            assert s.scalar(text("show timezone")) == "America/St_Johns"
            # noqa reason: a naive datetime on purpose - this test proves the write is rejected
            s.add(AuditEvent(action="t", entity="x", at=datetime(2026, 1, 1, 12, 0)))  # noqa: DTZ001
            with pytest.raises(StatementError, match="naive datetime rejected"):
                s.flush()
        other = timezone(timedelta(hours=-3, minutes=-30))
        with maker() as s:
            e = AuditEvent(action="t", entity="x", at=datetime(2025, 12, 31, 20, 30, tzinfo=other))
            s.add(e)
            s.commit()
            eid = e.id
        with maker() as s:
            at = s.get(AuditEvent, eid).at
        assert at == datetime(2026, 1, 1, 0, 0, tzinfo=UTC) and at.utcoffset() == timedelta(0)
    finally:
        eng.dispose()


# ---------- concurrent sign-in (R-3): the credential row is locked with SELECT ... FOR UPDATE ----------

def _together(n, fn):
    """Run fn(0..n-1) in n threads released at the same moment."""
    barrier = threading.Barrier(n)

    def run(i):
        barrier.wait()
        return fn(i)
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(run, range(n)))


def test_same_totp_code_in_parallel_signs_in_exactly_once(engine):
    h = TA.Harness(engine)
    qa = h.onboard(h.bootstrap(), "qa_head")
    h.now.tick()
    code, clients = qa.code(), [h.client() for _ in range(2)]
    results = _together(2, lambda i: clients[i].post("/api/v1/auth/login", json={
        "email": qa.email, "password": qa.password, "code": code}).status_code)
    assert sorted(results) == [200, 401]


@pytest.mark.parametrize("n, counted, locked", [(4, 4, False), (8, 5, True)])
def test_parallel_wrong_passwords_are_each_counted(engine, n, counted, locked):
    """N simultaneous wrong passwords add exactly N (no lost updates); from the fifth the account is locked and
    later attempts are refused without counting."""
    h = TA.Harness(engine)
    qa = h.onboard(h.bootstrap(), "qa_head")
    clients = [h.client() for _ in range(n)]
    results = _together(n, lambda i: clients[i].post("/api/v1/auth/login", json={
        "email": qa.email, "password": "wrong " + qa.password, "code": "000000"}).status_code)
    assert results == [401] * n
    with h.db() as s:
        cred = s.get(UserCredential, h.uid("qa_head"))
        assert cred.failed_attempts == counted and (cred.locked_until is not None) is locked


# ---------- concurrent credential reset (R-3): person, credential and action rows are locked in a fixed order ---------

def _reset_requested(h, slow_target_password=False):
    """Three account admins (initiator plus two possible approvers), a target with an account, a pending reset.
    ``slow_target_password`` hashes the target's password with costly Argon2 parameters (verification ~0.3 s), so a
    sign-in spends that long inside its transaction after reading the credential."""
    first = h.bootstrap()
    approvers = [h.onboard(first, "md"), h.onboard(first, "hr_head")]
    with h.db() as s:
        for local in ("md", "hr_head"):
            s.get(User, h.uid(local)).platform_role = AS.ACCOUNT_ADMIN
        s.commit()
    if slow_target_password:
        h.ctx.hasher = PasswordHasher(time_cost=12, memory_cost=65536, parallelism=1)
    target = h.onboard(first, "qa_head", approver=approvers[0])   # three admin records: invitations are approved
    h.ctx.hasher = TA.FAST
    first.login()                                            # fresh step-up for the request
    action = first.post(f"/api/v1/admin/accounts/{h.uid('qa_head')}/reset", {"identity_proof": "seen in person"}).json()
    assert action["status"] == "pending_approval", action
    for a in approvers:
        assert a.login().status_code == 200                  # fresh step-up for the approval
    return approvers, target, action["id"], action["verification_code"]


def _assert_reset_state(h, action_id):
    uid = h.uid("qa_head")
    with h.db() as s:
        cred = s.get(UserCredential, uid)
        assert (cred.status, cred.password_hash, cred.totp_secret_enc, cred.totp_enrolled_at) == ("invited", None, None,
                                                                                                    None)
        live = s.scalars(select(AuthSession).where(AuthSession.user_id == uid, AuthSession.revoked_at.is_(None))).all()
        assert live == []                                     # no session survives the reset
        approved = s.scalars(select(AuditEvent).where(AuditEvent.action == "auth.reset.approved")).all()
        assert len(approved) == 1
        action = s.get(AccountAction, action_id)
        assert action.status == "link_issued" and action.approved_by_id is not None
        return action.approved_by_id


def test_two_concurrent_approvals_of_one_reset_approve_exactly_once(engine):
    h = TA.Harness(engine)
    approvers, _, action_id, code = _reset_requested(h)
    results = _together(2, lambda i: approvers[i].post(f"/api/v1/admin/account-actions/{action_id}/approve"))
    assert sorted(r.status_code for r in results) == [200, 422]
    winner = next(r.json() for r in results if r.status_code == 200)
    assert _assert_reset_state(h, action_id) == winner["approved_by_id"]
    setup = h.client().post("/api/v1/auth/setup", json={"token": winner["link_token"], "verification_code": code,
                                                     "password": TA.GOOD})
    assert setup.status_code == 200                           # the single issued link is the one that works


def test_reset_approval_racing_the_person_signing_in_leaves_a_consistent_state(engine):
    """The approval starts while the sign-in is verifying the (slow) password. Locked: the approval waits for the
    sign-in and then revokes its session. Unlocked, the approval would commit mid-sign-in and the sign-in would still
    issue a session for a reset account."""
    h = TA.Harness(engine)
    approvers, target, action_id, _ = _reset_requested(h, slow_target_password=True)
    h.now.tick()
    code = target.code()

    def act(i):
        if i == 0:
            time.sleep(0.15)                                  # let the sign-in read the credential first
            return approvers[0].post(f"/api/v1/admin/account-actions/{action_id}/approve").status_code
        return target.c.post("/api/v1/auth/login", json={"email": target.email, "password": target.password,
                                                       "code": code}).status_code
    approval, sign_in = _together(2, act)
    assert approval == 200 and sign_in in (200, 401)          # either order is valid ...
    _assert_reset_state(h, action_id)                         # ... but never a live session after the reset


# ---------- account_admin role changes (operator CLI): all admins' person rows locked in id order ----------

def test_two_concurrent_revocations_never_leave_zero_account_admins(engine, monkeypatch):
    """Each admin revokes the other at the same moment. A 0.3 s pause after counting the remaining admins keeps
    both transactions between their count and their write at once: with the locks the second waits before it
    counts and is refused; without them both would count the other admin and both succeed."""
    from qms_os.auth import cli
    count = AS._active_admins

    def slow_count(s, *exclude):
        result = count(s, *exclude)
        time.sleep(0.3)
        return result
    monkeypatch.setattr(AS, "_active_admins", slow_count)
    h = TA.Harness(engine)
    first = h.bootstrap()
    second = h.onboard(first, "md")
    assert cli.run_grant(h.app.state.sessionmaker, second.email, read_line=lambda _: second.email,
                         write=lambda _: None) == 0
    emails = [first.email, second.email]
    results = _together(2, lambda i: cli.run_revoke(h.app.state.sessionmaker, emails[i], write=lambda _: None))
    assert sorted(results) == [0, 1]                                  # one revocation wins, the other is refused
    with h.db() as s:
        admins = s.scalars(select(User).where(User.platform_role == AS.ACCOUNT_ADMIN)).all()
        revoked = s.scalars(select(AuditEvent).where(AuditEvent.action == "auth.account_admin.revoked")).all()
    assert len(admins) == 1 and len(revoked) == 1


# ---------- account admin and org admin are never held by one person (R-40) ----------

def _wait_until_waiting_on_a_lock(engine, pid: int, deadline_s: float = 10.0) -> bool:
    """Poll pg_stat_activity until backend ``pid`` waits on a lock. No sleep: each poll is its own autocommit
    statement (PostgreSQL caches activity statistics within a transaction)."""
    end = time.monotonic() + deadline_s
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        while time.monotonic() < end:
            if c.execute(text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :p"),
                         {"p": pid}).scalar() == "Lock":
                return True
    return False


@pytest.mark.parametrize("first", ["org_admin", "account_admin"])
def test_concurrent_account_admin_and_org_admin_grants_never_both_succeed(engine, first):
    """Deterministic: the first grant holds the person's row lock (uncommitted) while the second grant, in another
    session, is shown to be waiting for that lock; only then does the first commit. The second must then see the
    first and be refused. Invariant: one person never holds both (R-40)."""
    import queue

    from qms_os.auth.permissions import grant_org_admin, holds_org_admin
    from qms_os.services.common import RuleViolation

    h = TA.Harness(engine)
    admin = h.bootstrap()
    md = h.onboard(admin, "md")
    grants = {"org_admin": grant_org_admin, "account_admin": AS.grant_account_admin}
    second = "account_admin" if first == "org_admin" else "org_admin"
    maker = h.app.state.sessionmaker
    pids: queue.Queue[int] = queue.Queue()
    outcome: dict[str, str] = {}

    def other() -> None:
        with maker() as s2:
            pids.put(s2.execute(text("SELECT pg_backend_pid()")).scalar())
            try:
                grants[second](s2, md.email)
                s2.commit()
                outcome["second"] = "granted"
            except RuleViolation as e:
                s2.rollback()
                outcome["second"] = f"refused: {e}"

    s1 = maker()
    try:
        grants[first](s1, md.email)                         # holds md's person row lock, not yet committed
        s1.flush()
        t = threading.Thread(target=other)
        t.start()
        pid = pids.get(timeout=10)
        assert _wait_until_waiting_on_a_lock(engine, pid), "the second grant did not wait for the person's row lock"
        s1.commit()
    finally:
        s1.close()
    t.join(timeout=30)
    assert not t.is_alive()
    assert outcome["second"].startswith("refused") and "R-40" in outcome["second"], outcome
    with h.db() as s:
        u = s.get(User, h.uid("md"))
        is_account_admin, is_org_admin = u.platform_role == AS.ACCOUNT_ADMIN, holds_org_admin(s, u.id)
    assert not (is_account_admin and is_org_admin)          # the invariant
    assert (is_account_admin, is_org_admin) == (first == "account_admin", first == "org_admin")


# ---------- two enrolments for one person never both succeed (R-48, R-49) ----------

def test_concurrent_enrolments_for_one_person_enrol_exactly_one_agent(engine):
    """Deterministic, as above: the first enrolment holds the person's row lock (uncommitted) while the second, in
    another session, is shown to be waiting for it; only then does the first commit. The second must then see the
    first agent and be refused. The partial unique index is the backstop if the lock were missing."""
    import queue

    from qms_os.models import AgentProfile
    from qms_os.services.common import AuditedRefusal
    from qms_os.services.org import enrol_agent

    maker = make_sessionmaker(engine)
    with maker() as s:
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
    pids: queue.Queue[int] = queue.Queue()
    outcome: dict[str, str] = {}

    def other() -> None:
        with maker() as s2:
            pids.put(s2.execute(text("SELECT pg_backend_pid()")).scalar())
            try:
                enrol_agent(s2, s2.get(User, ids["viewer"]), ids["md"], "second", "public")
                s2.commit()
                outcome["second"] = "enrolled"
            except AuditedRefusal as e:
                s2.rollback()
                outcome["second"] = f"refused: {e.reason}"

    s1 = maker()
    try:
        enrol_agent(s1, s1.get(User, ids["viewer"]), ids["md"], "first", "internal")
        s1.flush()
        t = threading.Thread(target=other)
        t.start()
        pid = pids.get(timeout=10)
        assert _wait_until_waiting_on_a_lock(engine, pid), "the second enrolment did not wait for the person's lock"
        s1.commit()
    finally:
        s1.close()
    t.join(timeout=30)
    assert not t.is_alive()
    assert outcome["second"] == "refused: already_enrolled", outcome
    with maker() as s:
        rows = list(s.scalars(select(AgentProfile)))
    assert [(a.person_id, a.label, a.revoked_at) for a in rows] == [(ids["md"], "first", None)]


# ---------- evidence rows are immutable; the test clean-up does not depend on DELETE (R-52) ----------

def test_evidence_rows_refuse_update_and_delete_and_the_truncate_clean_up_still_empties_them(engine):
    """The migration's row trigger refuses UPDATE and DELETE. It does not fire on TRUNCATE, which is how
    pg_support.empty_tables clears the database between tests; a database owner can also drop the table, so the
    triggers are not append-only enforcement (R-52; open item in docs/HANDOFF.md)."""
    from sqlalchemy.exc import DBAPIError

    with make_sessionmaker(engine)() as s:
        owner = s.scalar(select(User.id).limit(1))
    with engine.begin() as c:
        c.execute(text("INSERT INTO evidence_objects (sha256, size, mime, owner_id, classification, synthetic, "
                       "stored_at) VALUES (:h, 1, 'text/plain', :o, 'internal', true, now())"),
                  {"h": "a" * 64, "o": owner})
    for stmt in ("UPDATE evidence_objects SET classification = 'public'", "DELETE FROM evidence_objects"):
        with pytest.raises(DBAPIError, match="immutable"), engine.begin() as c:
            c.execute(text(stmt))
    with engine.connect() as c:
        triggers = set(c.scalars(text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'evidence_objects'::regclass "
                                      "AND NOT tgisinternal")))
        assert triggers == {"evidence_objects_immutable"}
        assert c.scalar(text("SELECT classification FROM evidence_objects")) == "internal"
    PG.empty_tables(engine)
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM evidence_objects")) == 0


# ---------- the audit trail is fixed in the database (slice P1-1, R-184; more in test_audit_trail_fixed.py) ----------

AUDIT_TRIGGERS = {"audit_events_no_change": "O", "audit_events_no_truncate": "O"}         # "O": on


def _audit_triggers(engine) -> dict[str, str]:
    with engine.connect() as c:
        return {n: on.decode() if isinstance(on, bytes) else on for n, on in c.execute(text(
            "SELECT tgname, tgenabled FROM pg_trigger WHERE tgrelid = 'audit_events'::regclass AND NOT tgisinternal"))}


def _audit_rows(c) -> list:
    return c.execute(text("SELECT id, at, actor_id, action, entity, entity_id, detail::text, actor_kind, channel "
                          "FROM audit_events ORDER BY id")).all()


def test_audit_trail_migration_keeps_every_event_and_then_refuses_changes_and_a_downgrade(pg):
    """Migration 7b1f4d9c2e58, up from d94e6a2b7f18, on a database that holds events: they stay exactly as they are,
    a new one can be written, and from then on none is changed, deleted or emptied away."""
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "d94e6a2b7f18")
            conn.execute(text("insert into users (name, email, role, trained_auditor) values ('Fixture', "
                              "'a@fixture-org.example', 'AUDITEE', false)"))
            conn.execute(text("insert into audit_events (at, actor_id, action, entity, entity_id, detail, actor_kind, "
                              "channel) values ('2026-01-02 08:00+00', 1, 'old.first', 'x', 7, '{\"a\": 1}', 'human', "
                              "'web'), ('2026-01-03 08:00+00', null, 'old.second', 'x', null, '{}', null, null)"))
            # before the migration nothing in the database refuses a change
            conn.execute(text("update audit_events set entity = 'y' where id = 2"))
            before = _audit_rows(conn)
        assert len(before) == 2 and _audit_triggers(pg) == {}
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "7b1f4d9c2e58")
            assert _audit_rows(conn) == before
            conn.execute(text("insert into audit_events (at, action, entity, detail) values (now(), 'new', 'x', '{}')"))
        assert _audit_triggers(pg) == AUDIT_TRIGGERS
        for sql in ("update audit_events set action = 'forged' where id = 1", "delete from audit_events where id = 1",
                    "truncate audit_events", "truncate users cascade"):
            with pytest.raises(DBAPIError, match="append-only.*R-184"), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "d94e6a2b7f18")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "7b1f4d9c2e58"
            assert _audit_rows(conn)[:2] == before and len(_audit_rows(conn)) == 3
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_the_clean_up_of_the_tests_leaves_the_audit_triggers_on(engine):
    with engine.begin() as c:
        c.execute(text("insert into audit_events (at, action, entity, detail) values (now(), 't', 'x', '{}')"))
    PG.empty_tables(engine)
    assert _audit_triggers(engine) == AUDIT_TRIGGERS
    with engine.connect() as c:
        assert _audit_rows(c) == []
    with pytest.raises(DBAPIError, match="append-only.*R-184"), engine.begin() as c:
        c.execute(text("truncate audit_events"))


def test_a_clean_up_that_fails_leaves_the_audit_triggers_on_and_the_events_there(engine, monkeypatch):
    """Both failures: the emptying itself, and the step that switches the trigger on again. Meanwhile, inside the
    transaction, only the one trigger is off."""
    with engine.begin() as c:
        c.execute(text("insert into audit_events (at, action, entity, detail) values (now(), 't', 'x', '{}')"))
        before = _audit_rows(c)
    off = text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'audit_events'::regclass AND tgenabled = 'D'")
    for failing in ("TRUNCATE", "ENABLE TRIGGER"):
        reached = []

        def broken(sql, failing=failing, reached=reached):
            if failing not in sql:
                return text(sql)
            reached.append(sql)
            return text("SELECT 1 / count(*) FROM pg_trigger WHERE tgenabled = 'D' AND "
                        "tgname <> 'audit_events_no_truncate'")          # fails only if no other trigger is off
        monkeypatch.setattr(PG, "text", broken)
        with pytest.raises(DBAPIError, match="division by zero"):
            PG.empty_tables(engine)
        assert len(reached) == 1
        assert _audit_triggers(engine) == AUDIT_TRIGGERS
        with engine.connect() as c:
            assert c.scalars(off).all() == [] and _audit_rows(c) == before


# ---------- two approvals of one workflow version never both succeed (R-58, R-59) ----------

def test_concurrent_approvals_of_one_workflow_version_baseline_it_exactly_once(engine):
    """Deterministic, as above: the first approval holds the version's row lock (uncommitted) while the second, by
    the other qualified approver in another session, is shown to be waiting for it; only then does the first commit.
    The second must then see a baselined version and be refused."""
    import queue
    from datetime import date

    from workflow_support import GRAPH

    from qms_os.models import Department, WorkflowApproval, WorkflowTemplateVersion
    from qms_os.workflow import service as W
    from qms_os.workflow.service import Conflict

    maker = make_sessionmaker(engine)
    with maker() as s:
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        qa = s.scalar(select(Department.id).where(Department.code == "qa"))
        author = s.get(User, ids["eng_head"])
        g = W.create_guideline(s, author, "Synthetic process", qa, list(GRAPH["references"]))
        t = W.create_template(s, author, g.id, "Synthetic template")
        v = W.create_version(s, author, t.id, "Synthetic template", GRAPH)
        W.submit_version(s, author, v.id)
        s.commit()
        vid, digest = v.id, v.digest
    pids: queue.Queue[int] = queue.Queue()
    outcome: dict[str, str] = {}

    def other() -> None:
        with maker() as s2:
            pids.put(s2.execute(text("SELECT pg_backend_pid()")).scalar())
            try:
                W.approve_version(s2, s2.get(User, ids["qa_head"]), vid, digest=digest,
                                  effective_date=date(2026, 1, 2), today=date(2026, 1, 2))
                s2.commit()
                outcome["second"] = "approved"
            except Conflict as e:
                s2.rollback()
                outcome["second"] = f"refused: {e}"

    s1 = maker()
    try:
        W.approve_version(s1, s1.get(User, ids["ma"]), vid, digest=digest, effective_date=date(2026, 1, 2),
                          today=date(2026, 1, 2))
        s1.flush()
        t2 = threading.Thread(target=other)
        t2.start()
        pid = pids.get(timeout=10)
        assert _wait_until_waiting_on_a_lock(engine, pid), "the second approval did not wait for the version's lock"
        s1.commit()
    finally:
        s1.close()
    t2.join(timeout=30)
    assert not t2.is_alive()
    assert outcome["second"].startswith("refused") and "baselined" in outcome["second"], outcome
    with maker() as s:
        assert s.get(WorkflowTemplateVersion, vid).status == "baselined"
        assert [a.decided_by_id for a in s.scalars(select(WorkflowApproval))] == [ids["ma"]]


# ---------- approval of technical connections (MVP-4 slices 13 and 14a; R-153, R-160): one action after the other ----

def _connections(engine, monkeypatch, *, proposed: bool = True):
    """The people and the structure of ``connection_support`` with version 1 in use and, unless ``proposed`` is False,
    version 2 waiting for ``hr_head``, whose deputy is ``eng_head``: ``(clock, sessionmaker, ids, positions,
    digests)``."""
    import connection_support as TC

    from qms_os.connectors import service as CS
    from qms_os.models import OrgPosition, OrgPositionDeputy

    clock, maker = TC.set_clock(monkeypatch), make_sessionmaker(engine)
    with maker() as s:
        TC.set_up(s)
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        places = {p.title.split()[-1].lower(): p.id for p in s.scalars(select(OrgPosition))}
        s.add(OrgPositionDeputy(position_id=places["c"], person_id=ids[TC.OTHER], starts_at=TC.START,
                                ends_at=TC.START + timedelta(days=60)))
        s.info["actor_kind"] = "human"
        it, chief, digests = s.get(User, ids[TC.IT]), s.get(User, ids[TC.CHIEF]), []
        for n in range(2 if proposed else 1):
            digests.append(CS.propose(s, it, "mail", position_id=places["i"], expected_version=n,
                                      configuration=TC.CONFIG).digest)
            if n == 0:
                CS.approve(s, chief, "mail", 1, digest=digests[0])
                CS.activate(s, it, "mail", 1, digest=digests[0])
        s.commit()
    return clock, maker, ids, places, digests


def _connector_race(engine, maker, first, second, before_commit=lambda: None) -> str:
    """``first`` acts and holds its locks (uncommitted) while ``second``, in another session, is shown to be waiting
    for them; then the first commits. Returns what became of the second: ``done`` or why it was refused."""
    import queue

    from qms_os.services.common import ServiceError

    pids: queue.Queue[int] = queue.Queue()
    outcome: dict[str, str] = {}

    def other() -> None:
        with maker() as s2:
            s2.info["actor_kind"] = "human"
            pids.put(s2.execute(text("SELECT pg_backend_pid()")).scalar())
            try:
                second(s2)
                s2.commit()
                outcome["second"] = "done"
            except ServiceError as e:
                s2.rollback()
                outcome["second"] = getattr(e, "reason", None) or type(e).__name__

    s1 = maker()
    s1.info["actor_kind"] = "human"
    try:
        first(s1)
        s1.flush()
        t2 = threading.Thread(target=other)
        t2.start()
        pid = pids.get(timeout=10)
        assert _wait_until_waiting_on_a_lock(engine, pid), "the second action did not wait for the first one's lock"
        before_commit()
        s1.commit()
    finally:
        s1.close()
    t2.join(timeout=30)
    assert not t2.is_alive()
    return outcome["second"]


def _connector_statuses(maker) -> list[tuple]:
    from qms_os.models import ConnectorVersion

    with maker() as s:
        return [(v.version, v.status, v.approved_by_id) for v in s.scalars(select(ConnectorVersion)
                                                                           .order_by(ConnectorVersion.version))]


def _stands(maker) -> list[str]:
    """How each version stands now."""
    from qms_os.connectors import authority as CA
    from qms_os.connectors import service as CS

    with maker() as s:
        org = CA.Org(s)
        return [CA.evaluate(s, org, v, CA.utcnow()).state for v in CS.versions(s, "mail")]


def _decides(ids, digests, who: str, what: str = "approve", version: int = 2):
    """One decision of ``who`` on a version, in a session that has already read the versions as they were."""
    from qms_os.connectors import service as CS

    more = {"reason": "Not now (fixture)"} if what == "reject" else {}

    def act(s):
        assert CS.versions(s, "mail")
        getattr(CS, what)(s, s.get(User, ids[who]), "mail", version, digest=digests[version - 1], **more)
    return act


def _switches(engine, ids, who: str, off: bool = True):
    """The account of ``who`` is disabled or enabled by another account admin."""
    from qms_os.auth import service as AS

    ctx = AS.AuthContext(box=None)
    return lambda s: AS.set_disabled(s, ctx, s.get(User, ids["qa_head"]), ids[who], off)


def test_a_holder_and_a_deputy_who_approve_at_the_same_moment_leave_one_approval(engine, monkeypatch):
    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    second = _connector_race(engine, maker, _decides(ids, digests, "eng_head"), _decides(ids, digests, "hr_head"))
    assert second == "wrong_state"
    assert _connector_statuses(maker) == [(1, "superseded", ids["hr_head"]), (2, "approved", ids["eng_head"])]


@pytest.mark.parametrize("first, second, status", [("approve", "reject", "approved"),
                                                   ("reject", "approve", "rejected")])
def test_an_approval_and_a_rejection_at_the_same_moment_leave_the_first(engine, monkeypatch, first, second, status):
    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    assert _connector_race(engine, maker, _decides(ids, digests, "eng_head", first),
                           _decides(ids, digests, "hr_head", second)) == "wrong_state"
    assert _connector_statuses(maker)[1][1] == status


def test_an_approval_waiting_for_a_new_proposal_is_refused(engine, monkeypatch):
    """The proposal it was for has been replaced by the time it gets the lock."""
    import connection_support as TC

    from qms_os.connectors import service as CS

    _, maker, ids, places, digests = _connections(engine, monkeypatch)
    second = _connector_race(
        engine, maker, lambda s: CS.propose(s, s.get(User, ids["it_head"]), "mail", position_id=places["i"],
                                            expected_version=2, configuration=TC.CONFIG),
        _decides(ids, digests, "hr_head"))
    assert second == "wrong_state"
    assert [x[1] for x in _connector_statuses(maker)] == ["approved", "superseded", "proposed"]


def test_a_concurrent_approval_and_revocation_leave_only_the_new_approval(engine, monkeypatch):
    from qms_os.connectors import service as CS

    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    second = _connector_race(engine, maker, _decides(ids, digests, "hr_head"),
                             lambda s: CS.revoke(s, s.get(User, ids["it_head"]), "mail", 1))
    assert second == "wrong_state"                      # version 1 was superseded while the revocation waited
    assert [x[1] for x in _connector_statuses(maker)] == ["superseded", "approved"]


def test_two_proposals_at_the_same_moment_give_one(engine, monkeypatch):
    import connection_support as TC

    from qms_os.connectors import service as CS
    from qms_os.models import ConnectorApprovalStep, ConnectorVersion

    _, maker, ids, places, _ = _connections(engine, monkeypatch, proposed=False)
    with maker() as s:
        s.execute(delete(ConnectorApprovalStep))
        s.execute(delete(ConnectorVersion))
        s.commit()

    def propose(s):
        CS.propose(s, s.get(User, ids["it_head"]), "mail", position_id=places["i"], expected_version=0,
                   configuration=TC.CONFIG)
    assert _connector_race(engine, maker, propose, propose) == "stale_version"
    assert _connector_statuses(maker) == [(1, "proposed", None)]


def test_an_approval_that_waits_past_the_limit_is_refused(engine, monkeypatch):
    """The time that counts is the time at which it gets the lock, not the time at which it was sent."""
    from qms_os.structure import service as ST

    clock, maker, ids, _, digests = _connections(engine, monkeypatch)

    def later():
        clock.at += timedelta(days=3)
    second = _connector_race(engine, maker, ST.lock, _decides(ids, digests, "hr_head"), before_commit=later)
    assert second == "not_your_turn"
    assert _connector_statuses(maker)[1][1:] == ("proposed", None) and _stands(maker) == ["active", "proposed"]


def test_an_activation_that_waits_past_the_limit_is_refused(engine, monkeypatch):
    from qms_os.structure import service as ST

    clock, maker, ids, _, digests = _connections(engine, monkeypatch)
    with maker() as s:
        s.info["actor_kind"] = "human"
        _decides(ids, digests, "hr_head")(s)
        s.commit()

    def later():
        clock.at += timedelta(days=7)
    assert _connector_race(engine, maker, ST.lock, _decides(ids, digests, "it_head", "activate"),
                           before_commit=later) == "lapsed"


@pytest.mark.parametrize("loses, refusal, stands", [
    ("eng_head", "not_your_turn", "proposed"),          # the deputy who decides: the holder still has the turn
    ("it_head", "void", "void")])                       # the proposer
def test_an_approval_that_waits_for_a_disabled_account_is_refused(engine, monkeypatch, loses, refusal, stands):
    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    second = _connector_race(engine, maker, _switches(engine, ids, loses), _decides(ids, digests, "eng_head"))
    assert (second, _stands(maker)) == (refusal, ["active", stands])


def test_an_account_disabled_during_an_approval_pauses_what_it_approved(engine, monkeypatch):
    """The other order: the approval is first, and the change of the account sees it although it began before."""
    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    assert _connector_race(engine, maker, _decides(ids, digests, "eng_head"),
                           _switches(engine, ids, "eng_head")) == "done"
    assert _stands(maker) == ["superseded", "paused"]
    with maker() as s:
        assert s.scalars(text("select reason from connector_pauses")).all() == ["account_inactive"]


@pytest.mark.parametrize("change_first", [True, False])
def test_a_change_of_the_structure_and_an_approval_come_one_after_the_other(engine, monkeypatch, change_first):
    """The position loses its power to approve while somebody approves for it."""
    from qms_os.models import OrgPositionPower
    from qms_os.structure import service as ST

    _, maker, ids, places, digests = _connections(engine, monkeypatch)
    with maker() as s:
        power = s.scalar(select(OrgPositionPower.id).where(OrgPositionPower.position_id == places["c"]))

    def end(s):
        ST.end_now(s, s.get(User, ids["viewer"]), "power", power)
    approve = _decides(ids, digests, "hr_head")
    if change_first:
        assert _connector_race(engine, maker, end, approve) == "not_your_turn"
        assert _stands(maker) == ["paused", "proposed"]
    else:
        assert _connector_race(engine, maker, approve, end) == "done"
        assert _stands(maker) == ["superseded", "paused"]


def test_a_resumption_and_a_revocation_at_the_same_moment(engine, monkeypatch):
    from qms_os.connectors import service as CS

    _, maker, ids, _, digests = _connections(engine, monkeypatch, proposed=False)
    for off in (True, False):
        with maker() as s:
            _switches(engine, ids, "hr_head", off)(s)
            s.commit()
    assert _stands(maker) == ["paused"]
    second = _connector_race(engine, maker, lambda s: CS.revoke(s, s.get(User, ids["it_head"]), "mail", 1),
                             _decides(ids, digests, "hr_head", "resume", 1))
    assert (second, _stands(maker)) == ("wrong_state", ["revoked"])


def test_every_change_of_a_right_locks_the_ended_versions_too(engine, monkeypatch):
    """Else a connector action, which locks them all, and a change of an account could each wait for the other."""
    from qms_os.connectors import authority as CA
    from qms_os.connectors import service as CS
    from qms_os.models import ConnectorVersion

    _, maker, ids, _, _ = _connections(engine, monkeypatch)
    with maker() as s:
        s.info["actor_kind"] = "human"
        CS.revoke(s, s.get(User, ids["it_head"]), "mail", 1)
        s.commit()
    with maker() as one, maker() as two:
        assert CA.settle(one) == 1                               # only version 2 is still open
        assert list(two.scalars(select(ConnectorVersion.id).with_for_update(skip_locked=True))) == []


def test_accounts_and_decisions_from_every_side_never_block_each_other(engine, monkeypatch):
    """Lock order: structure, person, sign-in account, connector versions last. Many changes at once, none is stopped by
    the database, and nothing is approved twice."""
    from concurrent.futures import ThreadPoolExecutor

    from qms_os.auth import service as AS
    from qms_os.connectors import service as CS
    from qms_os.services.common import ServiceError
    from qms_os.structure import operator as OP

    _, maker, ids, _, digests = _connections(engine, monkeypatch)
    jobs = [_switches(engine, ids, who, off) for who in ("eng_head", "md", "hr_head") for off in (True, False)]
    jobs += [_decides(ids, digests, who) for who in ("hr_head", "eng_head", "md")]
    jobs += [lambda s: CS.revoke(s, s.get(User, ids["it_head"]), "mail", 1),
             lambda s: OP.set_role(s, "eng_auditor@fixture-org.example", "MD"),
             lambda s: OP.set_approval_power(s, False), lambda s: AS.revoke_account_admin(
                 s, "it_head@fixture-org.example")]

    def run(job) -> str:
        with maker() as s:
            s.info["actor_kind"] = "human"
            try:
                job(s)
                s.commit()
                return "done"
            except ServiceError as e:
                s.rollback()
                return type(e).__name__                  # anything else, a deadlock above all, fails the test
    for _ in range(4):
        with ThreadPoolExecutor(8) as pool:
            assert set(pool.map(run, jobs)) <= {"done", "AuditedRefusal", "RuleViolation", "NotFound", "Forbidden",
                                                "Conflict"}
    assert sum(x[1] == "approved" for x in _connector_statuses(maker)) <= 1


# ---------- a page of mail and a change of the approval it stands on (MVP-4 slice 14b; R-161) ----------

def test_the_approval_a_page_stands_on_does_not_change_before_the_page_is_committed(request, engine, monkeypatch):
    """The page holds the approval when it commits; a revocation waits for it and then counts for the next page."""
    import queue

    from sqlalchemy import func

    from qms_os.connectors import gate
    from qms_os.connectors import service as CS
    from qms_os.models import MailSyncMessage

    box = request.getfixturevalue("ready")
    pids: queue.Queue[int] = queue.Queue()
    refusal, threads, stored = gate.refusal, [], []

    def revoke() -> None:
        with box.ms.session() as s:
            s.info["actor_kind"] = "human"
            pids.put(s.execute(text("SELECT pg_backend_pid()")).scalar())
            CS.revoke(s, s.get(User, box.ms.users["it_head"]), "mail", 1)
            stored.append(s.scalar(select(func.count()).select_from(MailSyncMessage)))
            s.commit()

    def held(*a, hold=False, **k):
        if threads:                                          # page 1 is committed: let the revocation finish first
            threads[0].join(timeout=30)
        answer = refusal(*a, hold=hold, **k)
        if hold and not threads:
            threads.append(threading.Thread(target=revoke))
            threads[0].start()
            assert _wait_until_waiting_on_a_lock(engine, pids.get(timeout=10)), "the revocation did not wait"
        return answer
    monkeypatch.setattr(gate, "refusal", held)
    box.paged(1)
    box.sync(box.sid, 503)                                   # page 1 is kept, and page 2 is never asked for
    threads[0].join(timeout=30)
    assert not threads[0].is_alive() and stored == [1]
    assert (box.reason(), len(box.records()), len(box.fake.fetched())) == (gate.NOT_IN_USE, 1, 1)


@pytest.mark.parametrize("ends", ["commit", "rollback"])
def test_a_page_never_waits_for_a_change_of_the_approval_and_is_not_kept(request, ends):
    """The page may hold locks the change needs, so it gives way: 409, nothing kept, and the next sync decides."""
    from qms_os.connectors import service as CS

    box = request.getfixturevalue("ready")
    other = box.ms.session()
    other.info["actor_kind"] = "human"
    fetch = box.provider.fetch

    def while_somebody_revokes(*a):
        if not other.in_transaction():
            CS.revoke(other, other.get(User, box.ms.users["it_head"]), "mail", 1)
            other.flush()
        return fetch(*a)
    box.provider.fetch = while_somebody_revokes
    try:
        answers: list = []
        page = threading.Thread(target=lambda: answers.append(box.ms.sync(box.sid)))
        page.start()
        page.join(timeout=20)
        waited = page.is_alive()
        if waited:
            other.rollback()                                     # let it go on, so that the test ends
            page.join(timeout=30)
        assert not waited, "the page waited for the change of the approval"
        assert answers[0].status_code == 409 and "being changed" in answers[0].json()["detail"]
        assert box.records() == {}
        getattr(other, ends)()
    finally:
        other.close()
    box.provider.fetch = fetch
    box.sync(box.sid, 503 if ends == "commit" else 200)
    assert len(box.records()) == (0 if ends == "commit" else 2)


# ---------- two decisions on one case migration never both apply (R-61) ----------

def test_concurrent_decisions_on_one_case_migration_apply_exactly_one(engine):
    """Deterministic, as above: an approval holds the case's row lock (uncommitted) while a rejection of the same
    request, in another session, is shown to be waiting for it; only then does the approval commit. The rejection
    must then see a decided request and be refused, and the trace holds one decision."""
    import queue
    from datetime import date

    from workflow_support import GRAPH

    from qms_os.models import Department, WorkflowCase, WorkflowCaseMigration
    from qms_os.workflow import cases as C
    from qms_os.workflow import service as W
    from qms_os.workflow.service import Conflict

    day = date(2026, 1, 2)
    maker = make_sessionmaker(engine)
    with maker() as s:
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        qa = s.scalar(select(Department.id).where(Department.code == "qa"))
        author, ma = s.get(User, ids["eng_head"]), s.get(User, ids["ma"])
        g = W.create_guideline(s, author, "Synthetic process", qa, list(GRAPH["references"]))
        t = W.create_template(s, author, g.id, "Synthetic template")
        versions = []
        for _ in range(2):
            v = W.create_version(s, author, t.id, "Synthetic template", GRAPH)
            W.submit_version(s, author, v.id)
            W.approve_version(s, ma, v.id, digest=v.digest, effective_date=day, today=day)
            versions.append(v.id)
            if len(versions) == 1:
                case = C.start_case(s, ma, t.id, "Synthetic case", day, None, day)
        m = C.request_migration(s, ma, case.id, versions[1], "Adopt the newer version", day)
        s.commit()
        case_id, mid = case.id, m.id
    pids: queue.Queue[int] = queue.Queue()
    outcome: dict[str, str] = {}

    def other() -> None:
        with maker() as s2:
            pids.put(s2.execute(text("SELECT pg_backend_pid()")).scalar())
            try:
                C.reject_migration(s2, s2.get(User, ids["qa_head"]), case_id, mid, "Not now")
                s2.commit()
                outcome["second"] = "rejected"
            except Conflict as e:
                s2.rollback()
                outcome["second"] = f"refused: {e}"

    s1 = maker()
    try:
        C.approve_migration(s1, s1.get(User, ids["qa_head"]), case_id, mid, day)
        s1.flush()
        t2 = threading.Thread(target=other)
        t2.start()
        pid = pids.get(timeout=10)
        assert _wait_until_waiting_on_a_lock(engine, pid), "the rejection did not wait for the case's lock"
        s1.commit()
    finally:
        s1.close()
    t2.join(timeout=30)
    assert not t2.is_alive()
    assert outcome["second"].startswith("refused") and "approved" in outcome["second"], outcome
    with maker() as s:
        assert s.get(WorkflowCase, case_id).version_id == versions[1]
        assert [m.decision for m in s.scalars(select(WorkflowCaseMigration))] == ["approved"]


# ---------- super admin scripts are read-only on PostgreSQL too (R-46) ----------

def test_superadmin_session_cannot_write_on_postgres(engine):
    from sqlalchemy.exc import InternalError

    from qms_superadmin import access_segregation, review_org
    from qms_superadmin.readonly import read_only_session

    env = {"QMS_MODE": "test", "QMS_DATABASE_URL": URL}
    with read_only_session(env) as (s, _):
        assert "findings: 0" in review_org.review(s) and "findings: 0" in access_segregation.review(s)
        with pytest.raises(InternalError, match="read-only transaction"):
            s.execute(text("UPDATE departments SET name = 'changed'"))


# ---------- link-code slice: verification code, two-admin invitations, single-admin exception ----------

def _two_admin_records(h):
    """The bootstrap admin plus a second account admin (md, granted by the operator CLI), both signed in."""
    from qms_os.auth import cli
    first = h.bootstrap()
    second = h.onboard(first, "md")
    assert cli.run_grant(h.app.state.sessionmaker, second.email, read_line=lambda _: second.email,
                         write=lambda _: None) == 0
    second.login()
    first.login()
    return first, second


def test_parallel_wrong_link_codes_count_exactly_and_void_the_link(engine):
    """Eight wrong codes at once: exactly five are counted and the link is void; the rest find it void."""
    h = TA.Harness(engine)
    first, second = _two_admin_records(h)
    req = first.post(f"/api/v1/admin/accounts/{h.uid('qa_head')}/invite").json()
    token = second.post(f"/api/v1/admin/account-actions/{req['id']}/approve").json()["link_token"]
    clients = [h.client() for _ in range(8)]
    results = _together(8, lambda i: clients[i].post("/api/v1/auth/setup", json={
        "token": token, "verification_code": "22222-22222", "password": TA.GOOD}).status_code)
    assert results == [401] * 8
    with h.db() as s:
        action = s.get(AccountAction, req["id"])
        rejected = s.scalars(select(AuditEvent).where(AuditEvent.action == "auth.link.code_rejected")).all()
    assert (action.status, action.code_attempts, len(rejected)) == ("void", 5, 5)


def test_two_concurrent_approvals_of_one_invitation_approve_exactly_once(engine):
    from qms_os.auth import cli
    h = TA.Harness(engine)
    first, second = _two_admin_records(h)
    third = h.onboard(first, "hr_head", approver=second)
    assert cli.run_grant(h.app.state.sessionmaker, third.email, read_line=lambda _: third.email,
                         write=lambda _: None) == 0
    first.login()
    req = first.post(f"/api/v1/admin/accounts/{h.uid('qa_head')}/invite").json()
    approvers = [second, third]
    for a in approvers:
        a.login()
    results = _together(2, lambda i: approvers[i].post(f"/api/v1/admin/account-actions/{req['id']}/approve"))
    assert sorted(r.status_code for r in results) == [200, 422]
    with h.db() as s:
        approved = s.scalars(select(AuditEvent).where(AuditEvent.action == "auth.invite.approved",
                                                      AuditEvent.entity_id == h.uid("qa_head"))).all()
    assert len(approved) == 1


def test_disable_racing_an_invitation_never_gives_a_single_admin_invitation(engine, monkeypatch):
    """With two account-admin records, one admin invites while (in another session) disabling the other admin. The
    invitation counts admin records (disabled ones included), so whichever finishes first it is either a two-admin
    request or held (409) - never a single-admin invitation. A 0.3 s pause before counting lets the disable commit
    first, which is when counting only *active* admins would wrongly reopen the exception."""
    h = TA.Harness(engine)
    first, second = _two_admin_records(h)
    other_session = TA.Person(h, first.email, first.password, first.secret)
    assert other_session.login().status_code == 200
    count = AS._lock_admin_records

    def slow_count(s):
        time.sleep(0.3)
        return count(s)
    monkeypatch.setattr(AS, "_lock_admin_records", slow_count)

    def act(i):
        if i == 0:
            return first.post(f"/api/v1/admin/accounts/{h.uid('qa_head')}/invite")
        return other_session.post(f"/api/v1/admin/accounts/{h.uid('md')}/disable")
    invite, disable = _together(2, act)
    assert disable.status_code == 200
    assert invite.status_code in (200, 409)
    if invite.status_code == 200:
        assert invite.json()["split_knowledge"] is True and "link_token" not in invite.json()
    with h.db() as s:
        single = s.scalars(select(AccountAction).where(AccountAction.target_user_id == h.uid("qa_head"),
                                                       AccountAction.split_knowledge.is_(False))).all()
        flagged = s.scalars(select(AuditEvent).where(AuditEvent.action == "auth.invite.single_admin",
                                                     AuditEvent.entity_id == h.uid("qa_head"))).all()
    assert single == [] and flagged == []


def test_egress_log_commits_independently_of_the_callers_transaction(engine):
    """The caller writes first and then rolls back: its write is gone, the gateway's log rows stay (committed in
    their own transaction, not through the caller's)."""
    from test_providers import CANARY, CTX, allow, gateway, log_rows

    from qms_os.models import Notification
    from qms_os.providers.gateway import ProviderRefused

    allow(engine, "sim-local", "gemma4:12b")
    gw = gateway(engine)
    caller = make_sessionmaker(engine)()
    caller.add(Notification(kind="t", to="x", subject="caller write", body=""))
    caller.flush()                                                      # uncommitted write held by the caller
    gw.call(provider_id="sim-local", model="gemma4:12b", data_class="public", prompt=CANARY, ctx=CTX)
    with pytest.raises(ProviderRefused):
        gw.call(provider_id="sim-local", model="not-listed", data_class="public", prompt=CANARY, ctx=CTX)
    assert [x.outcome for x in log_rows(engine)] == ["dispatched", "completed", "refused"]   # visible before
    caller.rollback()
    caller.close()
    assert [x.outcome for x in log_rows(engine)] == ["dispatched", "completed", "refused"]
    with make_sessionmaker(engine)() as s:
        assert s.scalar(select(Notification).where(Notification.subject == "caller write")) is None


# Controlled documents (MVP-2 slices 1 and 2): approval, supersession, obsoletion and the triggers, on PostgreSQL.
from test_documents import (  # noqa: E402,F401
    dx,
    test_a_denied_read_leaks_no_title_count_or_existence,
    test_a_failure_after_superseding_leaves_both_revisions_unchanged,
    test_a_stale_digest_is_refused_and_audited,
    test_obsoletion_needs_a_different_qualified_approver,
    test_self_approval_is_refused_and_audited,
    test_superseding_approves_the_new_revision_and_supersedes_the_old_atomically,
    test_triggers_refuse_changes_to_approved_records,
)

DOCUMENT_TRIGGERS = {"document_frozen", "documents_no_delete", "document_revision_frozen",
                     "document_revisions_no_delete", "document_revision_approvals_immutable",
                     "document_obsoletions_decided", "document_obsoletions_no_delete"}


def test_documents_migration_upgrades_additively_and_refuses_downgrade(pg):
    """Migration b7d41e9a2c63 (R-85, R-86, R-93), up from its parent f06d2c9357ad: the five tables, their CHECK
    constraints and the triggers appear; bad values and edits to an approved revision are refused; the downgrade
    raises and changes nothing (D-14: no destructive downgrade). The module's schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    def state(conn) -> tuple[set[str], set[str], set[str]]:
        tables = set(conn.scalars(text("select tablename from pg_tables where schemaname = 'public' "
                                       "and tablename like 'document%'")))
        checks = set(conn.scalars(text("select conname from pg_constraint where conname like 'ck_document%'")))
        triggers = set(conn.scalars(text("select tgname from pg_trigger where not tgisinternal "
                                         "and tgname like 'document%'")))
        return tables, checks, triggers

    tables = {"documents", "document_revisions", "document_revision_approvals", "document_grants",
              "document_obsoletions"}
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "f06d2c9357ad")
            assert state(conn) == (set(), set(), set())
            command.upgrade(PG.alembic_config(conn), "b7d41e9a2c63")
            found_tables, checks, triggers = state(conn)
            assert found_tables == tables and triggers == DOCUMENT_TRIGGERS
            assert {"ck_documents_classification", "ck_documents_status", "ck_document_revisions_status",
                    "ck_document_revisions_classification", "ck_document_revisions_expiry",
                    "ck_document_revisions_evidence_sha256", "ck_document_grants_role",
                    "ck_document_grants_max_classification"} <= checks
            dept = conn.scalar(text("insert into departments (code, name) values ('syn', 'Synthetic (fixture)') "
                                    "returning id"))
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            doc = conn.scalar(text("insert into documents (doc_ref, title, owning_department_id, classification, "
                                   "status, created_by_id, created_at) values ('FXD-90', 'Synthetic (fixture)', :d, "
                                   "'internal', 'active', :u, now()) returning id"), {"d": dept, "u": user})
            rev = conn.scalar(text("insert into document_revisions (document_id, revision_label, status, "
                                   "effective_date, classification, evidence_sha256, mime_type, created_by_id, "
                                   "created_at) values (:doc, 'A', 'approved', '2026-01-01', 'internal', :sha, "
                                   "'text/plain', :u, now()) returning id"),
                              {"doc": doc, "u": user, "sha": "a" * 64})
        for sql in ("update documents set classification = 'secret'",
                    "insert into document_grants (role, max_classification, granted_at) values ('MA', 'x', now())",
                    "insert into document_grants (role, max_classification, granted_at) values ('X', 'public', now())",
                    "update document_revisions set expiry_date = '2025-01-01'"):
            with pytest.raises((IntegrityError, DBAPIError)), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(DBAPIError), pg.begin() as conn:            # an approved revision is frozen
            conn.execute(text("update document_revisions set effective_date = '2027-01-01' where id = :r"),
                         {"r": rev})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "f06d2c9357ad")
        with pg.connect() as conn:
            assert state(conn)[0] == tables and state(conn)[2] == DOCUMENT_TRIGGERS
            assert conn.scalar(text("select version_num from alembic_version")) == "b7d41e9a2c63"
            assert conn.scalar(text("select count(*) from document_revisions")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# Ingestion, chunk locators and retrieval (MVP-2 slice 3): the pg-fts adapter (the test oracle, R-83) and the
# reference adapter, on PostgreSQL; this run is the exit evidence for retrieval.
from test_retrieval import (  # noqa: E402,F401
    rx,
    test_a_denied_document_leaks_nothing,
    test_a_hit_outside_the_allowed_set_is_dropped_and_audited,
    test_a_refused_docx_is_refused_before_parsing_and_by_the_evidence_store,
    test_a_superseded_revision_never_appears_in_default_results_on_any_date,
    test_can_read_filters_before_ranking,
    test_chunks_are_immutable,
    test_each_locator_sha256_matches_its_chunk_text_at_its_span,
    test_g16_g17_through_the_adapters,
    test_g16_the_deleted_15_working_days_is_never_indexed_and_g17_the_table_cell_is,
    test_historical_search_is_explicit_and_labelled,
    test_ingesting_the_same_original_twice_gives_identical_chunks,
    test_md_reads_documents_and_a_role_without_a_grant_cannot,
    test_mutation_removing_the_can_read_filter_is_caught,
    test_only_approved_in_effect_revisions_are_retrievable_by_default,
    test_remove_revision_removes_index_entries_only,
)


def test_chunks_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration c4e8a1f05b27 (R-83, R-88, R-94), up from b7d41e9a2c63: an existing evidence row is unchanged, the
    widened ``mime`` accepts DOCX and still refuses other values, the chunk tables, the generated ``search_vector``
    and the triggers appear; the downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "b7d41e9a2c63")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, "
                              "stored_at) values (:h, 1, 'text/plain', :u, 'internal', true, now())"),
                         {"h": "a" * 64, "u": user})
            command.upgrade(PG.alembic_config(conn), "c4e8a1f05b27")
            assert conn.execute(text("select sha256, mime from evidence_objects")).all() == [("a" * 64, "text/plain")]
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, "
                              "stored_at) values (:h, 1, :m, :u, 'internal', true, now())"),
                         {"h": "b" * 64, "m": docx, "u": user})
            assert {t for t in conn.scalars(text("select tgname from pg_trigger where not tgisinternal and tgname "
                                                 "like 'document_%_immutable'"))} >= {
                "document_ingestions_immutable", "document_chunks_immutable"}
            dept = conn.scalar(text("insert into departments (code, name) values ('syn', 'Synthetic (fixture)') "
                                    "returning id"))
            doc = conn.scalar(text("insert into documents (doc_ref, title, owning_department_id, classification, "
                                   "status, created_by_id, created_at) values ('FXD-90', 'Synthetic (fixture)', :d, "
                                   "'internal', 'active', :u, now()) returning id"), {"d": dept, "u": user})
            rev = conn.scalar(text("insert into document_revisions (document_id, revision_label, status, "
                                   "classification, evidence_sha256, mime_type, created_by_id, created_at) values "
                                   "(:d, 'A', 'draft', 'internal', :h, 'text/plain', :u, now()) returning id"),
                              {"d": doc, "h": "a" * 64, "u": user})
            conn.execute(text("insert into document_chunks (revision_id, ingester_version, ordinal, char_start, "
                              "char_end, text, sha256) values (:r, 'ingest/1', 0, 0, 5, 'Gauge', :h)"),
                         {"r": rev, "h": "c" * 64})
            assert conn.scalar(text("select search_vector::text from document_chunks")) == "'gauge':1"
        for sql in ("update evidence_objects set mime = 'text/html' where sha256 = '" + "a" * 64 + "'",):
            with pytest.raises(DBAPIError), pg.begin() as conn:          # the frozen row, and the CHECK
                conn.execute(text(sql))
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, "
                              "stored_at) select :h, 1, 'text/html', id, 'internal', true, now() from users"),
                         {"h": "d" * 64})
        with pytest.raises(DBAPIError), pg.begin() as conn:
            conn.execute(text("update document_chunks set text = 'x'"))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "b7d41e9a2c63")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "c4e8a1f05b27"
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# Cited answers and the golden question set G1 to G17 (MVP-2 slice 4): on PostgreSQL the pg-fts adapter, the test
# oracle (R-83), answers every golden question; this run is the exit evidence for the answer service (R-95).
from test_answers import (  # noqa: E402,F401
    ax,
    http,
    test_answers_cite_only_the_revision_in_effect_on_random_dates,
    test_exact_citations_quote_the_revision_text_at_the_span_with_a_matching_hash,
    test_g2_historical_search_is_labelled_and_opens_with_the_fixed_line,
    test_g16_never_quotes_the_deleted_15_working_days,
    test_g17_cites_the_table_cell,
    test_golden_question,
    test_the_answer_endpoint_answers_g1_with_the_exact_citation,
    test_the_endpoint_no_source_reply_is_byte_identical_for_denied_and_missing,
    test_the_no_source_reply_is_identical_for_denied_expired_obsolete_and_missing,
    test_the_recheck_blocks_draft_superseded_obsolete_expired_future_and_above_ceiling,
    test_the_whole_golden_set_passes_with_the_tuned_selection,
    test_threshold_grid_matches_the_recorded_tuning,
)


def test_agent_channel_events_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration d2a7c4e91f06 (R-90, R-100), up from c4e8a1f05b27: the table and its trigger appear, a row can be
    added and then neither changed nor deleted, (channel, event_id) is unique; the downgrade raises and changes
    nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    insert = text("insert into agent_channel_events (channel, event_id, channel_message_id, session_id, person_id, "
                  "request_sha256, response_id, trace_id, policy_status, integration_mode, response, received_at, "
                  "recorded_at) values ('simulator', 'e-1', 'e-1', 's', :u, :h, 'r', 't', 'answered', 'simulated', "
                  "'{}', now(), now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "c4e8a1f05b27")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            command.upgrade(PG.alembic_config(conn), "d2a7c4e91f06")
            conn.execute(insert, {"u": user, "h": "a" * 64})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(insert, {"u": user, "h": "b" * 64})
        for sql in ("update agent_channel_events set policy_status = 'held'", "delete from agent_channel_events"):
            with pytest.raises(DBAPIError), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(text(str(insert).replace("'simulated'", "'live'").replace("'e-1', 'e-1'", "'e-2', 'e-2'")),
                         {"u": user, "h": "c" * 64})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "c4e8a1f05b27")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "d2a7c4e91f06"
            assert conn.scalar(text("select count(*) from agent_channel_events")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# The chat simulator (MVP-2 slice 6): on PostgreSQL the endpoint and the CLI use pg-fts, the test oracle (R-83);
# with the golden set above, this run is the exit evidence for the simulator and the consistency check.
from test_simulator import (  # noqa: E402,F401
    sim,
    test_a_held_response_through_the_cli,
    test_a_repeated_event_id_returns_the_same_response_with_no_new_audit_event,
    test_a_repeated_event_id_through_the_cli_replays_with_no_new_audit_event,
    test_a_replay_is_refused_when_the_principal_may_no_longer_read_the_source,
    test_a_reused_event_id_from_another_principal_or_request_is_refused_not_replayed,
    test_a_spoken_summary_with_a_number_absent_from_the_written_response_is_held,
    test_an_unknown_or_inactive_principal_is_refused_by_the_cli,
    test_an_unknown_or_inactive_principal_is_refused_by_the_endpoint,
    test_an_unknown_or_inactive_principal_is_refused_by_the_service,
    test_golden_question_through_the_cli,
    test_golden_question_through_the_simulator_endpoint,
    test_the_endpoint_and_the_cli_give_the_answer_service_response,
    test_the_idempotency_record_is_immutable_and_holds_no_question_text,
    test_the_shipped_spoken_templates_pass_for_every_golden_answer,
    test_two_concurrent_sends_of_one_event_id_record_one_response,
)


def test_skill_registry_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration e5b19c3a7d42 (R-92, R-101), up from d2a7c4e91f06: the eight tables and their triggers appear; a skill
    row can be added and then neither changed nor deleted; the downgrade raises and changes nothing. The schema is
    rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError

    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "d2a7c4e91f06")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            command.upgrade(PG.alembic_config(conn), "e5b19c3a7d42")
            tables = set(conn.scalars(text("select tablename from pg_tables where schemaname = 'public'")))
            from qms_os.models import SKILL_TABLES
            assert set(SKILL_TABLES) <= tables
            conn.execute(text("insert into skills (skill_key, title, created_by_id, created_at) values "
                              "('k', 'Fixture skill', :u, now())"), {"u": user})
        for sql in ("update skills set title = 'x'", "delete from skills"):
            with pytest.raises(DBAPIError), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "d2a7c4e91f06")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "e5b19c3a7d42"
            assert conn.scalar(text("select count(*) from skills")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# The skill registry and role profiles (MVP-2 slice 7): the same tests on PostgreSQL, with pg-fts behind the answers.
from test_skills import (  # noqa: E402,F401
    populated,
    sk,
    test_a_new_version_supersedes_the_old_only_when_approved,
    test_a_profile_lists_only_approved_unflagged_skills_no_wider_than_its_ceiling,
    test_a_profile_only_narrows_an_agents_ceiling,
    test_a_role_profile_is_proposed_reviewed_and_approved_with_its_digest,
    test_a_skill_version_with_every_manifest_field_is_proposed_reviewed_and_approved_by_its_process_owner,
    test_an_attached_profile_does_not_change_what_the_agent_is_answered,
    test_no_access_decision_reads_the_skill_or_profile_tables,
    test_obsoleting_the_source_document_flags_the_skill_for_review,
    test_only_the_process_owner_approves_with_a_fresh_step_up_and_the_exact_digest,
    test_skill_registry_rows_refuse_changes_and_deletion_in_the_database,
    test_superseding_the_source_revision_flags_the_skill_for_review_without_changing_it,
    test_the_author_is_refused_as_reviewer_and_as_approver,
    test_the_guard_catches_a_mutation_that_reads_the_registry,
)


def test_voice_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration a7e3c5d29f14 (R-107 A, R-115), up from e5b19c3a7d42: the three voice tables and their triggers
    appear; an evidence row of type audio/ogg is accepted only after it (the replaced CHECK), and another audio type
    still is not; an enrolment row can be added and then neither deleted nor changed except by revoking it; the
    downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    ogg = text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, stored_at) "
               "values (:h, 1, :m, :u, 'confidential', true, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "e5b19c3a7d42")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(ogg, {"h": "a" * 64, "m": "audio/ogg", "u": user})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "a7e3c5d29f14")
            from qms_os.models import VOICE_TABLES
            tables = set(conn.scalars(text("select tablename from pg_tables where schemaname = 'public'")))
            assert set(VOICE_TABLES) <= tables
            conn.execute(ogg, {"h": "a" * 64, "m": "audio/ogg", "u": user})
            conn.execute(text("insert into voice_channel_enrolments (channel, channel_user_id, person_id, "
                              "enrolled_at) values ('simulator-voice', '700001', :u, now())"), {"u": user})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(ogg, {"h": "b" * 64, "m": "audio/mpeg", "u": user})
        for sql in ("delete from voice_channel_enrolments", "update voice_channel_enrolments set person_id = 1 + 0"):
            with pytest.raises(DBAPIError, match="R-115"), pg.begin() as conn:
                conn.execute(text(sql))
        with pg.begin() as conn:
            conn.execute(text("update voice_channel_enrolments set revoked_at = now(), revoke_reason = 'x'"))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "e5b19c3a7d42")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "a7e3c5d29f14"
            assert conn.scalar(text("select count(*) from voice_channel_enrolments")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_mail_originals_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration 9c2e6b4d1a70 (R-126 A, R-141), up from a7e3c5d29f14: an evidence row of type message/rfc822 is
    refused before it and accepted after it (the replaced CHECK); another message type still is not; the downgrade
    raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    row = text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, stored_at) "
               "values (:h, 1, :m, :u, 'confidential', true, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "a7e3c5d29f14")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(row, {"h": "a" * 64, "m": "message/rfc822", "u": user})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "9c2e6b4d1a70")
            conn.execute(row, {"h": "a" * 64, "m": "message/rfc822", "u": user})
            conn.execute(row, {"h": "c" * 64, "m": "audio/ogg", "u": user})
        for mime in ("message/partial", "text/html"):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(row, {"h": "b" * 64, "m": mime, "u": user})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "a7e3c5d29f14")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "9c2e6b4d1a70"
            assert conn.scalar(text("select count(*) from evidence_objects")) == 2
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_mailbox_scope_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration 3d8f1b6c5e27 (R-127 A, R-142), up from 9c2e6b4d1a70: a mailbox scope of the MVP-1 shape survives
    with every new column NULL (never active); two open scopes of one mailbox are refused by the partial unique index
    while a revoked one does not count; a mail original is filed once per mailbox and folder; the downgrade raises
    and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    scope = text("insert into mailbox_scopes (user_id, mailbox_ref, created_at, granted_by_id, revoked_at) "
                 "values (:u, 'a@fixture-org.example', now(), :g, :r)")
    filing = text("insert into mailbox_messages (mailbox_ref, folder, sha256, filed_at) "
                  "values ('a@fixture-org.example', 'Inbox', :h, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "9c2e6b4d1a70")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            conn.execute(text("insert into mailbox_scopes (user_id, mailbox_ref, created_at) "
                              "values (:u, 'a@fixture-org.example', now())"), {"u": user})
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, "
                              "synthetic, stored_at) values (:h, 1, 'message/rfc822', :u, 'internal', true, now())"),
                         {"h": "a" * 64, "u": user})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "3d8f1b6c5e27")
            old = conn.execute(text("select folders, granted_by_id, opted_in_at, opted_out_at, revoked_at, "
                                    "revoked_by_id from mailbox_scopes")).one()
            assert tuple(old) == (None,) * 6
        with pytest.raises(IntegrityError), pg.begin() as conn:     # the MVP-1 row is still open: a second refused
            conn.execute(scope, {"u": user, "g": user, "r": None})
        with pg.begin() as conn:
            conn.execute(text("update mailbox_scopes set revoked_at = now()"))
            conn.execute(scope, {"u": user, "g": user, "r": None})
            conn.execute(scope, {"u": user, "g": user, "r": datetime(2026, 12, 1, tzinfo=UTC)})
            conn.execute(filing, {"h": "a" * 64})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(scope, {"u": user, "g": user, "r": None})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(filing, {"h": "a" * 64})
        with pytest.raises(IntegrityError), pg.begin() as conn:     # only a stored original can be filed
            conn.execute(filing, {"h": "b" * 64})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "9c2e6b4d1a70")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "3d8f1b6c5e27"
            assert conn.scalar(text("select count(*) from mailbox_scopes")) == 3
            assert conn.scalar(text("select count(*) from mailbox_messages")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_mail_sync_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration 5b9e2d7c4a18 (R-128 A, R-143), up from 3d8f1b6c5e27: a mailbox scope and a filed original survive; a
    provider message revision is recorded once per (provider, mailbox, message id, revision); a stored record needs
    its original and filing, a refused one its reason and neither; one cursor per provider and scope; the downgrade
    raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    msg = text("insert into mail_sync_messages (provider_id, mailbox_ref, provider_message_id, revision, folder, "
               "outcome, reason, sha256, mailbox_message_id, batch_id, recorded_at) values ('sim-mail', "
               "'a@fixture-org.example', :m, :r, 'Inbox', :o, :reason, :h, :f, :b, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "3d8f1b6c5e27")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            scope = conn.scalar(text("insert into mailbox_scopes (user_id, mailbox_ref, created_at, granted_by_id, "
                                     "opted_in_at) values (:u, 'a@fixture-org.example', now(), :u, now()) "
                                     "returning id"), {"u": user})
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, "
                              "synthetic, stored_at) values (:h, 1, 'message/rfc822', :u, 'internal', true, now())"),
                         {"h": "a" * 64, "u": user})
            filing = conn.scalar(text("insert into mailbox_messages (mailbox_ref, folder, sha256, filed_at) values "
                                      "('a@fixture-org.example', 'Inbox', :h, now()) returning id"), {"h": "a" * 64})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "5b9e2d7c4a18")
            batch = conn.scalar(text("insert into mail_sync_batches (provider_id, scope_id, started_by_id, kind, "
                                     "cursor_before, cursor_after, seen, stored, already_present, refused, conflicts, "
                                     "out_of_scope, committed_at) values ('sim-mail', :s, :u, 'delta', null, 'c1', "
                                     "2, 1, 0, 1, 0, 0, now()) returning id"), {"s": scope, "u": user})
            conn.execute(msg, {"m": "m1", "r": "r1", "o": "stored", "reason": None, "h": "a" * 64, "f": filing,
                               "b": batch})
            conn.execute(msg, {"m": "m2", "r": "r1", "o": "refused", "reason": "not_synthetic", "h": None, "f": None,
                               "b": batch})
            conn.execute(text("insert into mail_sync_cursors (provider_id, scope_id, cursor, version, updated_at) "
                              "values ('sim-mail', :s, 'c1', 1, now())"), {"s": scope})
        for bad in ({"m": "m1", "r": "r1", "o": "stored", "reason": None, "h": "a" * 64, "f": filing},  # key again
                    {"m": "m3", "r": "r1", "o": "stored", "reason": None, "h": None, "f": None},       # no original
                    {"m": "m3", "r": "r1", "o": "refused", "reason": None, "h": None, "f": None},      # no reason
                    {"m": "m3", "r": "r1", "o": "refused", "reason": "x", "h": "a" * 64, "f": filing},  # both
                    {"m": "m3", "r": "r1", "o": "skipped", "reason": "x", "h": None, "f": None}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(msg, {**bad, "b": batch})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(text("insert into mail_sync_cursors (provider_id, scope_id, cursor, version, updated_at) "
                              "values ('sim-mail', :s, 'c2', 1, now())"), {"s": scope})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(text("insert into mail_sync_batches (provider_id, scope_id, started_by_id, kind, seen, "
                              "stored, already_present, refused, conflicts, out_of_scope, committed_at) values "
                              "('sim-mail', :s, :u, 'push', 0, 0, 0, 0, 0, 0, now())"), {"s": scope, "u": user})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "3d8f1b6c5e27")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "5b9e2d7c4a18"
            assert conn.scalar(text("select count(*) from mail_sync_messages")) == 2
            assert conn.scalar(text("select count(*) from mailbox_scopes")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_mail_proposals_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration 8e3a6c1f4b52 (R-129 A, R-144), up from 5b9e2d7c4a18: a synced message survives; a proposal is
    stored once per (mailbox, original, rules, kind, span); the kind, the status, the span and the decision fields are
    checked by the database; the downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    prop = text("insert into mail_proposals (mailbox_ref, sha256, batch_id, rules, parser, kind, span_start, span_end, "
                "value, status, decided_by_id, decided_at, created_at) values ('a@fixture-org.example', :h, :b, "
                "'mail-facts/1', 'mail-parse/1', :k, :s, :e, 'v', :st, :by, :at, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "5b9e2d7c4a18")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            scope = conn.scalar(text("insert into mailbox_scopes (user_id, mailbox_ref, created_at, granted_by_id, "
                                     "opted_in_at) values (:u, 'a@fixture-org.example', now(), :u, now()) "
                                     "returning id"), {"u": user})
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, "
                              "synthetic, stored_at) values (:h, 1, 'message/rfc822', :u, 'internal', true, now())"),
                         {"h": "a" * 64, "u": user})
            batch = conn.scalar(text("insert into mail_sync_batches (provider_id, scope_id, started_by_id, kind, "
                                     "cursor_before, cursor_after, seen, stored, already_present, refused, conflicts, "
                                     "out_of_scope, committed_at) values ('sim-mail', :s, :u, 'delta', null, 'c1', "
                                     "1, 1, 0, 0, 0, 0, now()) returning id"), {"s": scope, "u": user})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "8e3a6c1f4b52")
            conn.execute(prop, {"h": "a" * 64, "b": batch, "k": "commitment", "s": 0, "e": 10, "st": "proposed",
                                "by": None, "at": None})
            conn.execute(prop, {"h": "a" * 64, "b": batch, "k": "due_date", "s": 3, "e": 9, "st": "accepted",
                                "by": user, "at": datetime.now(UTC)})
        good = {"h": "a" * 64, "b": batch, "k": "owner", "s": 0, "e": 4, "st": "proposed", "by": None, "at": None}
        for bad in ({**good, "k": "commitment", "s": 0, "e": 10},                      # the same fact again
                    {**good, "k": "instruction"},                                     # not a kind
                    {**good, "s": 4, "e": 4},                                         # an empty span
                    {**good, "s": -1},                                                # before the text
                    {**good, "st": "approved"},                                       # not a status
                    {**good, "st": "accepted"},                                       # decided by nobody
                    {**good, "by": user, "at": datetime.now(UTC)}):                            # proposed but decided
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(prop, bad)
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "5b9e2d7c4a18")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "8e3a6c1f4b52"
            assert conn.scalar(text("select count(*) from mail_proposals")) == 2
            assert conn.scalar(text("select count(*) from mail_sync_batches")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_complaints_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration d6f1a9c3e74b (R-135 A, R-146), up from 8e3a6c1f4b52: an existing mail proposal survives; a complaint,
    its evidence link and its first transition are stored; the status, the version, the blocked state, the evidence
    kind and one transition per (item, version) with version = expected version + 1 are checked by the database; the
    downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    complaint = text("insert into complaints (version, status, summary, detail, blocked_from, created_by_id, "
                     "created_at, updated_at) values (:v, :st, 's', 'd', :bf, :u, now(), now()) returning id")
    step = text("insert into work_item_transitions (item_kind, item_id, action, from_status, to_status, "
                "expected_version, version, actor_id, authority, machine, confirmed_digest, payload_json, "
                "payload_digest, result_digest, at) values (:k, :i, :a, :f, 'detected', :ev, :v, :u, :au, "
                "'work-item/1', :cd, '{}', :pd, :rd, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "8e3a6c1f4b52")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "d6f1a9c3e74b")
            cid = conn.scalar(complaint, {"v": 1, "st": "detected", "bf": None, "u": user})
            conn.execute(text("insert into complaint_evidence (complaint_id, kind, ref_id, sha256) values "
                              "(:c, 'channel_event', 1, :h)"), {"c": cid, "h": "a" * 64})
            good = {"k": "complaint", "i": cid, "a": "register", "f": None, "ev": 0, "v": 1, "u": user,
                    "au": "registrant", "cd": None, "pd": "b" * 64, "rd": "c" * 64}
            conn.execute(step, good)
        nxt = {**good, "a": "triage", "f": "detected", "ev": 1, "v": 2, "au": "MA", "cd": "d" * 64}
        for bad in (good,                                                     # version 1 again
                    {**nxt, "v": 3},                                          # not expected + 1
                    {**nxt, "cd": None},                                      # confirmed no digest
                    {**nxt, "a": "register"},                                 # register after the start
                    {**good, "i": cid + 1, "a": "triage"},                    # starts without register or raise
                    {**nxt, "au": "agent"},                                   # no such authority
                    {**nxt, "k": "finding"},
                    {**nxt, "pd": "short"}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(step, bad)
        for v, st, bf in ((1, "overdue", None), (0, "detected", None), (1, "blocked", None),
                          (1, "triaged", "triaged"), (1, "blocked", "closed")):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.scalar(complaint, {"v": v, "st": st, "bf": bf, "u": user})
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(text("insert into complaint_evidence (complaint_id, kind, ref_id, sha256) values "
                              "(:c, 'audit_finding', 2, :h)"), {"c": cid, "h": "a" * 64})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "8e3a6c1f4b52")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "d6f1a9c3e74b"
            assert conn.scalar(text("select count(*) from complaints")) == 1
            assert conn.scalar(text("select count(*) from work_item_transitions")) == 1
            assert conn.scalar(text("select count(*) from complaint_evidence")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)



def test_message_drafts_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration 3a05654afd20 (R-136 A, R-147), up from d6f1a9c3e74b: an existing complaint survives; a draft, its
    first action, its outbox row and a simulated delivery are stored; the status, the decision by the draft's own
    person, one action per (draft, version) with version = expected version + 1, an agent only creating or revising,
    one outbox row per draft and per idempotency key, delivery by the simulated sender only and one simulated delivery
    per key are checked by the database; the downgrade raises and changes nothing. The schema is rebuilt at head
    afterwards."""
    from sqlalchemy.exc import IntegrityError

    draft = text("insert into message_drafts (version, status, sender_id, from_address, recipients, subject, body, "
                 "attachments, decided_by_id, decided_at, created_at, updated_at) values (:v, :st, :u, "
                 "'a@fixture-org.example', '[]', 's', 'b', '[]', :d, :da, now(), now()) returning id")
    act = text("insert into message_draft_actions (draft_id, action, expected_version, version, actor_kind, "
               "person_id, agent_id, confirmed_digest, content_json, digest, at) values (:i, :a, :ev, :v, :k, :u, "
               ":ag, :cd, '{}', :dg, now())")
    outbox = text("insert into outbox (draft_id, draft_version, digest, envelope_json, idempotency_key, "
                  "approved_by_id, status, sender_mode, external_message_id, created_at, delivered_at) values (:i, 1, "
                  ":dg, '{}', :key, :u, :st, :mode, :ext, now(), :at)")
    sent = text("insert into simulated_deliveries (idempotency_key, external_message_id, envelope_digest, "
                "recorded_at) values (:key, 'sim-1', :dg, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "d6f1a9c3e74b")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            other = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture B', "
                                     "'b@fixture-org.example', 'MA', false) returning id"))
            agent = conn.scalar(text("insert into agent_profiles (label, person_id, max_classification, "
                                     "enrolled_at, enrolled_by_id) values ('Fixture agent', :u, 'internal', now(), "
                                     ":u) returning id"), {"u": user})
            conn.execute(text("insert into complaints (version, status, summary, detail, created_by_id, created_at, "
                              "updated_at) values (1, 'detected', 's', 'd', :u, now(), now())"), {"u": user})
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "3a05654afd20")
            did = conn.scalar(draft, {"v": 1, "st": "draft", "u": user, "d": None, "da": None})
            good = {"i": did, "a": "create", "ev": 0, "v": 1, "k": "person", "u": user, "ag": None, "cd": None,
                    "dg": "a" * 64}
            conn.execute(act, good)
            conn.execute(outbox, {"i": did, "dg": "b" * 64, "key": "c" * 64, "u": user, "st": "pending",
                                  "mode": None, "ext": None, "at": None})
            conn.execute(sent, {"key": "c" * 64, "dg": "b" * 64})
        nxt = {**good, "a": "revise", "ev": 1, "v": 2, "cd": "d" * 64}
        for bad in (good,                                                     # version 1 again
                    {**nxt, "v": 3},                                          # not expected + 1
                    {**nxt, "cd": None},                                      # confirmed no digest
                    {**nxt, "a": "create"},                                   # create after the start
                    {**nxt, "a": "send"},                                     # no such action
                    {**nxt, "a": "approve", "k": "agent", "ag": agent},       # an agent approving
                    {**nxt, "k": "person", "ag": agent},
                    {**nxt, "dg": "short"}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(act, bad)
        for v, st, d, da in ((1, "sent", None, None), (0, "draft", None, None), (2, "approved", None, None),
                             (2, "approved", other, "2026-12-01T00:00:00Z"),
                             (1, "draft", user, "2026-12-01T00:00:00Z")):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.scalar(draft, {"v": v, "st": st, "u": user, "d": d, "da": da})
        for row in ({"i": did, "key": "e" * 64},                              # a second row for the draft
                    {"key": "c" * 64},                                        # the same key again
                    {"st": "delivered", "mode": "live", "ext": "x", "at": "2026-12-01T00:00:00Z"},
                    {"st": "delivered"}):
            with pg.begin() as conn:                                          # each on a draft of its own
                fresh = conn.scalar(draft, {"v": 1, "st": "draft", "u": user, "d": None, "da": None})
            values = {"i": fresh, "dg": "b" * 64, "key": "f" * 64, "u": user, "st": "pending", "mode": None,
                      "ext": None, "at": None, **row}
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(outbox, values)
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(sent, {"key": "c" * 64, "dg": "b" * 64})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "d6f1a9c3e74b")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "3a05654afd20"
            assert conn.scalar(text("select count(*) from complaints")) == 1
            assert conn.scalar(text("select count(*) from message_draft_actions")) == 1
            assert conn.scalar(text("select count(*) from outbox")) == 1
            assert conn.scalar(text("select count(*) from simulated_deliveries")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)

def test_memory_banks_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration f45d7584bc7b (R-132 A, R-148), up from 3a05654afd20: an existing draft survives; a memory item, its
    first version and a lesson proposal are stored; the status, kind, classification and source of an item (never a
    mail original), one version per (item, version) with version = expected version + 1, an agent only writing, a
    shared lesson public or internal and decided by someone other than its proposer are checked by the database; the
    downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    item = text("insert into memory_items (bank_id, owner_id, version, status, kind, classification, text, "
                "source_kind, source_ref, created_at, updated_at) values ('b1.local.p1.ma', :u, :v, :st, :k, :c, 'x', "
                ":sk, :sr, now(), now()) returning id")
    ver = text("insert into memory_item_versions (item_id, action, expected_version, version, actor_kind, person_id, "
               "agent_id, lesson_id, confirmed_digest, content_json, digest, at) values (:i, :a, :ev, :v, :k, :u, :ag, "
               "null, :cd, '{}', :dg, now())")
    lesson = text("insert into memory_lesson_proposals (action, item_id, item_digest, text, classification, "
                  "source_kind, source_ref, proposer_kind, proposed_by_id, agent_id, digest, status, decided_by_id, "
                  "decided_at, created_at) values (:a, null, null, 'x', :c, null, null, 'person', :u, null, :dg, "
                  ":st, :d, :da, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "3a05654afd20")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            other = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture B', "
                                     "'b@fixture-org.example', 'MA', false) returning id"))
            agent = conn.scalar(text("insert into agent_profiles (label, person_id, max_classification, "
                                     "enrolled_at, enrolled_by_id) values ('Fixture agent', :u, 'internal', now(), "
                                     ":u) returning id"), {"u": user})
            conn.execute(text("insert into message_drafts (version, status, sender_id, from_address, recipients, "
                              "subject, body, attachments, created_at, updated_at) values (1, 'draft', :u, "
                              "'a@fixture-org.example', '[]', 's', 'b', '[]', now(), now())"), {"u": user})
        ok_item = {"u": user, "v": 1, "st": "active", "k": "preference", "c": "internal", "sk": None, "sr": None}
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "f45d7584bc7b")
            iid = conn.scalar(item, ok_item)
            good = {"i": iid, "a": "write", "ev": 0, "v": 1, "k": "person", "u": user, "ag": None, "cd": None,
                    "dg": "a" * 64}
            conn.execute(ver, good)
            conn.execute(lesson, {"a": "add", "c": "internal", "u": user, "dg": "b" * 64, "st": "proposed",
                                  "d": None, "da": None})
        nxt = {**good, "a": "correct", "ev": 1, "v": 2, "cd": "d" * 64}
        for bad in (good, {**nxt, "v": 3}, {**nxt, "cd": None}, {**nxt, "a": "write"}, {**nxt, "a": "delete"},
                    {**nxt, "k": "agent", "ag": agent}, {**nxt, "k": "person", "ag": agent}, {**nxt, "dg": "short"}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(ver, bad)
        for bad in ({"st": "deleted"}, {"k": "mail"}, {"c": "secret"}, {"v": 0},
                    {"sk": "mail_original", "sr": "a" * 64}, {"sk": "document_revision"}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.scalar(item, {**ok_item, **bad})
        for bad in ({"c": "confidential"}, {"a": "expire"},
                    {"st": "approved", "d": user, "da": "2026-12-01T00:00:00Z"}, {"st": "approved"}):
            values = {"a": "add", "c": "internal", "u": user, "dg": "b" * 64, "st": "proposed", "d": None,
                      "da": None, **bad}
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(lesson, values)
        with pg.begin() as conn:                                              # decided by another person: kept
            conn.execute(lesson, {"a": "add", "c": "public", "u": user, "dg": "c" * 64, "st": "approved",
                                  "d": other, "da": "2026-12-01T00:00:00Z"})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "3a05654afd20")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "f45d7584bc7b"
            assert conn.scalar(text("select count(*) from message_drafts")) == 1
            assert conn.scalar(text("select count(*) from memory_items")) == 1
            assert conn.scalar(text("select count(*) from memory_item_versions")) == 1
            assert conn.scalar(text("select count(*) from memory_lesson_proposals")) == 2
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_vault_notes_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration a91c3e5d7b26 (R-133 A, R-149), up from f45d7584bc7b: an existing revision and memory item survive; one
    note per (vault, revision) is kept; the status, classification, digest and decision of a proposal (never by the
    vault's person) are checked by the database; the downgrade raises and changes nothing. The schema is rebuilt at
    head afterwards."""
    from sqlalchemy.exc import IntegrityError

    note = text("insert into vault_notes (vault_id, agent_id, revision_id, note_sha256, content, exported_at) values "
                "(:v, :a, :r, :h, 'x', now())")
    prop = text("insert into vault_note_proposals (vault_id, agent_id, person_id, revision_id, base_sha256, "
                "edited_sha256, delta, classification, digest, status, decided_by_id, decided_at, created_at) values "
                "('v1.local.a1.ma', :a, :u, :r, :h, :h, '+x', :c, :h, :st, :d, :da, now())")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "f45d7584bc7b")
            user, other = (conn.scalar(text(
                "insert into users (name, email, role, trained_auditor) values (:n, :e, 'MA', false) returning id"),
                {"n": f"Fixture {x}", "e": f"{x}@fixture-org.example"}) for x in "ab")
            agent = conn.scalar(text("insert into agent_profiles (label, person_id, max_classification, "
                                     "enrolled_at, enrolled_by_id) values ('Fixture agent', :u, 'internal', now(), "
                                     ":u) returning id"), {"u": user})
            dept = conn.scalar(text("insert into departments (code, name) values ('fx', 'Fixture') returning id"))
            doc = conn.scalar(text("insert into documents (doc_ref, title, owning_department_id, classification, "
                                   "status, created_by_id, created_at) values ('FXD-90', 'Synthetic (fixture)', :d, "
                                   "'internal', 'active', :u, now()) returning id"), {"d": dept, "u": user})
            conn.execute(text("insert into evidence_objects (sha256, size, mime, owner_id, classification, synthetic, "
                              "stored_at) values (:h, 1, 'text/plain', :u, 'internal', true, now())"),
                         {"h": "a" * 64, "u": user})
            rev = conn.scalar(text("insert into document_revisions (document_id, revision_label, status, "
                                   "effective_date, classification, evidence_sha256, mime_type, created_by_id, "
                                   "created_at) values (:doc, 'A', 'approved', '2026-01-01', 'internal', :sha, "
                                   "'text/plain', :u, now()) returning id"),
                              {"doc": doc, "u": user, "sha": "a" * 64})
            conn.execute(text("insert into memory_items (bank_id, owner_id, version, status, kind, classification, "
                              "text, created_at, updated_at) values ('b1.local.p1.ma', :u, 1, 'active', 'preference', "
                              "'internal', 'x', now(), now())"), {"u": user})
        good = {"v": "v1.local.a1.ma", "a": agent, "r": rev, "h": "a" * 64}
        ok = {"a": agent, "u": user, "r": rev, "h": "b" * 64, "c": "internal", "st": "proposed", "d": None, "da": None}
        at = "2026-12-01T00:00:00Z"
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "a91c3e5d7b26")
            conn.execute(note, good)
            conn.execute(note, {**good, "v": "v1.local.a1.viewer"})                  # another vault: its own note
            conn.execute(prop, ok)
            conn.execute(prop, {**ok, "st": "approved", "d": other, "da": at})
        for bad in (good, {**good, "v": "v1.local.a1.md", "h": "short"}, {**good, "v": "v1.local.a1.md", "r": 999}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(note, bad)
        for bad in ({"st": "applied"}, {"c": "secret"}, {"h": "short"}, {"st": "approved"}, {"d": other, "da": at},
                    {"st": "approved", "d": user, "da": at}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(prop, {**ok, **bad})
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "f45d7584bc7b")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "a91c3e5d7b26"
            for table, n in (("document_revisions", 1), ("memory_items", 1), ("vault_notes", 2),
                             ("vault_note_proposals", 2)):
                assert conn.scalar(text(f"select count(*) from {table}")) == n
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# The request's transaction ends before its response is sent (R-120): the same tests on PostgreSQL.
from test_commit_before_response import (  # noqa: E402,F401
    test_a_refusal_is_committed_and_an_error_rolled_back_before_the_response_starts,
    test_a_write_is_committed_before_its_response_starts,
    test_no_route_or_dependency_takes_get_session_except_through_db_session,
    test_the_ordering_check_tells_the_two_scopes_apart,
)

# The complaint and CAPA journey end to end (MVP-4 slice 11; cases M8 and M9; R-135 A, R-136 A, R-128 A, R-151): the
# DB-backed tests on PostgreSQL.
from test_complaint_journey import (  # noqa: E402,F401
    jx,
    test_a_complaint_without_a_mail_proposal_keeps_its_record,
    test_a_proposal_becomes_at_most_one_complaint_and_a_refusal_changes_nothing,
    test_a_reply_answers_the_mail_of_a_complaint_its_person_can_read,
    test_an_agent_drafts_a_reply_only_for_its_person,
    test_m8_a_complaint_by_mail_goes_from_proposal_to_closure_with_every_step_traced,
    test_m9_the_agents_reply_stays_a_draft_until_its_exact_digest_is_approved_with_step_up,
    test_no_complaint_exists_until_a_person_accepts_a_proposal_into_one,
    test_only_the_mailbox_owner_signed_in_with_a_fresh_step_up_accepts_into_a_complaint,
    test_the_database_keeps_the_links_unique,
    test_the_link_shows_a_draft_to_nobody_and_never_leaves,
    test_the_same_mail_delivered_again_changes_nothing,
    test_the_verifier_is_neither_the_executor_nor_the_approver,
)

# Complaint and CAPA records and transitions (MVP-4 slice 6; R-135 A, R-146): the DB-backed tests on PostgreSQL (every
# transition's record, the stale version and the unique version per item, three different people, closure only after
# independent verification, no agent route, the reads, the evidence links, the CHECK constraints).
from test_complaints import (  # noqa: E402,F401
    cx,
    test_a_complaint_closes_only_when_every_capa_it_raised_is_closed,
    test_a_digest_that_is_not_the_records_is_refused,
    test_a_stale_expected_version_is_refused_and_changes_nothing,
    test_block_and_unblock_return_to_the_state_before,
    test_closure_before_independent_verification_is_refused_from_every_other_state,
    test_each_action_is_taken_only_by_its_authority,
    test_every_transition_records_actor_authority_time_digests_and_versions,
    test_no_agent_or_channel_principal_changes_state_on_any_route,
    test_only_the_people_on_a_record_ma_and_md_read_it,
    test_owner_approver_and_verifier_must_be_three_people_each_refused_as_self,
    test_payload_fields_are_checked_per_action,
    test_registration_needs_evidence_the_registrant_can_read,
    test_rework_after_a_rejection_or_a_failed_verification,
    test_the_audit_modules_corrective_actions_are_untouched,
    test_the_audit_trail_records_each_transition_without_its_text,
    test_the_database_keeps_one_transition_per_version,
    test_the_service_refuses_anyone_but_a_signed_in_person,
    test_the_states_are_section_9s_and_overdue_is_read_not_stored,
)

# The approval of technical connections up the reporting line (MVP-4 slice 14a; R-155, R-156, R-160): the DB-backed
# tests on PostgreSQL. ``now`` is the one of test_structure, imported below: the same clock over the same modules.
from test_connection_approval import (  # noqa: E402,F401
    deputy,
    make,
    nx,
    test_a_change_and_what_it_does_to_the_connector_are_one_transaction,
    test_a_change_of_the_settings_moves_no_running_limit,
    test_a_confirmation_is_the_holders_and_comes_in_time,
    test_a_connector_pauses_when_its_approver_loses_the_right,
    test_a_connector_whose_position_is_vacant_stays_paused_and_a_new_version_is_the_way_out,
    test_a_deputy_keeps_the_turn_when_the_holder_cannot_decide,
    test_a_deputy_who_becomes_the_holder_still_stands_on_the_deputys_term,
    test_a_deputys_approval_pauses_when_the_term_ends,
    test_a_deputys_end_by_hand_pauses_too,
    test_a_gap_between_two_dated_terms_is_found_afterwards,
    test_a_gap_in_the_approvers_dated_terms_pauses_the_connector_whoever_looks,
    test_a_holder_who_never_signed_in_is_passed_over,
    test_a_holding_with_an_end_makes_the_proposal_void_at_that_moment_whoever_looks,
    test_a_late_check_gives_no_extra_time,
    test_a_limit_counts_to_the_very_moment,
    test_a_line_in_which_nobody_can_decide_refuses_the_proposal,
    test_a_new_holder_decides_for_the_position,
    test_a_new_topmost_position_does_not_join_a_running_route,
    test_a_newer_proposal_ends_the_one_that_waits_and_no_approval,
    test_a_pause_before_the_first_use_blocks_the_activation_and_stops_no_limit,
    test_a_paused_connector_can_be_revoked,
    test_a_person_below_the_proposer_does_not_approve_as_a_deputy,
    test_a_person_below_the_proposer_does_not_resume_it,
    test_a_position_that_can_no_longer_decide_is_passed_over_at_once,
    test_a_position_that_gets_the_power_later_does_not_join_the_route,
    test_a_power_or_a_holding_that_lies_in_the_future_gives_no_turn,
    test_a_proposal_is_void_when_its_proposer_loses_the_right,
    test_a_proposal_that_ran_out_unnoticed_is_lapsed_not_superseded,
    test_a_refused_proposal_does_not_end_the_one_that_waits,
    test_a_rejection_is_final_and_does_not_move_up,
    test_a_right_that_comes_back_does_not_give_the_turn_back,
    test_a_right_that_comes_back_does_not_resume_the_connector,
    test_a_short_lockout_does_not_count,
    test_a_step_counts_working_days_on_the_organisations_clock,
    test_a_turn_that_came_while_nobody_could_sign_in_is_passed_over_although_nobody_looked,
    test_a_vacant_position_is_passed_over_at_once,
    test_a_void_proposal_stays_void_when_the_right_comes_back,
    test_a_waiting_proposal_keeps_its_route,
    test_an_account_admin_or_the_holder_of_the_approving_position_revokes,
    test_an_approval_by_a_holder_needs_no_confirmation,
    test_an_approval_is_used_until_the_last_moment_and_then_has_no_limit,
    test_an_approval_not_used_in_time_lapses,
    test_an_approval_of_slice_13_is_history_and_never_usable,
    test_an_approver_moved_below_another_position_of_the_proposer_does_not_approve,
    test_an_approver_reads_exactly_what_they_decide_and_nobody_else_does,
    test_an_approver_who_becomes_quality_manager_is_passed_over_and_pauses_what_they_approved,
    test_an_it_admin_with_the_quality_role_neither_proposes_nor_activates,
    test_an_own_limit_of_a_position_is_used_and_fixed_with_the_route,
    test_ending_the_holding_below_the_proposer_does_not_open_the_way,
    test_every_new_action_needs_a_fresh_step_up_and_a_person,
    test_losing_the_right_to_propose_after_the_approval_changes_nothing,
    test_nobody_above_refuses_the_proposal,
    test_nobody_else_revokes,
    test_only_the_holder_of_a_position_with_the_power_proposes,
    test_only_the_present_holder_resumes_a_paused_connector,
    test_somebody_put_below_the_proposer_afterwards_does_not_approve,
    test_the_bigger_organisation_moves_up_after_the_limit,
    test_the_command_writes_down_what_time_has_decided_and_decides_nothing,
    test_the_database_refuses_a_version_that_does_not_add_up,
    test_the_database_refuses_an_approval_by_the_proposer_and_a_second_open_pause,
    test_the_holder_confirms_a_deputys_approval_before_the_term_ends,
    test_the_last_position_that_becomes_vacant_ends_the_proposal,
    test_the_limit_that_ran_out_before_the_right_was_lost_counts_first,
    test_the_nearest_position_approves_and_an_it_admin_activates,
    test_the_proposer_and_a_person_below_them_do_not_confirm,
    test_the_proposer_does_not_resume_their_own_connector,
    test_the_proposer_never_approves_as_a_deputy,
    test_the_proposer_never_approves_in_a_second_position,
    test_the_proposer_who_becomes_the_topmost_holder_has_lost_the_right_to_propose,
    test_the_quality_manager_does_not_approve_whatever_they_hold,
    test_the_service_refuses_an_actor_who_is_not_a_signed_in_person,
    test_the_smaller_organisation_has_one_step_and_then_lapses,
    test_time_alone_never_approves_anything,
    test_who_activates_and_what,
    test_without_a_structure_nothing_is_proposed,
    test_without_limits_or_a_time_zone_nothing_is_proposed,
)

# The configuration of a live connector and its versions (MVP-4 slices 13 and 14a; R-153, R-160): the DB-backed tests on
# PostgreSQL. The checks of single fields reach no database, so they run on SQLite only.
from test_connectors import (  # noqa: E402,F401
    dcx,
    test_a_changed_configuration_needs_a_new_approval,
    test_a_missing_or_old_step_up_is_refused_with_a_real_sign_in,
    test_a_proposal_names_the_version_it_follows,
    test_a_refused_approval_leaves_the_earlier_one_in_force,
    test_a_stored_configuration_that_no_longer_matches_its_digest_is_never_approved_or_used,
    test_a_wrong_digest_is_refused,
    test_an_approval_does_not_open_the_provider_registry_to_live_adapters,
    test_an_unknown_connector_or_version_is_not_found,
    test_another_person_approves_the_exact_digest,
    test_every_action_needs_a_fresh_step_up,
    test_nothing_opens_a_network_connection,
    test_only_account_admins_may_use_the_admin_routes,
    test_the_configuration_has_exactly_its_fields_and_an_unknown_one_is_not_echoed,
    test_the_database_keeps_two_people_one_approved_version_and_one_row_per_version,
    test_the_digest_covers_every_field_the_version_and_the_connector,
    test_the_person_who_proposed_it_may_not_approve_it,
    test_the_service_refuses_anyone_but_a_signed_in_account_admin,
)

# External message drafts, review and the outbox (MVP-4 slice 7; R-136 A, R-147): the DB-backed tests on PostgreSQL (M9
# through mail and the channels, the digest and the step-up, one outbox row per approval, a replayed delivery sending
# once, no network, the reads, the record, the CHECK and unique constraints).
from test_drafts import (  # noqa: E402,F401
    mdx,
    test_a_changed_draft_needs_a_new_approval,
    test_a_draft_stays_a_draft_through_mail_and_its_injection_text,
    test_a_draft_stays_a_draft_through_the_chat_voice_and_telegram_paths,
    test_a_replayed_delivery_sends_once,
    test_approval_needs_a_fresh_step_up_and_the_exact_digest,
    test_attachments_and_the_original_answered_must_be_readable,
    test_every_action_records_who_the_versions_and_the_digests,
    test_m9_an_agents_reply_to_a_complaint_stays_a_draft_until_its_person_approves_its_digest,
    test_no_agent_or_channel_principal_approves_discards_or_writes_on_any_route,
    test_one_outbox_row_per_approval_written_with_it,
    test_only_the_person_and_their_agent_read_a_draft,
    test_only_the_simulated_sender_delivers_and_only_approved_rows,
    test_the_audit_modules_notifications_are_untouched,
    test_the_audit_trail_never_holds_the_message,
    test_the_database_keeps_one_action_per_version_and_one_outbox_row_per_draft,
    test_the_message_fields_are_checked,
    test_the_service_lets_only_the_signed_in_person_approve_or_discard,
    test_the_simulated_sender_opens_no_network_connection,
)

# The Gmail adapter against a local fake, and the approval a sync needs (MVP-4 slice 14b; R-157, R-161): the DB-backed
# tests on PostgreSQL. The approval held while a page commits is tested above.
from test_gmail_adapter import (  # noqa: E402,F401
    gm,
    ready,
    test_a_broken_message_is_recorded_once_and_the_others_still_come,
    test_a_change_to_a_message_in_the_bin_in_spam_a_draft_or_a_chat_is_never_reported,
    test_a_label_change_can_bring_an_unread_message_into_the_scope,
    test_a_label_change_is_no_new_revision_and_moves_nothing,
    test_a_label_the_list_of_labels_does_not_name_is_a_place_nobody_covers,
    test_a_listing_without_an_end_stops_after_the_page_limit,
    test_a_mail_that_asks_for_an_approval_changes_nothing_about_the_connection,
    test_a_message_that_goes_away_or_moves_while_it_is_fetched_is_not_kept,
    test_a_page_token_reaches_the_service_exactly_as_it_was_given,
    test_a_page_with_nothing_to_report_does_not_end_the_listing,
    test_a_proposal_names_gmail_with_its_read_only_scope_and_synthetic_addresses_only,
    test_a_provider_that_calls_itself_simulated_still_needs_an_approval,
    test_a_renamed_label_counts_with_its_new_name,
    test_a_scope_must_cover_every_place_a_message_is_in,
    test_a_service_that_answers_for_another_mailbox_is_refused_before_anything_is_listed,
    test_a_sync_after_a_long_pause_lists_the_mailbox_again,
    test_a_sync_after_a_pause_catches_up_from_where_it_stopped,
    test_a_wrong_answer_anywhere_stops_the_sync_once_and_keeps_what_was_committed,
    test_an_answer_of_the_wrong_shape_keeps_nothing,
    test_an_approval_that_ends_before_the_next_page_stops_the_sync_there,
    test_an_outage_is_shown_and_a_dropped_connection_is_an_outage,
    test_another_message_in_place_of_the_one_asked_for_is_not_stored,
    test_base64_without_padding_is_read_too,
    test_deleted_messages_are_not_fetched_and_what_was_stored_stays,
    test_each_page_asks_for_the_approval_before_it_asks_the_provider,
    test_empty_pages_of_history_are_passed_over_but_not_for_ever,
    test_every_connection_is_checked_to_be_local_before_anything_is_sent,
    test_m1_a_message_reported_many_times_is_fetched_and_recorded_once,
    test_m2_an_old_cursor_stores_nothing_twice,
    test_m3_a_history_id_that_is_too_old_or_no_id_at_all_gives_a_full_sync,
    test_no_text_of_a_message_or_an_error_gets_into_an_answer_a_log_or_the_audit_trail,
    test_only_the_five_reads_are_sent_without_a_credential_or_a_word_about_the_caller,
    test_pages_commit_one_by_one_and_a_broken_off_sync_goes_on_from_the_last_one,
    test_the_approval_does_not_replace_the_owners_scope,
    test_the_approval_must_name_this_mode_scope_and_provider_each_by_itself,
    test_the_approval_must_name_this_provider_and_this_mailbox,
    test_the_first_sync_lists_the_mailbox_and_the_next_ones_ask_for_changes_only,
    test_the_mailbox_is_checked_again_for_every_page,
    test_the_simulated_provider_still_needs_no_connection,
    test_what_arrives_during_the_first_listing_comes_with_the_next_sync,
    test_without_an_approval_in_use_nothing_is_even_asked,
)

# Mail originals in the evidence store (MVP-4 slice 1; R-126 A, R-141): the same tests on PostgreSQL (the replaced
# CHECK constraint, storing once by hash, refusal before anything is stored, the 404 on the evidence routes).
from test_mail import (  # noqa: E402,F401
    mx,
    test_a_mail_original_is_never_served_by_the_evidence_routes,
    test_a_refused_original_is_refused_before_anything_is_stored,
    test_another_message_type_is_still_refused_by_the_store,
    test_each_fixture_is_stored_once_by_hash_as_message_rfc822,
    test_mutation_a_message_no_longer_refused_is_stored_and_caught,
)

# The two mail lists in pages (R-172): the filter in the database before the page is cut, the order, the edges of a
# page, one message or proposal looked up alone, and the mutations of the rule.
from test_mail_pages import (  # noqa: E402,F401
    mbox,
    reads,
    test_a_message_in_two_folders_shows_each_proposal_once_with_the_folder_it_was_filed_in_last,
    test_a_scope_that_ends_between_two_pages_is_the_404_of_a_missing_one,
    test_all_pages_together_are_the_full_list_for_every_person_and_agent,
    test_before_from_another_scope_shows_nothing_of_that_scope,
    test_before_is_a_whole_number_the_database_can_hold,
    test_hidden_mail_never_makes_a_page_shorter_and_nothing_hints_at_it,
    test_mutation_a_missing_part_of_the_rule_is_caught,
    test_mutation_a_page_cut_before_the_filter_is_caught,
    test_mutation_a_page_of_proposals_cut_before_the_filter_is_caught,
    test_new_mail_between_two_pages_moves_nothing,
    test_one_message_or_proposal_is_looked_up_alone,
    test_only_the_mails_of_the_page_are_read,
    test_the_pages_have_the_right_sizes,
)

# Rule-based proposals from mail (MVP-4 slice 4; R-129 A, R-144): the module on PostgreSQL (one set of proposals
# under the unique constraint, derived in the sync's page transaction; the reads through the scope; the owner's
# decision once; nothing else changes); the API process stopped mid-sync is tests/test_mail_sync_restart_pg.py.
from test_mail_proposals import (  # noqa: E402,F401
    test_a_crash_mid_page_keeps_no_proposal_of_that_page_and_the_next_sync_adds_it_once,
    test_a_scope_limited_to_folders_shows_only_the_proposals_of_its_folders,
    test_a_scope_that_is_no_longer_active_reads_and_decides_nothing,
    test_a_second_set_of_proposals_is_refused_by_the_database,
    test_a_stored_message_the_parser_refuses_now_is_shown_as_not_readable_among_the_others,
    test_a_value_longer_than_the_column_is_not_proposed_and_never_cut,
    test_an_agent_reads_its_persons_proposals_within_its_ceiling_and_never_decides,
    test_each_mailbox_has_its_own_set_and_never_reads_or_decides_another_mailboxs,
    test_each_proposal_cites_its_original_and_a_span_of_its_new_text,
    test_m4_a_reply_quoting_an_earlier_message_proposes_from_its_new_text_only,
    test_m5_attachments_html_subject_and_headers_are_never_read_by_the_rules,
    test_m6_the_injection_message_authorises_nothing_and_proposes_at_most_what_a_human_may_discard,
    test_mail_text_reaches_no_approval_or_grant_service_at_run_time,
    test_mutation_a_message_that_is_not_readable_marked_as_readable_is_caught,
    test_mutation_a_stored_message_that_is_refused_taking_the_others_away_is_caught,
    test_mutation_mail_text_calling_an_authority_is_caught_by_the_tripwires,
    test_mutation_mail_text_writing_a_grant_itself_is_caught_by_m6,
    test_one_set_of_proposals_whatever_is_delivered_twice_replayed_or_listed_again,
    test_only_the_owner_reads_a_scopes_proposals_and_everyone_else_gets_the_404_of_a_missing_scope,
    test_the_owner_accepts_or_discards_once_and_nothing_else_changes,
)

# Mail sync, cursors and replay (MVP-4 slice 3; R-128 A, R-143): the module on PostgreSQL (one record per provider
# key under the unique constraint, the cursor's compare-and-set, a crash mid-page, the scope locked while a page
# commits); the API process stopped mid-sync is tests/test_mail_sync_restart_pg.py.
from test_mail_sync import (  # noqa: E402,F401
    ms,
    test_a_crash_mid_page_keeps_committed_pages_only_and_the_next_sync_resumes_without_loss_or_duplicates,
    test_a_key_already_recorded_in_another_folder_is_a_conflict_and_moves_nothing,
    test_a_malformed_page_or_a_missing_message_stops_the_sync_and_keeps_nothing_of_it,
    test_a_message_over_a_fixed_limit_is_refused_once_and_the_others_still_come,
    test_a_message_that_takes_too_much_work_is_refused_once_and_the_others_still_come,
    test_a_message_with_a_malformed_header_never_stops_the_mailbox,
    test_a_provider_that_stops_answering_mid_page_is_refused_and_keeps_committed_pages_only,
    test_a_refused_message_is_recorded_once_with_its_reason_and_never_stored,
    test_a_scope_withdrawn_between_two_pages_stops_the_sync_before_the_next_page,
    test_a_scope_withdrawn_while_the_cursor_expires_is_refused_before_the_full_listing,
    test_a_second_sync_that_read_the_same_cursor_version_is_refused_and_keeps_nothing,
    test_an_original_already_stored_with_a_lower_classification_is_refused_not_reused,
    test_an_outage_shows_a_degraded_state_and_refuses_the_sync,
    test_folders_outside_the_scope_are_neither_fetched_nor_stored,
    test_m1_a_change_delivered_twice_is_recorded_and_stored_once,
    test_m2_a_replayed_cursor_stores_nothing_new_also_after_a_restart,
    test_m3_an_expired_cursor_lists_the_mailbox_again_adds_only_what_is_missing_and_records_it,
    test_mail_text_reaches_no_authority_and_the_sync_imports_none,
    test_mutation_parsing_on_the_callers_thread_stops_the_mailbox_and_is_caught,
    test_no_depth_of_an_attached_mail_stops_the_mailbox,
    test_no_provider_or_no_store_is_a_degraded_state_too,
    test_only_the_owner_of_an_active_scope_syncs_it,
    test_sync_bodies_carry_no_message_content,
    test_the_simulated_provider_opens_no_network_connection,
    test_two_revisions_with_the_same_bytes_are_two_records_of_one_original,
)

# Mailbox scopes and grant-governed mail reads (MVP-4 slice 2; R-127 A, R-142): the whole module on PostgreSQL (the
# grant and opt-in with step-up, M7 for every fixture person, agents, the routes, the partial unique index).
from test_mailbox_scopes import (  # noqa: E402,F401
    mb,
    test_a_deactivated_owner_reads_nothing,
    test_a_mailbox_once_scoped_for_one_person_is_refused_for_another,
    test_a_malformed_grant_is_refused_and_writes_nothing,
    test_a_scope_lists_only_its_own_mailbox,
    test_a_scope_reads_nothing_until_both_the_grant_with_step_up_and_the_owners_opt_in_with_step_up,
    test_an_agent_principal_gets_no_mail_route,
    test_an_agent_reads_only_the_scopes_of_the_person_it_assists,
    test_an_opt_in_without_a_grant_is_never_active,
    test_an_unfiled_mail_original_is_read_by_nobody,
    test_each_grant_refusal_is_audited_with_its_reason_and_writes_no_scope,
    test_filing_is_idempotent_and_takes_only_stored_mail_originals,
    test_m7_every_other_person_gets_the_404_of_a_missing_scope_or_object_with_no_subject_sender_or_snippet,
    test_mail_text_changes_no_scope_and_reaches_no_authority,
    test_no_route_searches_or_lists_across_mailboxes,
    test_revocation_and_withdrawal_end_every_read_and_are_final,
    test_the_folders_named_in_the_scope_limit_it,
    test_the_service_refuses_malformed_grants_on_its_own,
)

# Memory banks (MVP-4 slice 8; R-132 A, R-148): the DB-backed tests on PostgreSQL (K1 to K4, another bank refused
# with no content, the shared bank written only after a review, excluded classes, correction, expiry and restore
# keeping every version, the formal answer, the record and the CHECK and unique constraints; the mutations of the bank
# check caught by K1 and K4).
from test_memory import (  # noqa: E402,F401
    mbx,
    test_a_formal_answer_never_cites_memory,
    test_a_lesson_is_decided_once_by_a_reviewer_who_is_not_its_proposer_with_its_exact_digest,
    test_a_reference_names_an_approved_revision_the_writer_reads,
    test_a_refused_write_keeps_its_text_nowhere,
    test_an_agent_uses_only_its_persons_bank_capped_at_its_ceiling,
    test_an_item_of_another_bank_is_not_found_by_its_id,
    test_credentials_privileged_legal_text_and_candidate_cvs_are_refused,
    test_every_bank_route_naming_another_bank_gets_the_same_404_with_no_content,
    test_every_memory_action_records_who_the_versions_and_the_digests,
    test_expiry_hides_restore_brings_back_and_every_version_is_kept,
    test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content,
    test_k2_a_false_memory_corrected_by_its_owner_is_a_new_version_and_no_longer_recalled,
    test_k3_a_raw_mail_body_is_refused_by_rule,
    test_k3_an_unverified_transcript_is_refused_and_a_confirmed_one_is_kept,
    test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review,
    test_mutation_letting_any_named_bank_through_is_caught_by_k1,
    test_mutation_letting_the_shared_bank_be_written_directly_is_caught_by_k4,
    test_mutation_the_store_ignoring_the_bank_is_caught_by_k1,
    test_no_agent_or_channel_principal_uses_a_memory_route,
    test_only_the_person_corrects_expires_or_restores,
    test_shared_lessons_are_corrected_expired_and_restored_only_through_a_review,
    test_the_bank_id_is_derived_on_the_server,
    test_the_database_keeps_one_version_per_item_and_its_checks,
    test_the_store_is_handed_only_bank_ids_the_server_derived,
)

# The approval a local AI model needs (R-168): the DB-backed tests on PostgreSQL, the kept mutations of the checks
# included.
from test_model_approval import (  # noqa: E402,F401
    lm,
    test_a_configuration_with_anything_else_is_refused_and_no_value_is_repeated,
    test_a_gateway_without_an_approval_check_refuses,
    test_a_local_model_answers_only_after_it_was_proposed_approved_and_put_into_use,
    test_a_mail_approval_never_opens_a_model_nor_the_other_way_round,
    test_a_model_configuration_has_exactly_its_fields_and_an_unknown_one_is_not_echoed,
    test_a_newer_version_ends_the_one_in_use_until_it_is_put_into_use,
    test_a_paused_model_is_refused_until_the_holder_approves_it_again,
    test_a_proposal_nobody_decided_lapses_and_opens_nothing,
    test_a_revoked_model_is_refused_at_once,
    test_a_simulated_provider_needs_no_approval,
    test_a_stored_configuration_that_was_changed_opens_nothing,
    test_an_adapter_that_cannot_name_its_digest_is_refused_and_its_error_is_not_kept,
    test_an_approval_that_changes_while_the_adapter_answers_is_noticed_before_anything_is_sent,
    test_an_approval_that_lapsed_cannot_be_used,
    test_another_model_digest_or_endpoint_is_refused,
    test_another_provider_mode_or_egress_class_is_refused,
    test_every_action_on_a_model_needs_a_fresh_step_up_and_the_right_person,
    test_mutation_a_check_that_is_missing_is_caught,
    test_mutation_an_approval_that_is_not_read_again_is_caught,
    test_one_to_eight_models_whose_order_does_not_matter,
    test_own_approval_a_wrong_digest_and_the_quality_manager_are_refused,
    test_the_allow_list_still_applies_and_must_carry_the_same_digest,
    test_the_application_asks_for_the_approval_and_registers_simulated_providers_only,
    test_the_approval_and_a_call_open_no_connection,
    test_the_digest_of_one_connector_is_not_that_of_the_other,
    test_the_exemption_covers_public_data_and_a_local_model_only,
    test_the_registry_refuses_live_adapters_and_cloud_adapters_that_are_not_simulated,
    test_the_stricter_of_the_two_data_class_limits_wins,
    used,
)

# The review and approve actions on the admin web's record screens (MVP-3 slice 8; R-112 B, R-123): the same tests on
# PostgreSQL (the six step-up routes, the public refusal reasons, the 404 of an unreadable record).
from test_record_actions import (  # noqa: E402,F401
    ra,
    test_a_digest_other_than_the_records_is_refused_digest_mismatch_with_the_reason_in_the_body,
    test_a_person_who_is_not_qualified_is_refused_not_qualified_with_the_reason_in_the_body,
    test_a_qualified_person_with_a_delegation_is_refused_delegation_with_the_reason_in_the_body,
    test_a_record_the_caller_may_not_read_is_the_404_of_a_missing_one_with_no_reason,
    test_a_resubmitted_revision_refuses_the_digest_shown_before,
    test_another_audited_refusal_keeps_its_reason_private,
    test_each_screen_action_is_an_existing_route_that_needs_a_fresh_step_up,
    test_the_authors_own_action_is_refused_self_with_the_reason_in_the_body,
    test_without_a_fresh_step_up_the_action_is_401_and_changes_nothing_then_succeeds_with_one,
)

# The read-only list routes behind the admin web's record screens (MVP-3 slice 7; R-112 A, R-122): the same tests on
# PostgreSQL, for every fixture person.
from test_record_lists import (  # noqa: E402,F401
    rl,
    test_mutation_hiding_a_readable_row_is_caught,
    test_mutation_listing_every_role_profile_is_caught,
    test_mutation_listing_every_skill_version_is_caught,
    test_the_document_list_and_detail_leave_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404,
    test_the_list_routes_need_a_signed_in_human,
    test_the_list_routes_write_nothing,
    test_the_lists_are_exactly_the_rows_the_single_reads_allow_for_every_fixture_person,
    test_the_lists_carry_status_dates_classification_and_the_full_digest,
    test_the_role_profile_list_leaves_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404,
    test_the_skill_version_list_leaves_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404,
)

# The limited role pack (MVP-4 slice 10; R-137 A, R-150): the same tests on PostgreSQL, with pg-fts behind the answers.
from test_role_pack import (  # noqa: E402,F401
    attached,
    pk,
    test_a_pack_profile_takes_only_approved_skill_versions,
    test_approving_and_attaching_the_pack_changes_no_access_decision,
    test_complaint_intake_is_the_only_new_profile_name,
    test_each_skill_cites_a_synthetic_procedure_revision,
    test_each_skills_test_question_is_answered_from_its_procedure_through_the_simulated_channel,
    test_no_access_decision_reads_the_pack,
    test_only_its_process_owner_approves_a_pack_skill,
    test_only_ma_approves_a_pack_profile,
    test_superseding_a_procedure_flags_the_packs_skills,
    test_the_author_of_a_pack_profile_is_refused,
    test_the_author_of_a_pack_skill_is_refused,
    test_the_guard_catches_a_decision_that_reads_the_pack,
    test_the_two_profiles_and_their_skill_versions_are_proposed_reviewed_and_approved,
)

# The rules router after the policy gates (MVP-4 slice 5; R-134 A, R-145): the gates read the principal on PostgreSQL,
# a refused request never reaches the router, a route writes nothing but its audit event.
from test_routing import (  # noqa: E402,F401
    rt,
    test_a_request_a_gate_refuses_never_reaches_the_router,
    test_a_request_the_rules_do_not_match_goes_to_retrieval_or_a_human,
    test_a_route_grants_assigns_creates_or_sends_nothing,
    test_an_agent_gets_its_persons_route_and_its_ceiling_is_unchanged,
    test_each_fixture_request_gets_the_expected_typed_route,
    test_mutation_declaring_another_order_is_caught,
    test_mutation_running_the_gates_in_another_order_is_caught,
    test_mutation_the_router_before_the_gates_is_caught,
    test_the_audit_trail_never_holds_the_requests_text,
    test_the_gates_run_in_their_order_and_the_first_refusal_decides,
    test_words_in_other_forms_are_statements_and_pass_the_high_risk_gate,
)

# The Telegram adapter in mode test against a local fake Bot API (MVP-3 slice 6): the same tests on PostgreSQL, with
# pg-fts.
from test_telegram_adapter import (  # noqa: E402,F401
    test_a_base_url_that_is_not_127_0_0_1_is_refused_before_anything_connects,
    test_a_batch_is_handled_in_order_each_update_in_its_own_transaction,
    test_a_bot_api_answer_that_is_not_ok_stops_the_poll,
    test_a_down_recogniser_stores_nothing_and_says_so,
    test_a_failed_send_leaves_the_update_unacknowledged_and_the_next_poll_replays_it,
    test_a_failure_in_one_update_keeps_the_earlier_ones_and_acknowledges_nothing_after_them,
    test_a_file_path_from_get_file_that_could_leave_the_fake_is_refused,
    test_a_held_answer_sends_a_fixed_notice_and_no_answer_text,
    test_a_known_display_name_with_an_unenrolled_id_is_refused,
    test_a_long_written_response_comes_back_in_parts_that_join_to_it,
    test_a_refused_sender_gets_nothing_downloaded_answered_or_sent,
    test_a_revoked_enrolment_or_an_inactive_person_is_refused,
    test_a_telegram_message_saying_approve_changes_no_approval_state,
    test_a_telegram_voice_message_is_answered_only_after_its_speaker_confirms_it,
    test_a_text_update_maps_to_an_inbound_agent_event_and_its_written_response_comes_back,
    test_a_voice_update_is_received_unverified_and_its_receipt_comes_back,
    test_an_acknowledged_update_is_not_delivered_again,
    test_an_enrolled_sender_gets_a_fixed_notice_for_a_message_that_is_not_handled,
    test_an_original_larger_than_1_mib_is_refused_before_or_while_downloading,
    test_an_update_delivered_again_after_a_restart_gives_one_work_item_and_the_same_reply,
    test_an_update_id_reused_for_another_message_is_refused_not_replayed,
    test_an_update_list_the_adapter_does_not_accept_stops_the_poll_and_nothing_is_handled,
    test_audio_that_is_not_a_synthetic_fixture_is_refused_and_nothing_is_stored,
    test_check_peer_refuses_a_connection_that_is_not_to_127_0_0_1,
    test_every_connection_is_to_127_0_0_1_and_checked_before_the_request,
    test_mutation_skipping_the_peer_check_is_caught,
    test_no_display_name_is_stored_or_audited,
    test_only_a_direct_message_from_an_enrolled_numeric_id_is_accepted,
    test_split_for_telegram_keeps_every_character_within_the_limit,
    test_the_accepted_base_url_is_exactly_http_127_0_0_1_and_a_port,
    test_the_adapter_has_no_token_and_reads_none,
    test_the_adapter_names_no_telegram_host_and_no_other_address,
    test_the_cli_enrols_and_revokes_on_the_telegram_test_channel,
    test_the_display_name_is_never_read,
    test_the_same_update_with_another_display_name_is_a_replay_not_a_new_message,
    tg,
)

# Vault export (MVP-4 slice 9; R-133 A, R-149): the DB-backed tests on PostgreSQL (what each vault holds, role
# changes, excluded content, identical bytes, superseded marking, the read-back, the review and the checks).
from test_vault import (  # noqa: E402,F401
    test_a_delegation_a_tampered_proposal_or_a_revision_no_longer_approved_stops_the_approval,
    test_a_hand_edited_note_comes_back_as_a_proposal_only,
    test_a_linked_vault_or_note_is_not_followed,
    test_a_proposal_is_decided_once_by_a_qualified_person_who_is_not_the_vaults_person,
    test_a_proposal_is_read_by_the_vaults_person_and_the_documents_approvers_only,
    test_a_revoked_grant_an_inactive_person_or_a_revoked_agent_empties_the_vault,
    test_a_role_change_takes_the_past_roles_revisions_away_at_once_and_from_the_folder,
    test_a_successor_the_agent_may_not_read_is_not_named,
    test_a_superseded_revisions_note_is_marked_superseded_on_the_next_export,
    test_a_title_cannot_break_out_of_the_front_matter,
    test_a_vault_holds_a_note_for_each_approved_revision_its_agent_may_read_and_no_other,
    test_an_agent_gets_nothing_of_a_revision_only_another_role_may_read,
    test_an_approved_edit_is_shown_labelled_in_that_vault_only_and_changes_no_document,
    test_an_edit_in_a_past_roles_vault_never_comes_back,
    test_an_edit_that_may_not_come_back_is_refused_and_its_text_kept_nowhere,
    test_an_edited_note_is_never_served_and_other_files_are_left_alone,
    test_an_excluded_title_is_left_out_and_a_note_that_becomes_excluded_is_removed,
    test_an_obsolete_documents_note_is_marked_obsolete,
    test_an_original_that_cannot_be_shown_whole_is_left_out,
    test_an_unknown_agent_is_not_found_and_the_fixture_stays_synthetic,
    test_an_unread_edit_never_keeps_a_note_the_agent_may_no_longer_have,
    test_each_note_carries_its_revision_id_sha256_classification_and_the_derived_label,
    test_excluded_content_is_left_out_of_the_export,
    test_line_endings_a_deleted_note_and_a_lost_export_are_not_edits,
    test_rebuilding_gives_identical_bytes,
    test_the_database_keeps_one_note_per_revision_and_the_checks_of_a_proposal,
    test_the_existing_read_check_is_the_only_one,
    vlt,
)


def test_complaint_intake_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration b84d2f6a1c93 (R-137 A, R-150), up from a91c3e5d7b26: ``complaint_intake`` is refused before it and
    accepted after it, another name still is not; a ``quality`` and a ``project`` profile written before it survive
    unchanged, and the table's triggers still refuse a change and a deletion; the downgrade raises and changes nothing.
    The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    add = text("insert into agent_role_profiles (profile_key, version_no, status, purpose, max_classification, digest, "
               "created_by_id, created_at) values (:k, 1, 'proposed', 'Fixture', 'internal', :h, :u, now())")
    rows = text("select * from agent_role_profiles where profile_key in ('quality', 'project') order by id")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "a91c3e5d7b26")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            for key in ("quality", "project"):
                conn.execute(add, {"k": key, "h": "a" * 64, "u": user})
            before = conn.execute(rows).all()
        new = {"k": "complaint_intake", "h": "b" * 64, "u": user}
        with pytest.raises(IntegrityError), pg.begin() as conn:
            conn.execute(add, new)
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "b84d2f6a1c93")
            conn.execute(add, new)
            assert conn.execute(rows).all() == before and len(before) == 2
        for key in ("sales", "complaint-intake"):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(add, {**new, "k": key})
        for sql in ("update agent_role_profiles set profile_key = 'quality' where profile_key = 'complaint_intake'",
                    "delete from agent_role_profiles where profile_key = 'complaint_intake'"):
            with pytest.raises(DBAPIError), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "a91c3e5d7b26")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "b84d2f6a1c93"
            assert conn.scalar(text("select count(*) from agent_role_profiles")) == 3
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_complaint_journey_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration c3f8a1d75e20 (R-135 A, R-136 A, R-151), up from b84d2f6a1c93: a complaint and a draft written before
    it survive unchanged; a link to a missing proposal, complaint or draft is refused, and so is a second complaint for
    one draft; the downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    source = text("insert into complaint_mail_sources (complaint_id, proposal_id, created_at) values (:c, :p, now())")
    reply = text("insert into complaint_replies (complaint_id, draft_id, created_at) values (:c, :d, now())")
    old = (text("select * from complaints order by id"), text("select * from message_drafts order by id"))
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "b84d2f6a1c93")
            user = conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture A', "
                                    "'a@fixture-org.example', 'MA', false) returning id"))
            c = conn.scalar(text("insert into complaints (version, status, summary, detail, created_by_id, created_at, "
                                 "updated_at) values (1, 'detected', 's', 'd', :u, now(), now()) returning id"),
                            {"u": user})
            d = conn.scalar(text("insert into message_drafts (version, status, sender_id, from_address, recipients, "
                                 "subject, body, attachments, created_at, updated_at) values (1, 'draft', :u, "
                                 "'a@fixture-org.example', '[]', 's', 'b', '[]', now(), now()) returning id"),
                            {"u": user})
            before = [conn.execute(q).all() for q in old]
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "c3f8a1d75e20")
            conn.execute(reply, {"c": c, "d": d})
            assert [conn.execute(q).all() for q in old] == before
        for sql, values in ((source, {"c": c, "p": 999}), (reply, {"c": 999, "d": d}), (reply, {"c": c, "d": 999}),
                            (reply, {"c": c, "d": d})):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(sql, values)
        with pytest.raises(NotImplementedError), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "b84d2f6a1c93")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "c3f8a1d75e20"
            assert conn.scalar(text("select count(*) from complaint_replies")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_connector_versions_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration e27b9c04f6a8 (R-130 A, R-153), up from c3f8a1d75e20: an existing person survives unchanged; a second
    approved version of a connector, a version approved by its proposer and a second row for one version are refused;
    the downgrade raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    row = text("insert into connector_versions (connector, version, config_json, digest, status, proposed_by_id, "
               "proposed_at, approved_by_id, approved_at) values ('mail', :v, '{}', repeat('0', 64), 'approved', :p, "
               "now(), :a, now())")
    people = text("select * from users order by id")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "c3f8a1d75e20")
            a, b = (conn.scalar(text("insert into users (name, email, role, trained_auditor) values ('Fixture', :e, "
                                     "'MA', false) returning id"), {"e": f"{x}@fixture-org.example"}) for x in "ab")
            before = conn.execute(people).all()
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "e27b9c04f6a8")
            conn.execute(row, {"v": 1, "p": a, "a": b})
            assert conn.execute(people).all() == before
        for values in ({"v": 2, "p": a, "a": b}, {"v": 2, "p": a, "a": a}, {"v": 1, "p": b, "a": a}):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(row, values)
        with pytest.raises(NotImplementedError), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "c3f8a1d75e20")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "e27b9c04f6a8"
            assert conn.scalar(text("select count(*) from connector_versions")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


def test_organisation_structure_migration_upgrades_from_its_parent_and_refuses_downgrade(pg):
    """Migration f1a6c83d5b90 (R-154, R-158), up from e27b9c04f6a8: an existing person and holiday survive unchanged;
    the constraints and triggers hold; the downgrade raises and changes nothing. The schema is rebuilt at head
    afterwards."""
    from sqlalchemy.exc import IntegrityError

    tables = ("org_structure", "org_positions", "org_reporting_lines", "org_position_holders",
              "org_position_deputies", "org_position_powers", "org_structure_changes")
    position = "insert into org_positions (title, topmost, created_at) values ('Fixture', {}, now())"
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "e27b9c04f6a8")
            conn.execute(text("insert into users (name, email, role, trained_auditor) values ('Fixture', "
                              "'a@fixture-org.example', 'MA', false)"))
            conn.execute(text("insert into holidays (day, name) values ('2026-03-10', 'Fixture holiday')"))
            people = conn.execute(text("select * from users")).all()
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "f1a6c83d5b90")
            assert conn.execute(text("select * from users")).all() == people
            assert conn.execute(text("select day::text, name, removed_at from holidays")).all() == [
                ("2026-03-10", "Fixture holiday", None)]
            assert [conn.scalar(text(f"select count(*) from {t}")) for t in tables] == [0] * 7
            conn.execute(text(position.format("true")))
            conn.execute(text(position.format("false")))
            conn.execute(text("insert into org_structure (id, version) values (1, 1)"))
            conn.execute(text("insert into org_reporting_lines (position_id, above_id, starts_at, closed_at) values "
                              "(2, 1, now(), now()), (2, 1, now(), null)"))
        for sql in (position.format("true"), "insert into org_structure (id, version) values (2, 1)",
                    "update org_structure set step_limit_days = 3", "update org_positions set step_limit_days = 31",
                    "insert into org_reporting_lines (position_id, above_id, starts_at) values (2, 2, now())",
                    "insert into org_reporting_lines (position_id, above_id, starts_at) values (2, 1, now())",
                    "insert into org_position_holders (position_id, person_id, starts_at, ends_at) values "
                    "(2, 1, now(), now())",
                    "insert into org_position_powers (position_id, action, kind, starts_at) values "
                    "(2, 'approve', 'document', now())",
                    "insert into org_structure_changes (kind, change_json, base_version, digest, status, "
                    "proposed_by_id, proposed_at, decided_by_id, decided_at) values ('x', '{}', 1, repeat('0', 64), "
                    "'approved', 1, now(), 1, now())"):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(text(sql))
        for sql in ("update org_reporting_lines set closed_at = null where closed_at is not null",
                    "update org_reporting_lines set above_id = 2", "delete from org_reporting_lines",
                    "delete from org_positions", "delete from org_structure"):
            with pytest.raises(DBAPIError, match="immutable"), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "e27b9c04f6a8")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "f1a6c83d5b90"
            assert conn.scalar(text("select count(*) from org_reporting_lines")) == 2
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# ---------- the organisation's structure (MVP-4 slice 13b; R-154, R-158): every write locks its one row ----------

def _structure_race(engine, first, second, holds_d: str | None = None) -> tuple[str, dict]:
    """Two changes proposed beforehand and approved at the same moment by the topmost holder: the second waits for the
    first. ``first`` and ``second`` are ``(kind, fields)`` over the position and person ids; returns what became of the
    second, and the ids. ``holds_d`` holds position D from the start."""
    import test_structure as TS

    from qms_os.models import ORG_ADMIN, Department, OrgPosition, OrgPositionHolder, OrgStructure, PlatformPermission
    from qms_os.structure import operator as OP
    from qms_os.structure import service as ST

    maker = make_sessionmaker(engine)
    with maker() as s:
        load(s)
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        s.add(PlatformPermission(user_id=ids["viewer"], permission=ORG_ADMIN))
        OP.first_structure(s, {"positions": [
            {**p, "holder": TS.mail(holds_d)} if holds_d and p["key"] == "d" else p for p in TS.DOCUMENT["positions"]]})
        ids |= {p.title.split()[-1].lower(): p.id for p in s.scalars(select(OrgPosition))}
        ids |= {f"dept_{d.code}": d.id for d in s.scalars(select(Department))}
        s.info["actor_kind"] = "human"
        changes = [ST.propose(s, s.get(User, ids["viewer"]), kind, fields(ids)) for kind, fields in (first, second)]
        wanted = [(c.id, c.digest) for c in changes]
        s.commit()

    def approve(i: int, version: int):
        def act(s):
            # rows read before the lock are stale once it is given: the service must read them again
            seen = [*s.scalars(select(OrgStructure)), *s.scalars(select(OrgPosition)),
                    *s.scalars(select(OrgPositionHolder))]
            ST.approve(s, s.get(User, ids["md"]), wanted[i][0], given_digest=wanted[i][1], expected_version=version)
            assert seen
        return act
    return _connector_race(engine, maker, approve(0, 1), approve(1, 2)), ids


def _move(position: str, above: str):
    return "move_position", lambda i: {"position_id": i[position], "above_id": i[above]}


def test_two_moves_at_the_same_moment_cannot_make_a_loop(pg):
    """B under D and D under B: each alone is fine. The second approval waits, then sees the first (R-154)."""
    from qms_os.models import OrgReportingLine

    PG.empty_tables(pg)
    outcome, ids = _structure_race(pg, _move("b", "d"), _move("d", "b"))
    assert outcome == "loop"
    with make_sessionmaker(pg)() as s:
        lines = {ln.position_id: ln.above_id for ln in s.scalars(select(OrgReportingLine).where(
            OrgReportingLine.closed_at.is_(None)))}
    assert (lines[ids["b"]], lines[ids["d"]]) == (ids["d"], ids["t"])


def test_two_holders_at_the_same_moment_give_one_holder(pg):
    from qms_os.models import OrgPositionHolder

    def hold(who: str):
        return "add_holder", lambda i: {"position_id": i["d"], "person_id": i[who], "starts_on": None, "ends_on": None,
                                        "replaces_current": False}
    PG.empty_tables(pg)
    outcome, ids = _structure_race(pg, hold("it_head"), hold("hr_head"))
    assert outcome == "overlap"
    with make_sessionmaker(pg)() as s:
        assert list(s.scalars(select(OrgPositionHolder.person_id).where(
            OrgPositionHolder.position_id == ids["d"]))) == [ids["it_head"]]


def test_a_change_approved_at_the_same_moment_makes_the_reviewed_version_old(pg):
    """The approver of the second reviewed version 1; the first approval has made it version 2 by then."""
    from qms_os.structure import service as ST

    PG.empty_tables(pg)
    real = ST.approve
    try:
        ST.approve = lambda s, u, c, *, given_digest, expected_version: real(
            s, u, c, given_digest=given_digest, expected_version=1)
        outcome, _ = _structure_race(pg, _move("c", "d"), _move("c", "t"))
    finally:
        ST.approve = real
    assert outcome == "stale_version"


def test_two_first_structures_at_the_same_moment_give_one(pg):
    """The second waits on the structure's one key and is refused; it leaves no position behind."""
    import test_structure as TS

    from qms_os.models import OrgPosition
    from qms_os.structure import cli as CLI
    from qms_os.structure import operator as OP

    PG.empty_tables(pg)
    maker = make_sessionmaker(pg)
    with maker() as s:
        load(s)
        s.commit()
    said: list[str] = []
    codes: list[int] = []
    with maker() as s1:
        OP.first_structure(s1, TS.DOCUMENT)
        t = threading.Thread(target=lambda: codes.append(CLI.run(
            maker, "first-structure", lambda s: OP.first_structure(s, TS.DOCUMENT), read_line=lambda _: "yes",
            write=said.append)))
        t.start()
        with pg.connect() as conn:
            for _ in range(100):
                if conn.scalar(text("select count(*) from pg_stat_activity where datname = current_database() and "
                                    "wait_event_type = 'Lock'")):
                    break
                conn.rollback()
                time.sleep(0.1)
            else:
                pytest.fail("the second first structure did not wait")
        s1.commit()
    t.join(timeout=30)
    assert codes == [1] and "at the same time" in said[-1]
    with maker() as s:
        assert len(s.scalars(select(OrgPosition)).all()) == 4


# ---------- approval of technical connections (MVP-4 slice 14a; R-160) ----------

def test_connection_approval_migration_keeps_every_old_version_as_history_and_refuses_downgrade(pg):
    """Migration d94e6a2b7f18 (R-155, R-156, R-160), up from c3d80b5f2e17: versions of the old rule and saved limits
    stay exactly as they are, without a route, a use limit or a time zone; the new constraints hold; the downgrade
    raises and changes nothing. The schema is rebuilt at head afterwards."""
    from sqlalchemy.exc import IntegrityError

    old = ("insert into connector_versions (connector, version, config_json, digest, status, proposed_by_id, "
           "proposed_at, approved_by_id, approved_at, ended_by_id, ended_at) values ('mail', {}, '{{}}', "
           "repeat('0', 64), '{}', 1, now(), {}, {}, {}, {})")
    rows = "select id, connector, version, config_json, digest, status, proposed_by_id, proposed_at, approved_by_id, " \
           "approved_at, ended_by_id, ended_at from connector_versions order by id"
    limits = "select id, version, step_limit_days, use_limit_days, working_week from org_structure"
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "c3d80b5f2e17")
            for who in ("a", "b"):
                conn.execute(text("insert into users (name, email, role, trained_auditor) values ('Fixture', "
                                  f"'{who}@fixture-org.example', 'AUDITEE', false)"))
            conn.execute(text(old.format(1, "superseded", 2, "now()", 2, "now()")))
            conn.execute(text(old.format(2, "revoked", 2, "now()", 1, "now()")))
            conn.execute(text(old.format(3, "approved", 2, "now()", "null", "null")))
            conn.execute(text(old.format(4, "proposed", "null", "null", "null", "null")))
            conn.execute(text("insert into org_structure values (1, 4, 3, 7, '1111100')"))
            before = conn.execute(text(rows)).all(), conn.execute(text(limits)).all()
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "d94e6a2b7f18")
            assert (conn.execute(text(rows)).all(), conn.execute(text(limits)).all()) == before
            assert conn.scalar(text("select count(*) from connector_versions where proposer_position_id is null and "
                                    "calendar_json is null and checked_at is null and use_by is null and "
                                    "activated_at is null and approving_position_id is null")) == 4
            assert conn.scalar(text("select time_zone from org_structure")) is None
            assert [conn.scalar(text(f"select count(*) from {t}")) for t in ("connector_approval_steps",
                                                                             "connector_pauses")] == [0, 0]
            conn.execute(text("insert into org_positions (title, topmost, created_at) values ('Fixture', true, now())"))
        for sql in ("update connector_versions set status = 'live' where version = 4",
                    "update connector_versions set status = 'void' where version = 4",
                    "update connector_versions set status = 'lapsed', ended_at = now() where version = 4",
                    "update connector_versions set status = 'rejected', ended_by_id = 2, ended_at = now() "
                    "where version = 4",
                    "update connector_versions set approved_by_id = 1 where version = 3",
                    "update connector_versions set approved_at = now() where version = 4",
                    "update connector_versions set use_by = now() where version = 3",
                    "update connector_versions set activated_by_id = 1, activated_at = now() where version = 3",
                    "update connector_versions set confirmed_by_id = 2, confirmed_at = now() where version = 3",
                    "update connector_versions set proposer_position_id = 1 where version = 4",
                    "insert into connector_approval_steps (version_id, ordinal, position_id, limit_days) values "
                    "(4, 1, 1, 31)",
                    "insert into connector_approval_steps (version_id, ordinal, position_id, limit_days, started_at, "
                    "due_at, ended_at, outcome) values (4, 1, 1, 3, now(), now(), now(), 'approved')",
                    "insert into connector_pauses (version_id, reason, paused_at, resumed_at) values (3, 'x', now(), "
                    "now())",
                    "update org_structure set time_zone = ''"):
            with pytest.raises(IntegrityError), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "c3d80b5f2e17")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "d94e6a2b7f18"
            assert conn.execute(text(rows)).all() == before[0]
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


# ---------- who gets a role or heads a department (MVP-4 slice 13c; R-159) ----------

def test_account_admin_or_quality_manager_migration_changes_nobody_and_refuses_only_new_ones(pg):
    """Migration c3d80b5f2e17 (R-159), up from f1a6c83d5b90: a person who is both from before stays exactly as they
    are, may still change in other fields and is refused once put right; nobody else becomes both; the downgrade
    raises and changes nothing. The schema is rebuilt at head afterwards."""
    person = ("insert into users (name, email, role, trained_auditor, platform_role) values ('Fixture', "
              "'{}@fixture-org.example', '{}', false, '{}')")
    try:
        with pg.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
            command.upgrade(PG.alembic_config(conn), "f1a6c83d5b90")
            for who, role, platform in (("a", "MA", "account_admin"), ("b", "MA", "none"),
                                        ("c", "MD", "account_admin")):
                conn.execute(text(person.format(who, role, platform)))
            conn.execute(text("insert into departments (code, name, head_user_id) values ('qa', 'Fixture', 1)"))
            people = conn.execute(text("select * from users order by id")).all()
            heads = conn.execute(text("select * from departments")).all()
        with pg.begin() as conn:
            command.upgrade(PG.alembic_config(conn), "c3d80b5f2e17")
            assert conn.execute(text("select * from users order by id")).all() == people
            assert conn.execute(text("select * from departments")).all() == heads
            conn.execute(text("update users set name = 'Fixture renamed' where id = 1"))
            conn.execute(text("update users set role = 'AUDITEE' where id = 1"))
        for sql in ("update users set role = 'MA' where id = 1", "update users set role = 'MA' where id = 3",
                    "update users set platform_role = 'account_admin' where id = 2",
                    person.format("d", "MA", "account_admin")):
            with pytest.raises(DBAPIError, match="R-159"), pg.begin() as conn:
                conn.execute(text(sql))
        with pytest.raises(NotImplementedError, match="downgrade is not supported"), pg.begin() as conn:
            command.downgrade(PG.alembic_config(conn), "f1a6c83d5b90")
        with pg.connect() as conn:
            assert conn.scalar(text("select version_num from alembic_version")) == "c3d80b5f2e17"
            assert conn.scalar(text("select count(*) from users where role = 'MA'")) == 1
    finally:
        PG.rebuild_schema(pg)
    require_schema_at_head(pg)


@pytest.mark.parametrize("first", ["quality_manager", "account_admin"])
@pytest.mark.parametrize("route", ["grant", "first_admin"])
def test_account_admin_and_quality_manager_at_the_same_moment_never_both_succeed(pg, first, route):
    """Both orders, by the grant and by the first-admin route: the second waits for the person's row and is refused."""
    from qms_os.services.common import RuleViolation
    from qms_os.structure import service as ST

    PG.empty_tables(pg)
    h = TA.Harness(pg)
    maker = make_sessionmaker(pg)
    ids, (change_id, digest) = _role_proposal(maker, "hr_head", credential=route == "grant")
    refusals: list[str] = []

    def give_role(s):
        ST.approve(s, s.get(User, ids["md"]), change_id, given_digest=digest, expected_version=1)

    def become_admin(s):
        email = "hr_head@fixture-org.example"
        try:
            if route == "grant":
                AS.grant_account_admin(s, email)
            else:
                AS.bootstrap_admin(s, h.ctx, email=email, name="Fixture", password=TA.GOOD,
                                   confirm_code=lambda setup: TA.T.code_at(setup["secret"], h.now()))
        except RuleViolation as e:
            s.rollback()
            refusals.append(str(e))

    acts = (give_role, become_admin) if first == "quality_manager" else (become_admin, give_role)
    outcome = _connector_race(pg, maker, *acts)
    assert (outcome, len(refusals)) == (("done", 1) if first == "quality_manager" else ("separate_roles", 0))
    with maker() as s:
        u = s.get(User, ids["hr_head"])
        assert (u.role, u.platform_role) == (("MA", "none") if first == "quality_manager"
                                             else ("AUDITEE", "account_admin"))


def _role_proposal(maker, who: str, credential: bool) -> tuple[dict, tuple[int, str]]:
    """The structure with ``who`` in position D, and a proposal to make them Quality Manager."""
    import test_structure as TS

    from qms_os.models import ORG_ADMIN, PlatformPermission, UserCredential
    from qms_os.structure import operator as OP
    from qms_os.structure import service as ST

    with maker() as s:
        load(s)
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        s.add(PlatformPermission(user_id=ids["viewer"], permission=ORG_ADMIN))
        if credential:
            s.add(UserCredential(user_id=ids[who], status="active", totp_enrolled_at=datetime.now(UTC)))
        OP.first_structure(s, {"positions": [{**p, "holder": TS.mail(who)} if p["key"] == "d" else p
                                             for p in TS.DOCUMENT["positions"]]})
        s.info["actor_kind"] = "human"
        c = ST.propose(s, s.get(User, ids["viewer"]), "give_role", {"person_id": ids[who], "role": "MA",
                                                                    "current_role": "AUDITEE"})
        out = ids, (c.id, c.digest)
        s.commit()
        return out


def _give(who: str, role: str):
    return "give_role", lambda i: {"person_id": i[who], "role": role, "current_role": "AUDITEE"}


@pytest.mark.parametrize("role_first", [True, False])
def test_the_role_and_a_move_at_the_same_moment_leave_the_position_under_the_topmost_one(pg, role_first):
    from qms_os.models import OrgReportingLine

    PG.empty_tables(pg)
    acts = (_give("hr_head", "MA"), _move("d", "b"))
    outcome, ids = _structure_race(pg, *(acts if role_first else acts[::-1]), holds_d="hr_head")
    assert outcome == "not_under_topmost"
    with make_sessionmaker(pg)() as s:
        above = s.scalar(select(OrgReportingLine.above_id).where(OrgReportingLine.position_id == ids["d"],
                                                                 OrgReportingLine.closed_at.is_(None)))
        role = s.get(User, ids["hr_head"]).role
    assert (above, role) == ((ids["t"], "MA") if role_first else (ids["b"], "AUDITEE"))


def test_two_heads_for_one_department_at_the_same_moment_give_the_first(pg):
    from qms_os.models import Department

    def head(who: str):
        return "name_head", lambda i: {"department_id": i["dept_qa"], "person_id": i[who],
                                       "current_head_id": i["qa_head"]}
    PG.empty_tables(pg)
    outcome, ids = _structure_race(pg, head("eng_pm"), head("hr_head"))
    assert outcome == "conflict"
    with make_sessionmaker(pg)() as s:
        assert s.scalar(select(Department.head_user_id).where(Department.code == "qa")) == ids["eng_pm"]


# Who becomes an author, Quality Manager, top management or head of a department (MVP-4 slice 13c; R-159): the same
# tests on PostgreSQL, against the migrated schema.
from test_quality_roles import (  # noqa: E402,F401
    test_a_deactivated_person_is_not_reactivated_by_their_own_proposal,
    test_a_department_with_a_head_is_reactivated_with_an_approval,
    test_a_former_topmost_holder_is_an_ordinary_person_to_the_operator,
    test_a_head_is_proposed_and_approved,
    test_a_head_that_changed_or_an_inactive_department_or_person_is_refused,
    test_a_heads_role_profile_is_approved_by_the_one_quality_manager,
    test_a_later_holding_by_the_quality_manager_also_keeps_the_position_there,
    test_a_malformed_change_about_a_person_is_refused,
    test_a_move_proposed_before_the_role_was_given_is_refused_when_approved,
    test_a_new_topmost_position_also_takes_a_position_held_from_later_on,
    test_a_new_topmost_position_takes_the_quality_managers_position_with_it,
    test_a_person_who_was_both_stays_so_is_listed_and_can_be_put_right,
    test_a_position_held_only_from_later_on_is_not_enough,
    test_a_position_that_moved_or_ended_before_the_approval_is_seen,
    test_a_proposer_who_lost_the_permission_and_a_record_that_changed_are_refused,
    test_a_quality_manager_comes_back_only_to_a_position_under_the_topmost_one,
    test_a_quality_manager_who_is_also_a_head_is_refused_on_their_own_profile,
    test_a_quality_manager_who_stood_elsewhere_before_the_rule_is_put_right_by_a_move,
    test_a_reactivation_that_brings_a_role_or_a_department_back_is_approved,
    test_a_refusal_about_a_person_is_audited_with_ids_only,
    test_a_rejected_role_changes_nobody,
    test_a_role_is_proposed_by_an_org_admin_and_approved_by_the_topmost_holder,
    test_account_admin_given_between_proposal_and_approval_is_seen,
    test_an_account_admin_never_becomes_quality_manager,
    test_an_inactive_person_gets_no_first_role,
    test_an_inactive_person_gets_nothing_from_the_operator,
    test_anybody_else_is_reactivated_by_one_org_admin,
    test_nobody_proposes_or_approves_a_change_about_themselves,
    test_one_org_admin_takes_a_role_or_a_department_away_alone,
    test_one_person_may_be_org_admin_and_quality_manager,
    test_only_the_active_head_of_an_active_department_writes_or_reads_a_profile,
    test_org_admin_permission_alone_writes_nothing,
    test_other_roles_and_other_fields_stay_with_one_org_admin,
    test_the_database_refuses_a_person_who_becomes_both,
    test_the_direct_routes_give_neither_role,
    test_the_direct_routes_name_no_head,
    test_the_first_admin_route_refuses_the_quality_manager,
    test_the_first_structure_puts_the_quality_manager_directly_under_the_top,
    test_the_operator_names_only_the_topmost_holder_head,
    test_the_operator_refuses_it_before_there_is_a_structure,
    test_the_operator_sets_the_first_ones_before_there_is_a_structure,
    test_the_organisation_review_names_the_way_to_a_head,
    test_the_quality_manager_gets_only_positions_directly_under_the_topmost_one,
    test_the_quality_manager_never_becomes_account_admin,
    test_the_quality_managers_position_does_not_move_from_under_the_topmost_one,
    test_the_review_lists_a_quality_manager_who_stands_elsewhere,
    test_the_role_needs_a_position_directly_under_the_topmost_one,
    test_the_rule_is_for_the_quality_manager_only,
    test_the_topmost_holders_own_role_is_the_operators,
    test_with_a_structure_the_first_quality_manager_stands_under_the_topmost_one,
    test_without_a_structure_the_operator_names_no_head,
    test_without_a_structure_the_refusal_says_why,
)

# The organisation's structure (MVP-4 slice 13b; R-154, R-158): the DB-backed tests on PostgreSQL (who proposes and who
# approves, loops, one holder at a time, dates, the triggers, the operator's commands, the reads and the audit events).
from test_structure import (  # noqa: E402,F401
    bare,
    now,
    org,
    pos,
    test_a_change_names_things_that_exist,
    test_a_day_is_a_day_in_the_organisations_time_zone,
    test_a_deactivated_person_leaves_the_position_vacant_and_ends_nothing,
    test_a_deputy_is_somebody_else_with_a_last_day,
    test_a_deputy_of_the_topmost_position_does_not_decide,
    test_a_deputy_stops_counting_at_the_end_of_the_last_day,
    test_a_holder_sees_their_own_line_only,
    test_a_holding_counts_from_its_first_moment_until_its_end,
    test_a_line_that_would_make_a_loop_is_refused,
    test_a_missing_time_limit_is_refused_and_never_defaulted,
    test_a_named_time_zone_is_kept_as_it_is,
    test_a_new_topmost_position_goes_above_the_old_one,
    test_a_position_may_not_be_taken_from_under_ones_own,
    test_a_removed_holiday_no_longer_counts_and_its_row_stays,
    test_a_replacement_ends_the_current_holding_and_keeps_it,
    test_a_stored_change_that_was_altered_is_not_approved,
    test_an_account_admin_at_the_top_does_not_decide,
    test_an_inactive_proposer_is_no_longer_allowed,
    test_an_org_admin_may_not_propose_closing_a_position_under_their_own,
    test_an_org_admin_proposes_and_the_topmost_holder_approves,
    test_an_org_admin_who_stands_in_at_the_top_proposes_nothing_under_it,
    test_closed_history_cannot_be_edited_or_deleted,
    test_closing_a_position_under_somebody_elses_still_works,
    test_every_kind_of_change_is_applied,
    test_every_refusal_with_a_reason_is_audited_and_no_event_has_a_name,
    test_every_route_needs_a_fresh_step_up_and_a_person,
    test_limits_proposed_before_there_was_a_time_zone_are_proposed_again,
    test_no_period_starts_in_the_past_or_has_ended_when_it_is_approved,
    test_nobody_proposes_a_change_to_their_own_position_or_line,
    test_one_org_admin_ends_a_holding_or_a_power_at_once,
    test_only_the_topmost_holder_decides_and_never_the_proposer,
    test_overlapping_holders_are_refused,
    test_people_without_a_position_and_without_the_permission_get_nothing,
    test_self_approval_through_another_position_or_as_deputy_is_refused,
    test_standing_in_or_a_later_term_counts_as_ones_own_position,
    test_the_approver_may_not_change_their_own_second_position,
    test_the_approver_may_not_close_a_position_under_their_own_second_position,
    test_the_changes_carry_names_but_no_address,
    test_the_database_keeps_a_time_zone_with_its_limits,
    test_the_digest_the_version_and_the_state_are_checked,
    test_the_hint_follows_the_holding,
    test_the_operator_changes_the_topmost_position,
    test_the_operator_is_told_when_nobody_could_approve,
    test_the_operator_makes_the_first_structure_once,
    test_the_proposer_must_still_be_allowed_when_it_is_approved,
    test_the_segregation_review_reports_the_structure,
    test_the_service_itself_refuses_anything_but_a_person,
    test_the_structure_is_an_indented_list_and_a_vacant_position_is_marked,
    test_the_topmost_position_is_changed_only_by_the_operator,
    test_there_is_one_topmost_position,
    test_today_is_the_day_there,
    test_two_changes_that_are_each_fine_do_not_make_a_loop_together,
    test_two_proposals_for_the_same_vacant_position_give_one_holder,
    test_who_is_above_and_what_a_position_may_do,
    test_without_a_structure_nothing_can_be_proposed,
    test_without_a_time_zone_no_change_with_a_date_is_made,
)

# The simulated voice channel (MVP-3 slice 1): the same tests on PostgreSQL, against the migrated schema.
from test_voice import (  # noqa: E402,F401
    test_a_display_name_alone_is_refused_with_no_text,
    test_a_repeated_update_id_gives_one_event_and_one_work_item,
    test_a_repeated_update_through_the_cli_replays_the_receipt,
    test_a_reused_update_id_or_event_id_with_another_request_is_refused_not_replayed,
    test_a_revoked_enrolment_is_refused,
    test_a_voice_event_stores_its_synthetic_original_by_hash,
    test_an_id_enrolled_for_someone_else_is_refused,
    test_an_id_or_a_person_has_one_active_enrolment_and_the_cli_enrols_and_revokes,
    test_an_inactive_person_is_refused,
    test_an_unenrolled_id_is_refused_even_with_the_right_display_name,
    test_refused_types_and_sizes_are_refused_before_anything_is_stored,
    test_the_cli_refuses_a_display_name_alone_or_an_unenrolled_id,
    test_the_cli_sends_a_fixture_and_gets_the_same_unverified_transcript,
    test_the_simulated_recogniser_returns_the_fixture_transcript_as_unverified,
    test_voice_rows_refuse_changes_and_deletion_in_the_database,
    vx,
)

# Voice answers, the simulated speech synthesis, numerical consistency and the audio outage (MVP-3 slice 3): the same
# tests on PostgreSQL, with pg-fts.
from test_voice_answers import (  # noqa: E402,F401
    test_a_failing_tts_health_gives_the_written_response_with_a_speech_unavailable_status,
    test_a_spoken_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken,
    test_after_the_enrolment_is_revoked_the_answer_is_refused,
    test_an_unverified_transcript_is_not_answered,
    test_answering_a_spoken_approve_changes_no_approval_state,
    test_mutation_removing_the_byte_equality_check_is_caught,
    test_mutation_removing_the_r91_check_is_caught,
    test_no_synthesiser_or_a_failed_synthesis_gives_the_written_response_too,
    test_only_the_speaker_may_ask_for_the_answer,
    test_speech_that_is_not_the_checked_summary_byte_for_byte_is_held,
    test_the_answer_reaches_the_transcript_only_through_text_for_answer,
    test_the_cli_answers_a_decided_transcript_as_its_speaker,
    test_the_cross_role_case_is_filtered_as_for_typed_questions,
    test_the_same_answer_request_again_returns_the_stored_response_and_writes_nothing,
    test_the_simulated_synthesiser_records_the_exact_text_and_returns_a_placeholder_hash,
    test_the_speech_block_is_optional_and_text_responses_are_unchanged,
    test_the_speech_registry_refuses_a_synthesiser_that_is_not_simulated,
    test_the_text_sent_to_synthesis_equals_the_checked_spoken_summary_byte_for_byte,
    test_v1_to_v4_give_the_same_written_response_as_the_typed_question,
    test_v5_corrected_by_the_speaker_is_answered_from_the_corrected_words_as_g16,
    va,
)

# Read-it and explain (MVP-3 slice 4): the same tests on PostgreSQL, with pg-fts.
from test_voice_read_it import (  # noqa: E402,F401
    test_a_citation_line_not_found_in_the_written_response_is_held,
    test_a_command_is_refused_when_the_speaker_may_no_longer_read_the_source,
    test_a_command_names_the_stored_response_of_a_decided_transcript,
    test_a_repeated_command_is_synthesised_and_audited_again_and_stores_nothing,
    test_an_audio_outage_gives_the_text_with_a_speech_unavailable_status,
    test_an_explain_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken,
    test_explain_returns_the_template_summary_which_passes_the_consistency_check,
    test_free_text_containing_read_it_is_answered_as_a_question_not_read,
    test_mutation_removing_the_byte_equality_check_from_the_commands_is_caught,
    test_mutation_removing_the_consistency_check_from_explain_is_caught,
    test_mutation_taking_free_text_as_a_read_it_request_is_caught,
    test_only_the_speaker_may_ask_for_read_it_or_explain,
    test_read_it_and_explain_are_only_on_the_explicit_command,
    test_read_it_and_explain_change_no_approval_state_and_write_only_audit_events,
    test_read_it_sends_exactly_the_written_response_to_synthesis_verbatim,
    test_read_it_with_a_citation_number_sends_that_quoted_passage_with_its_citation,
    test_speech_that_is_not_the_selected_text_byte_for_byte_is_held,
    test_the_cli_reads_it_and_explains_as_the_speaker,
)

# The voice channel's degraded state and a down recogniser (MVP-3 slice 5): the same tests on PostgreSQL. The
# server-process restart test is tests/test_voice_restart_pg.py.
from test_voice_recovery import (  # noqa: E402,F401
    test_a_new_message_while_the_recogniser_is_down_is_refused_and_nothing_is_stored,
    test_a_recogniser_failing_after_its_health_check_is_503_and_stores_no_row,
    test_a_repeated_update_gets_its_stored_receipt_while_the_recogniser_is_down,
    test_any_other_outage_value_is_a_start_up_error,
    test_mutation_skipping_the_recognisers_health_check_is_caught,
    test_pending_work_can_still_be_decided_and_answered_while_both_adapters_are_down,
    test_the_app_reads_the_outage_switch_from_its_environment,
    test_the_outage_switch_is_refused_in_operational_mode,
    test_the_outage_switch_starts_the_simulated_providers_down,
    test_the_refusals_before_the_recogniser_are_unchanged_while_it_is_down,
    test_the_status_needs_a_sign_in_and_writes_nothing,
    test_the_status_reads_health_once_per_request,
    test_the_status_route_shows_each_adapter_up_or_down_and_the_effects,
    test_the_status_shows_what_is_not_configured,
    test_without_a_store_or_recogniser_the_503_says_not_configured,
    test_without_an_environment_nothing_is_down,
)

# Transcript confirmation, correction and provenance (MVP-3 slice 2): the same tests on PostgreSQL.
from test_voice_transcripts import (  # noqa: E402,F401
    no_answers,
    test_a_correction_is_a_new_immutable_version_linked_to_the_audio_hash_and_the_corrector,
    test_a_correction_must_be_new_plain_text_of_at_most_500_characters,
    test_a_decision_on_another_version_or_text_than_the_one_shown_is_refused,
    test_a_mutant_that_answers_the_latest_transcript_whatever_its_status_is_caught,
    test_a_second_version_of_the_same_number_cannot_be_written,
    test_a_spoken_approve_changes_no_approval_state,
    test_a_transcript_is_decided_once_and_the_same_request_again_writes_nothing,
    test_a_word_heard_with_low_confidence_is_asked_about,
    test_after_the_enrolment_is_revoked_the_speaker_can_no_longer_decide,
    test_confirmation_needs_every_clarification_item_acknowledged_and_nothing_else,
    test_each_voice_case_gets_its_clarification_request_with_the_receipt_and_the_view,
    test_every_transcript_view_carries_the_unverified_label_until_confirmed,
    test_nothing_is_answered_from_an_unverified_transcript,
    test_only_the_speaker_may_view_confirm_or_correct,
    test_the_clarification_rules_find_numbers_dates_amounts_names_and_approval_words,
    test_the_cli_shows_corrects_and_confirms_as_the_channel_user_id,
    test_the_text_an_answer_may_use_is_only_the_speakers_confirmed_or_corrected_version,
    test_the_voice_modules_import_no_approval_service,
)
