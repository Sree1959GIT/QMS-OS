"""The test-only bootstrap for the browser end-to-end tests (MVP-1 slice 10b; ADR 0007, R-71).

It exists in test mode only: in demo and operational mode the route is not registered and answers 404. Mutation
demonstration (2026-10-21, scratch run, not committed): M-10b-1, the ``if policy_ctx.mode is Mode.TEST`` guard in
``main.create_app`` replaced by ``if True``: 3 tests fail (not registered, for demo and operational; no environment
variable). M-10b-2, the route's own mode check removed as well: 5 fail (the two 404 tests too). The first run of
M-10b-1 passed, because the route walk did not descend into included routers; ``_walk`` fixes that and asserts it
finds the sign-in route.

The optional ``role`` (slice step 10f) and ``delegation`` (MVP-3 slice 8, R-123) are checked here in the same way:
outside test mode a request with either creates nothing. Mutation demonstration for the role (2026-10-21, scratch
run, not committed): M-10f-1, both guards removed again (the registration ``if True`` and the route's own check
deleted): the absent-outside-test tests fail, the role tests among them. For the delegation (2026-12-12, scratch
run): the option ignored, and a lax ``bool`` in place of ``StrictBool``, each caught.
"""
from __future__ import annotations

import os

import pytest
import test_auth as TA
from conftest import write_test_key
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select

from qms_os.auth import totp as T
from qms_os.auth.keys import KEY_ENV
from qms_os.auth.permissions import holds_org_admin
from qms_os.documents.service import has_delegation
from qms_os.main import create_app
from qms_os.models import AuditEvent, Delegation, User, UserCredential

BOOTSTRAP = "/api/v1/test/bootstrap"


def _walk(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):            # FastAPI keeps included routers nested
            yield from _walk(r.original_router.routes)


def _paths(app) -> set[str]:
    paths = {r.path for r in _walk(app.routes)}
    assert "/api/v1/auth/login" in paths, "the route walk found no included routes"
    return paths


@pytest.fixture
def h(engine):
    return TA.Harness(engine)


@pytest.fixture
def demo_app(engine):
    return create_app(engine=engine, mode="demo", auth_key=os.urandom(32))


@pytest.fixture
def operational_app(op):
    op.write()
    return op.start().app


@pytest.fixture(params=["demo", "operational"])
def other_mode_app(request):
    return request.getfixturevalue(f"{request.param}_app")


def test_the_bootstrap_route_is_not_registered_outside_test_mode(other_mode_app):
    assert BOOTSTRAP not in _paths(other_mode_app)


def test_the_bootstrap_answers_404_outside_test_mode(other_mode_app):
    """Not found; a POST may also get 405 from the static UI mount when ``apps/admin-web/dist`` exists (the mount
    serves GET only). Either way nothing is created."""
    c = TestClient(other_mode_app, base_url="https://testserver")
    r = c.post(BOOTSTRAP)
    assert r.status_code in (404, 405) and "totp_secret" not in r.text
    assert c.get(BOOTSTRAP).status_code == 404
    with other_mode_app.state.sessionmaker() as s:
        assert s.scalar(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")) is None


def test_no_environment_variable_adds_the_route(engine, tmp_path):
    """Only the mode decides; a demo app started with an extra environment entry still has no bootstrap."""
    env = {KEY_ENV: str(write_test_key(tmp_path / "auth.key")), "QMS_TEST_BOOTSTRAP": "1"}
    assert BOOTSTRAP not in _paths(create_app(engine=engine, mode="demo", env=env))


def test_in_test_mode_it_creates_a_synthetic_org_admin_who_can_sign_in(h):
    c = h.client()
    r = c.post(BOOTSTRAP)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"email", "password", "totp_secret"}
    assert body["email"].endswith("@fixture-org.example") and len(body["password"]) >= 15
    with h.db() as s:
        user = s.scalar(select(User).where(User.email == body["email"]))
        assert user is not None and holds_org_admin(s, user.id)
        assert s.get(UserCredential, user.id).status == "active"
    h.now.tick()
    login = c.post("/api/v1/auth/login", json={"email": body["email"], "password": body["password"],
                                               "code": T.code_at(body["totp_secret"], h.now())})
    assert login.status_code == 200
    assert c.get("/api/v1/org/departments").status_code == 200       # org admin with a fresh step-up


def test_each_call_creates_a_different_account(h):
    c = h.client()
    first, second = c.post(BOOTSTRAP).json(), c.post(BOOTSTRAP).json()
    assert first["email"] != second["email"] and first["totp_secret"] != second["totp_secret"]


def test_the_audit_event_records_no_password_or_secret(h):
    body = h.client().post(BOOTSTRAP).json()
    with h.db() as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")).all()
    assert len(events) == 1 and events[0].channel == "test"
    text = repr(events[0].detail)
    assert body["password"] not in text and body["totp_secret"] not in text


# ---------- the optional QMS role (slice step 10f) ----------

