"""Every API route declares exactly one access level (R-3): public, human, or human+step-up. A new route without a
level, an approval route without step-up, or an unexpected public route fails here."""
import os

from fastapi.routing import APIRoute

from qms_os.api import deps
from qms_os.main import create_app
from qms_os.services.common import AuthFailure

LEVELS = {
    deps.public: "public",
    deps.current_user: "human",
    deps.current_principal: "human",
    deps.step_up_user: "human+step-up",
    deps.step_up_principal: "human+step-up",
    deps.account_admin: "human+step-up",
    deps.org_admin: "human+step-up",
    deps.position_holder: "human+step-up",
    deps.structure_reader: "human+step-up",
}
# R-158: the only org routes for people who are not org admins, still with a fresh step-up (R-41)
STRUCTURE = "/api/v1/org/structure"
HOLDER_ROUTES = {("GET", STRUCTURE): deps.structure_reader,
                 ("GET", f"{STRUCTURE}/positions/{{position_id}}"): deps.structure_reader,
                 ("GET", f"{STRUCTURE}/changes"): deps.structure_reader,
                 ("POST", f"{STRUCTURE}/changes/{{change_id}}/approve"): deps.position_holder,
                 ("POST", f"{STRUCTURE}/changes/{{change_id}}/reject"): deps.position_holder}
PUBLIC = {"/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/login/recovery", "/api/v1/auth/setup",
          "/api/v1/auth/setup/confirm",
          "/api/v1/test/bootstrap"}     # test mode only (the route walk uses test mode; tests/test_test_bootstrap.py)
API_PREFIX = "/api/v1/"   # R-35: the application API lives under /api/v1 (docs/SPECIFICATION.md line 113)
# approving, rejecting, accepting, verifying, closing or deciding something needs a fresh TOTP
STEP_UP_SEGMENTS = {"approve", "reject", "accept", "verify", "acknowledge", "ma-review", "signoff", "close", "decide",
                    "opt-in"}                         # a mailbox owner's consent to a scope (R-127 A, R-142)


def _walk(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):            # FastAPI keeps included routers nested
            yield from _walk(r.original_router.routes)


def _routes():
    app = create_app(engine=_engine(), mode="test", auth_key=os.urandom(32))
    found = list(_walk(app.routes))
    assert len(found) >= 60, f"only {len(found)} API routes found; the route walk is broken"
    return found


def _engine():
    from qms_os.db import create_all, make_engine
    eng = make_engine("sqlite://")
    create_all(eng)
    return eng


def _level(route: APIRoute) -> list[str]:
    return [LEVELS[d.call] for d in route.dependant.dependencies if d.call in LEVELS]


def test_every_route_declares_exactly_one_access_level():
    missing = {f"{sorted(r.methods)} {r.path}": _level(r) for r in _routes() if len(_level(r)) != 1}
    assert missing == {}


def test_public_routes_are_exactly_the_sign_in_and_health_endpoints():
    assert {r.path for r in _routes() if _level(r) == ["public"]} == PUBLIC


def test_approval_and_admin_routes_need_step_up():
    for r in _routes():
        if r.path.rsplit("/", 1)[-1] in STEP_UP_SEGMENTS or r.path.startswith("/api/v1/admin/"):
            assert _level(r) == ["human+step-up"], r.path
        if r.path.startswith("/api/v1/admin/"):
            assert any(d.call is deps.account_admin for d in r.dependant.dependencies), r.path
        if r.path.startswith("/api/v1/org/"):          # R-41: every org route, reads included, needs step-up
            assert _level(r) == ["human+step-up"], r.path
            wanted = {HOLDER_ROUTES.get((m, r.path), deps.org_admin) for m in r.methods}
            assert {d.call for d in r.dependant.dependencies if d.call in LEVELS} == wanted, r.path


def test_every_route_is_under_api_v1():
    assert [r.path for r in _routes() if not r.path.startswith(API_PREFIX)] == []


def test_the_old_api_prefix_is_gone():
    """No compatibility alias (R-35 move): the pre-v1 paths answer 404, and the session cookie is scoped to /api/v1."""
    from fastapi.testclient import TestClient

    with TestClient(create_app(engine=_engine(), mode="test", auth_key=os.urandom(32))) as c:
        assert c.get("/api/health").status_code == 404
        assert c.get("/api/v1/health").status_code == 200


def test_401_reasons_do_not_reveal_account_state():
    """R-7: the reason says what the caller must do, never whether an account exists, is locked or disabled."""
    assert set(AuthFailure.MESSAGES) == {"not_authenticated", "session_expired", "step_up_required",
                                         "totp_reenrollment_required", "invalid_credentials", "invalid_link"}
    assert not any(w in m for m in AuthFailure.MESSAGES.values() for w in ("locked", "disabled", "unknown", "exist"))
