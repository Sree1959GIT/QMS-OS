"""The request's transaction ends before its response is sent (MVP-3 slice 5; R-120).

FastAPI runs a ``yield`` dependency of the default ``request`` scope to its end only after the response has been sent,
so ``get_session``'s commit came after the client already had its answer; the server-process restart test
(``tests/test_voice_restart_pg.py``) stopped the server in that window and a voice message whose receipt the client
had was not in the database. Every route now takes its session through ``deps.DB_SESSION`` (scope ``function``),
which commits or rolls back before the response starts.

Here: no route or dependency takes ``get_session`` any other way; on real routes the commit (a write, a recorded
refusal) or the rollback (an error) comes before the response starts; and the ordering check tells the two scopes
apart on a minimal app."""
from __future__ import annotations

import ast
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_voice import vx  # noqa: F401  (the voice fixture: enrolments, store, app)

import qms_os
from qms_os.api import deps
from qms_os.auth.testing import TestIdentityProvider
from qms_os.db import make_sessionmaker
from qms_os.models import AuditEvent

VOICE_ROUTE = "/api/v1/simulator/voice"


def _recording(app, order: list[str]):
    """The app with every response start recorded in ``order``."""
    async def wrapped(scope, receive, send):
        async def send_(msg):
            if msg["type"] == "http.response.start":
                order.append("response")
            await send(msg)
        await app(scope, receive, send_)
    return wrapped


def _watch(maker, order: list[str]):
    event.listen(maker, "after_commit", lambda _s: order.append("commit"))
    event.listen(maker, "after_rollback", lambda _s: order.append("rollback"))


def test_no_route_or_dependency_takes_get_session_except_through_db_session():
    assert deps.DB_SESSION.dependency is deps.get_session and deps.DB_SESSION.scope == "function"
    root = Path(qms_os.__file__).parent
    found = []
    for f in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "Depends"
                    and node.args and getattr(node.args[0], "id", getattr(node.args[0], "attr", None))
                    == "get_session"):
                kw = {k.arg: getattr(k.value, "value", None) for k in node.keywords}
                found.append((f.relative_to(root).as_posix(), kw.get("scope")))
    assert found == [("api/deps.py", "function")]


def test_a_write_is_committed_before_its_response_starts(vx):  # noqa: F811
    order: list[str] = []
    _watch(vx.app.state.sessionmaker, order)
    client = TestClient(_recording(vx.app, order))
    r = client.post(VOICE_ROUTE, json=vx.body(), headers={TestIdentityProvider.header: str(vx.uid["qa_auditor"])})
    assert r.status_code == 200, r.text
    assert order.index("commit") < order.index("response"), order


def test_a_refusal_is_committed_and_an_error_rolled_back_before_the_response_starts(vx):  # noqa: F811
    order: list[str] = []
    _watch(vx.app.state.sessionmaker, order)
    client = TestClient(_recording(vx.app, order))
    h = {TestIdentityProvider.header: str(vx.uid["qa_auditor"])}
    r = client.post(VOICE_ROUTE, json=vx.body(channel_user_id="799999"), headers=h)      # refused, audited
    assert r.status_code == 403
    assert order.index("commit") < order.index("response"), order
    with vx.session() as s:
        assert s.scalar(select(AuditEvent).where(AuditEvent.action == "voice.event.refused")) is not None
    order.clear()
    r = client.post(VOICE_ROUTE, json=vx.body(audio_mime="audio/mpeg"), headers=h)        # an error: 422
    assert r.status_code == 422
    assert "rollback" in order and order.index("rollback") < order.index("response"), order


def test_the_ordering_check_tells_the_two_scopes_apart(engine):
    """The check above on a minimal app: with FastAPI's default scope the response starts before the commit (the
    defect R-120 removes); with ``DB_SESSION`` the commit comes first."""
    results = {}
    for name, dep in (("default", Depends(deps.get_session)), ("db_session", deps.DB_SESSION)):
        app = FastAPI()
        app.state.sessionmaker = make_sessionmaker(engine)

        @app.get("/probe")
        def probe(s: Session = dep):
            s.execute(select(1))
            return {"ok": True}

        order: list[str] = []
        _watch(app.state.sessionmaker, order)
        assert TestClient(_recording(app, order)).get("/probe").status_code == 200
        results[name] = order.index("commit") < order.index("response")
    assert results == {"default": False, "db_session": True}