def test_the_role_option_creates_nothing_outside_test_mode(other_mode_app):
    c = TestClient(other_mode_app, base_url="https://testserver")
    r = c.post(BOOTSTRAP, json={"role": "MA"})
    assert r.status_code in (404, 405) and "totp_secret" not in r.text
    with other_mode_app.state.sessionmaker() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None
        assert s.scalar(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")) is None


def test_in_test_mode_the_account_can_hold_another_qms_role(h):
    c = h.client()
    ma = c.post(BOOTSTRAP, json={"role": "MA"}).json()
    default = c.post(BOOTSTRAP).json()
    with h.db() as s:
        roles = {u.email: u.role for u in s.scalars(select(User).where(User.email.like("e2e-%")))}
        assert roles == {ma["email"]: "MA", default["email"]: "VIEWER"}
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")
                           .order_by(AuditEvent.id)).all()
        assert [e.detail["role"] for e in events] == ["MA", "VIEWER"]
        assert all(holds_org_admin(s, s.scalar(select(User.id).where(User.email == e))) for e in roles)


@pytest.mark.parametrize("body", [{"role": "ROOT"}, {"role": "ma"}, {"role": "MA", "permission": "account_admin"}])
def test_an_unknown_role_or_any_other_field_is_refused(h, body):
    c = h.client()
    assert c.post(BOOTSTRAP, json=body).status_code == 422
    with h.db() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None


# ---------- the optional declared delegation (MVP-3 slice 8, R-123) ----------

def test_the_delegation_option_creates_nothing_outside_test_mode(other_mode_app):
    c = TestClient(other_mode_app, base_url="https://testserver")
    r = c.post(BOOTSTRAP, json={"role": "MA", "delegation": True})
    assert r.status_code in (404, 405) and "totp_secret" not in r.text
    with other_mode_app.state.sessionmaker() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None
        assert s.scalar(select(Delegation)) is None


def test_in_test_mode_the_delegation_option_declares_one_delegation_to_the_managing_director(h):
    c = h.client()
    delegated = c.post(BOOTSTRAP, json={"role": "MA", "delegation": True}).json()
    plain = c.post(BOOTSTRAP, json={"role": "MA"}).json()
    with h.db() as s:
        ids = {u.email: u.id for u in s.scalars(select(User).where(User.email.like("e2e-%")))}
        md = s.scalars(select(User).where(User.role == "MD")).all()
        rows = s.scalars(select(Delegation)).all()
        assert [(d.from_user_id, d.to_user_id) for d in rows] == [(ids[delegated["email"]], md[0].id)]
        assert rows[0].ends_at > rows[0].starts_at
        assert not has_delegation(s, ids[plain["email"]]) and has_delegation(s, ids[delegated["email"]])
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")
                           .order_by(AuditEvent.id)).all()
        assert [e.detail["delegation"] for e in events] == [True, False]


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_the_delegation_option_takes_only_true_or_false(h, value):
    assert h.client().post(BOOTSTRAP, json={"role": "MA", "delegation": value}).status_code == 422
    with h.db() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None
        assert s.scalar(select(Delegation)) is None


# ---------- the optional holder of the topmost position (MVP-4 slice 13b, R-158) ----------

def test_the_topmost_option_creates_nothing_outside_test_mode(other_mode_app):
    c = TestClient(other_mode_app, base_url="https://testserver")
    r = c.post(BOOTSTRAP, json={"topmost": True})
    assert r.status_code in (404, 405) and "totp_secret" not in r.text
    with other_mode_app.state.sessionmaker() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None


def test_the_topmost_option_makes_the_holder_and_no_org_admin(h):
    from qms_os.structure import operator as OP
    from qms_os.structure import rules as R
    from qms_os.timeutil import utcnow

    c = h.client()
    assert c.post(BOOTSTRAP, json={"topmost": True}).status_code == 422          # there is no structure yet
    with h.db() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None
        OP.first_structure(s, {"positions": [{"key": "t", "title": "Position T", "department": None, "above": None,
                                              "step_limit_days": None, "holder": None, "powers": []}]})
        s.commit()
    made = c.post(BOOTSTRAP, json={"topmost": True}).json()
    with h.db() as s:
        uid = s.scalar(select(User.id).where(User.email == made["email"]))
        assert R.holder(s, R.topmost(s).id, utcnow()).person_id == uid and not holds_org_admin(s, uid)
        e = s.scalars(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")).one()
        assert e.detail["permission"] is None
    assert c.post(BOOTSTRAP, json={"topmost": "yes"}).status_code == 422


# ---------- the optional account admin (MVP-4 slice 14a, R-160) ----------

def test_the_account_admin_option_creates_nothing_outside_test_mode(other_mode_app):
    c = TestClient(other_mode_app, base_url="https://testserver")
    r = c.post(BOOTSTRAP, json={"account_admin": True})
    assert r.status_code in (404, 405) and "totp_secret" not in r.text
    with other_mode_app.state.sessionmaker() as s:
        assert s.scalar(select(User).where(User.email.like("e2e-%"))) is None


def test_the_account_admin_option_makes_an_account_admin_and_no_org_admin(h):
    c = h.client()
    made = c.post(BOOTSTRAP, json={"account_admin": True}).json()
    with h.db() as s:
        user = s.scalar(select(User).where(User.email == made["email"]))
        assert user.platform_role == "account_admin" and not holds_org_admin(s, user.id)
        e = s.scalars(select(AuditEvent).where(AuditEvent.action == "test.bootstrap_account")).one()
        assert e.detail["permission"] is None
    assert c.post(BOOTSTRAP, json={"account_admin": 1}).status_code == 422
