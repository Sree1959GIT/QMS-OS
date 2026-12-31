"""The configuration of a live connector and its versions (MVP-4 slices 13 and 14a; ADR 0011 (e); R-130, R-153, R-160).
Mode ``test``: synthetic people, one synthetic mail connector, ``.example`` addresses and hosts only.

Here: what may be named, the exact digest, a changed configuration, secrets that are never repeated, the network and the
step-up, with the exit criteria of slice 13 that still hold:
- proposed by one person and refused for the same person (``self``); approved by another with a fresh step-up against
  the exact digest: ``test_another_person_approves_the_exact_digest``, ``test_every_action_needs_a_fresh_step_up``,
  ``test_a_missing_or_old_step_up_is_refused_with_a_real_sign_in``, ``test_a_wrong_digest_is_refused``,
  ``test_the_digest_covers_every_field_the_version_and_the_connector``;
- "a changed configuration needs a new approval": ``test_a_changed_configuration_needs_a_new_approval``;
- "the provider registry still refuses `live` model adapters":
  ``test_an_approval_does_not_open_the_provider_registry_to_live_adapters``.

Who approves, up the reporting line, and what time and lost rights do is in ``tests/test_connection_approval.py``; the
concurrent decisions are in ``tests/test_postgres.py``. The structure is in ``connection_support.py``: ``it_head``
proposes, ``hr_head`` approves first, then ``md``.
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import socket
from pathlib import Path

import pytest
import test_auth as TA
from connection_support import ADMIN_BASE, BASE, CHIEF, CONFIG, IT, IT2, TOP, Connections, refused, set_clock, set_up
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

import qms_os
from qms_os.connectors import service as CS
from qms_os.db import make_sessionmaker
from qms_os.fixtures import USERS
from qms_os.models import AuditEvent, AuthSession, ConnectorVersion, OrgPosition, User
from qms_os.providers.contract import EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError, ProviderRegistry
from qms_os.providers.simulated import SimulatedProvider
from qms_os.services.common import Forbidden

STALE = {"X-Test-Step-Up": "stale"}
VERSIONS = f"{ADMIN_BASE}/versions"
KEPT = ("config_json", "digest", "version", "connector", "proposed_by_id", "proposed_at", "proposer_position_id",
        "calendar_json")


@pytest.fixture
def dcx(api, engine, monkeypatch):
    c = Connections(api, engine, set_clock(monkeypatch))
    c.write(set_up)
    return c


def config(**changes) -> dict:
    return {**CONFIG, **changes}


def body(dcx, configuration, expected=0) -> dict:
    return {"position_id": dcx.pos("i"), "expected_version": expected, "configuration": configuration}


def propose(dcx, **changes) -> dict:
    return dcx.propose(**changes)


def rows(engine) -> list[dict]:
    with make_sessionmaker(engine)() as s:
        return [{c.name: getattr(v, c.name) for c in ConnectorVersion.__table__.columns}
                for v in s.scalars(select(ConnectorVersion).order_by(ConnectorVersion.id))]


def events(engine) -> list[AuditEvent]:
    with make_sessionmaker(engine)() as s:
        return list(s.scalars(select(AuditEvent).where(AuditEvent.action.startswith("connector_version."))
                              .order_by(AuditEvent.id)))


def call(person, method, url, given):
    return person.get(url) if method == "get" else person.post(url, given)


# ---------- the exit: two people, a fresh step-up, the exact digest ----------

def test_the_person_who_proposed_it_may_not_approve_it(dcx, engine):
    v = propose(dcx)
    refused(dcx.act("approve", v, IT), 403, "self")
    refused(dcx.act("approve", v, IT, digest="0" * 64), 403, "self")    # whatever digest they send
    assert [r["status"] for r in rows(engine)] == ["proposed"]
    e = events(engine)[-1]
    assert (e.action, e.actor_id, e.entity_id) == ("connector_version.refused", dcx.users[IT], v["id"])
    assert e.detail == {"reason": "self", "attempted": "approve"}


def test_another_person_approves_the_exact_digest(dcx, engine):
    v = propose(dcx)
    seen = dcx.waiting(CHIEF)["decide"][0]
    assert seen["configuration"] == CONFIG and seen["digest"] == v["digest"]
    after = dcx.done("approve", v)
    assert (after["status"], after["proposed_by_id"], after["approved_by_id"]) == ("approved", dcx.users[IT],
                                                                                  dcx.users[CHIEF])
    assert after["configuration"] == CONFIG and after["digest"] == v["digest"]
    assert after["approved_at"] and after["ended_at"] is None and after["ended_by_id"] is None
    assert dcx.overview(IT2)["approved_version"] == 1
    assert [(e.action, e.actor_id, e.actor_kind, e.channel) for e in events(engine)] == [
        ("connector_version.proposed", dcx.users[IT], "human", "test"),
        ("connector_version.approved", dcx.users[CHIEF], "human", "test")]


def steps(pos: int, digest: str):
    """Propose, approve, activate and revoke, in turn: who, where, what and the status afterwards."""
    return ((IT, VERSIONS, {"position_id": pos, "expected_version": 0, "configuration": CONFIG}, "proposed"),
            (CHIEF, f"{BASE}/mail/versions/1/approve", {"digest": digest}, "approved"),
            (IT, f"{VERSIONS}/1/activate", {"digest": digest}, "active"),
            (IT, f"{VERSIONS}/1/revoke", None, "revoked"))


def test_every_action_needs_a_fresh_step_up(dcx, engine):
    """Refused with a stale step-up and nothing written, then the same request by the same person with a fresh one goes
    through. The reads need one too."""
    for who, url, given, state in steps(dcx.pos("i"), CS._digest("mail", 1, CONFIG)):
        before = rows(engine), len(events(engine))
        stale = dcx.as_(who)
        stale.h = stale.h | STALE
        refused(stale.post(url, given), 401, "step_up_required")
        refused(stale.get(ADMIN_BASE), 401, "step_up_required")
        refused(stale.get(BASE), 401, "step_up_required")
        assert (rows(engine), len(events(engine))) == before, url
        r = dcx.as_(who).post(url, given)
        assert r.status_code == 200 and r.json()["state"] == state, r.text


def test_a_missing_or_old_step_up_is_refused_with_a_real_sign_in(engine):
    """The same actions through the real sign-in: a session that never gave an authenticator code, one that gave it more
    than five minutes ago, and then the same request after a new code."""
    h = TA.Harness(engine)
    first = h.bootstrap()
    people = {IT: h.onboard(first, IT), CHIEF: h.onboard(first, CHIEF)}
    with h.db() as s:
        set_up(s, accounts=(TOP,), admins=(IT,))
        pos = s.scalar(select(OrgPosition.id).where(OrgPosition.title == "Position I"))
        s.commit()
    for who, url, given, state in steps(pos, CS._digest("mail", 1, CONFIG)):
        p = people[who]
        assert p.login().status_code == 200
        before = rows(engine), len(events(engine))
        h.now.tick(minutes=6)
        refused(p.post(url, given), 401, "step_up_required")
        with h.db() as s:
            s.execute(update(AuthSession).values(mfa_at=None))
            s.commit()
        refused(p.post(url, given), 401, "step_up_required")
        assert (rows(engine), len(events(engine))) == before, url
        assert p.post("/api/v1/auth/step-up", {"code": p.code()}).status_code == 200
        r = p.post(url, given)
        assert r.status_code == 200 and r.json()["state"] == state, r.text


@pytest.mark.parametrize("wrong", ["other-version", "upper-case", "empty", "zeros", "short"])
def test_a_wrong_digest_is_refused(dcx, engine, wrong):
    v = propose(dcx)
    given = {"other-version": hashlib.sha256(b"another configuration").hexdigest(), "upper-case": v["digest"].upper(),
             "empty": "", "zeros": "0" * 64, "short": v["digest"][:-1]}[wrong]
    refused(dcx.act("approve", v, digest=given), 409, "digest_mismatch")
    assert [r["status"] for r in rows(engine)] == ["proposed"]
    assert events(engine)[-1].detail == {"reason": "digest_mismatch", "attempted": "approve"}


def test_a_digest_that_is_missing_too_long_or_not_text_is_refused(dcx, engine):
    v = propose(dcx)
    for who, url in ((CHIEF, f"{BASE}/mail/versions/1/approve"), (IT, f"{VERSIONS}/1/activate")):
        for given in ({}, {"digest": None}, {"digest": 1}, {"digest": v["digest"] + "0"}):
            assert dcx.as_(who).post(url, given).status_code == 422, given
    assert [r["status"] for r in rows(engine)] == ["proposed"]


def test_the_digest_covers_every_field_the_version_and_the_connector(dcx, engine):
    base = CS._digest("mail", 1, CONFIG)
    content = {"schema": "connector-config/1", "connector": "mail", "version": 1, "configuration": CONFIG}
    assert base == hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False).encode()).hexdigest()
    other = {"provider": "x", "mode": "live", "mailbox": "other@fixture-org.example", "scopes": ["mail-send"],
             "egress_hosts": ["pop.fixture-mail.example"], "secret_ref": "other-mail-secret"}
    assert set(other) == CS.FIELDS == set(CONFIG)
    digests = [CS._digest("mail", 1, {**CONFIG, k: v}) for k, v in other.items()]
    digests += [CS._digest("mail", 2, CONFIG), CS._digest("other", 1, CONFIG), base]
    assert len(set(digests)) == len(digests)
    assert propose(dcx)["digest"] == base


def test_a_stored_configuration_that_no_longer_matches_its_digest_is_never_approved_or_used(dcx, engine):
    """Only the database can do this (no code writes to a proposed configuration): everything then fails closed."""
    v = propose(dcx)
    changed = json.dumps(config(mailbox="other@fixture-org.example"), sort_keys=True, separators=(",", ":"))

    def store(text_: str) -> None:
        with make_sessionmaker(engine)() as s:
            s.execute(update(ConnectorVersion).values(config_json=text_))
            s.commit()
    kept = rows(engine)[0]["config_json"]
    store(changed)
    shown = dcx.see(v)
    assert shown["digest"] != v["digest"]                              # the digest shown is of what is stored now
    refused(dcx.act("approve", v), 409, "digest_mismatch")
    refused(dcx.act("approve", shown), 409, "digest_mismatch")
    store(kept)
    dcx.done("approve", v)
    store(changed)
    for given in (v, shown):
        refused(dcx.activate(given), 409, "digest_mismatch")
    store(kept)
    assert dcx.activate(v).status_code == 200 and dcx.usable() == 1
    store(changed)
    assert dcx.usable() is None


# ---------- the exit: a changed configuration needs a new approval ----------

@pytest.mark.parametrize("change", [{"mailbox": "other@fixture-org.example"},
                                    {"egress_hosts": ["imap.fixture-mail.example", "login.fixture-mail.example"]},
                                    {"secret_ref": "other-mail-secret"}])
def test_a_changed_configuration_needs_a_new_approval(dcx, engine, change):
    one = dcx.in_use()
    first = rows(engine)[0]
    two = propose(dcx, **change)
    assert two["digest"] != one["digest"] and two["status"] == "proposed"
    assert {k: rows(engine)[0][k] for k in KEPT} == {k: first[k] for k in KEPT}      # a new version, not an edit
    assert dcx.usable() == 1
    refused(dcx.act("approve", two, digest=one["digest"]), 409, "digest_mismatch")   # the earlier digest does not do
    refused(dcx.act("approve", two, IT), 403, "self")
    dcx.done("approve", two)
    old, new = rows(engine)
    assert (old["status"], old["ended_by_id"], new["status"]) == ("superseded", dcx.users[CHIEF], "approved")
    assert old["ended_at"] == new["approved_at"] and dcx.usable() is None
    kept = (*KEPT, "approved_by_id", "approved_at", "activated_at")
    assert {k: old[k] for k in kept} == {k: first[k] for k in kept}
    assert [e.action.split(".")[1] for e in events(engine)][-2:] == ["superseded", "approved"]
    assert events(engine)[-2].detail == {"connector": "mail", "version": 1, "digest": one["digest"], "by_version": 2}
    assert events(engine)[-1].detail["supersedes"] == 1


def test_the_same_configuration_proposed_again_is_a_new_version_with_its_own_digest(dcx):
    one = dcx.in_use()
    two = propose(dcx)
    assert two["configuration"] == one["configuration"] and two["digest"] != one["digest"]


def test_a_refused_approval_leaves_the_earlier_one_in_force(dcx, engine, monkeypatch):
    """Superseding and approving are one transaction: when the approval fails after the earlier one was superseded, the
    earlier one is still in use."""
    from fastapi.testclient import TestClient

    dcx.in_use()
    two = propose(dcx)
    real = CS.log

    def fail(s, admin, action, *a, **kw):
        if action == "connector_version.approved":
            raise RuntimeError("stopped before the end")
        real(s, admin, action, *a, **kw)
    monkeypatch.setattr(CS, "log", fail)
    client = TestClient(dcx.as_(CHIEF).c.app, raise_server_exceptions=False)
    r = client.post(f"{BASE}/mail/versions/2/approve", json={"digest": two["digest"]}, headers=dcx.as_(CHIEF).h)
    assert r.status_code == 500
    assert [x["status"] for x in rows(engine)] == ["approved", "proposed"] and dcx.usable() == 1


def test_a_proposal_names_the_version_it_follows(dcx, engine):
    a = dcx.as_(IT)
    for expected in (1, -1, 7):
        refused(a.post(VERSIONS, body(dcx, CONFIG, expected)), 409, "stale_version")
    assert events(engine)[-1].detail == {"reason": "stale_version", "attempted": "propose"}
    propose(dcx)
    refused(a.post(VERSIONS, body(dcx, CONFIG)), 409, "stale_version")
    for bad in ("1", 1.0, True, None):
        assert a.post(VERSIONS, body(dcx, CONFIG, bad)).status_code == 422, bad
        assert a.post(VERSIONS, body(dcx, CONFIG, 1) | {"position_id": bad}).status_code == 422, bad
    assert [r["version"] for r in rows(engine)] == [1]


# ---------- who ----------

def test_only_account_admins_may_use_the_admin_routes(dcx, engine):
    v = propose(dcx)
    calls = [("get", ADMIN_BASE, None), ("post", VERSIONS, body(dcx, CONFIG, 1)),
             ("post", f"{VERSIONS}/1/activate", {"digest": v["digest"]}), ("post", f"{VERSIONS}/1/revoke", None)]
    before = rows(engine), len(events(engine))
    for _, local, *_ in USERS:
        if local in (IT, IT2):
            continue
        for c in calls:
            assert call(dcx.as_(local), *c).status_code == 403, (local, c[1])
    for method, url, given in calls:
        c = dcx.as_(IT).c
        r = c.get(url) if method == "get" else c.post(url, json=given or {})
        assert r.status_code == 401, url
    with make_sessionmaker(engine)() as s:
        s.get(User, dcx.users[IT2]).platform_role = "none"
        s.commit()
    for c in calls:                                                     # an admin who lost the role
        assert call(dcx.as_(IT2), *c).status_code == 403, c[1]
    assert (rows(engine), len(events(engine))) == before


def test_the_service_refuses_anyone_but_a_signed_in_account_admin(dcx, engine):
    v, pos = propose(dcx), dcx.pos("i")
    with make_sessionmaker(engine)() as s:
        admin, other = s.get(User, dcx.users[IT]), s.get(User, dcx.users["eng_head"])

        def each(who):
            for fn in (lambda: CS.propose(s, who, "mail", position_id=pos, expected_version=1, configuration=CONFIG),
                       lambda: CS.activate(s, who, "mail", 1, digest=v["digest"])):
                with pytest.raises(Forbidden):
                    fn()
        for kind in ("agent", "telegram", "system", None):
            s.info["actor_kind"] = kind
            each(admin)
        s.info["actor_kind"] = "human"
        each(other)
        each(None)
        admin.active = False
        each(admin)
        s.rollback()
    assert [r["status"] for r in rows(engine)] == ["proposed"]


def test_an_unknown_connector_or_version_is_not_found(dcx, engine):
    v = propose(dcx)
    a, b, digest = dcx.as_(IT), dcx.as_(CHIEF), {"digest": v["digest"]}
    for connector in ("sim-mail", "MAIL", "graph", "calendar"):
        base = f"/api/v1/admin/connectors/{connector}"
        assert a.get(base).status_code == 404
        assert a.post(f"{base}/versions", body(dcx, CONFIG)).status_code == 404
        assert a.post(f"{base}/versions/1/activate", digest).status_code == 404
        assert a.post(f"{base}/versions/1/revoke").status_code == 404
        assert b.post(f"{BASE}/{connector}/versions/1/approve", digest).status_code == 404
    for n in (0, 2, -1, 10**30):
        assert a.post(f"{VERSIONS}/{n}/activate", digest).status_code == 404
        assert a.post(f"{VERSIONS}/{n}/revoke").status_code == 404
        for what in ("approve", "confirm", "resume", "revoke"):
            assert b.post(f"{BASE}/mail/versions/{n}/{what}", digest).status_code == 404


# ---------- what may be named ----------

def _refusal_of(dcx, engine, caplog, configuration, needles) -> str:
    """The refused proposal: 422, nothing stored, and none of ``needles`` in the response, the log or the audit."""
    with make_sessionmaker(engine)() as s:
        last = s.scalar(select(AuditEvent.id).order_by(AuditEvent.id.desc()).limit(1)) or 0
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        r = dcx.as_(IT).post(VERSIONS, body(dcx, configuration))
    assert r.status_code == 422, r.text
    with make_sessionmaker(engine)() as s:
        audit = json.dumps([[e.action, e.entity, e.detail] for e in s.scalars(select(AuditEvent)
                                                                              .where(AuditEvent.id > last))])
    for needle in needles:
        assert needle not in r.text and needle not in caplog.text and needle not in audit, needle
    assert rows(engine) == []
    return r.json()["detail"]


# built here from parts, so that no line of this file looks like a secret to a scanner
SECRET_LIKE = {
    "api-key": "sk-" + "a1B2c3D4e5F6g7H8" * 2, "token": "gh" + "p_" + "Zy9Xw8Vu7Ts6" * 3,
    "cloud-key-id": "AK" + "IA" + "QWERTYUIOPASDFGH", "hex": "0123456789abcdef" * 2, "jwt": "ey" + "J0eXAi.e30.c2ln",
    "pem": "-----BEGIN " + "PRIVATE KEY-----", "url": "https://user:pw@vault.fixture-org.example/mail",
    "base64": "cGFzc3dvcmQgZml4dHVyZQ==", "passphrase": "correct-horse-battery-staple", "word": "swordfish",
    "assignment": "password=swordfish", "path": "/run/secrets/mail", "with-digits": "test-mail1-secret",
    "upper-case": "Test-mail-secret", "spaces": "test mail secret", "underscore": "test_mail_secret",
    "too-many-words": "one-two-three-four-secret", "long-word": "abcdefghijklm-secret", "one-letter": "a-secret",
    "ending-only": "secret", "newline": "test-mail-secret\n", "leading-space": " test-mail-secret",
    "after-the-ending": "test-mail-secret-swordfish", "non-ascii": "t\u00e9st-mail-secret"}


@pytest.mark.parametrize("name", SECRET_LIKE)
def test_a_secret_like_reference_is_refused_and_never_echoed(dcx, engine, caplog, name):
    value = SECRET_LIKE[name]
    # the message itself ends in "-secret": these are looked for by the part before it ("secret" alone cannot be)
    part = {"newline": "test-mail", "leading-space": "test-mail", "ending-only": "secret_ref_value"}.get(name, value)
    needles = {part, json.dumps(part)[1:-1], part.upper()}
    detail = _refusal_of(dcx, engine, caplog, config(secret_ref=value), needles)
    assert detail.startswith("secret_ref must be the secret's short name, never its value")


@pytest.mark.parametrize("value", [None, 7, True, ["test-mail-secret"], {"value": "swordfish"}, ""])
def test_a_reference_that_is_not_text_is_refused(dcx, engine, caplog, value):
    _refusal_of(dcx, engine, caplog, config(secret_ref=value), ["swordfish"])


@pytest.mark.parametrize("ref", ["mail-secret", "test-mail-secret", "test-mail-read-secret"])
def test_a_reference_in_the_one_form_is_kept_as_it_is_and_never_looked_up(dcx, engine, ref, monkeypatch):
    monkeypatch.setenv(ref, "swordfish")
    monkeypatch.setenv(ref.upper().replace("-", "_"), "swordfish")
    r = dcx.as_(IT).post(VERSIONS, body(dcx, config(secret_ref=ref)))
    assert r.status_code == 200 and r.json()["configuration"]["secret_ref"] == ref and "swordfish" not in r.text


@pytest.mark.parametrize("host", ["*.fixture-mail.example", "*", "imap.*.example", "192.0.2.10", "2001:db8::1",
                                  "[2001:db8::1]", "127.0.0.1", "3221225994", "https://imap.fixture-mail.example",
                                  "imap.fixture-mail.example/path", "imap.fixture-mail.example:993",
                                  "user@imap.fixture-mail.example", "imap.fixture-mail.example.", "example",
                                  "localhost", "imap.fixture-mail.com", "imap.fixture-mail.example.com",
                                  "IMAP.fixture-mail.example", "-imap.fixture-mail.example", "imap_a.example",
                                  "imap..example", "imap.fixture-mail.example\n", " imap.fixture-mail.example",
                                  "im\u0430p.fixture-mail.example", "a" * 64 + ".example", "a." * 124 + "example", "",
                                  None, 1, ["imap.fixture-mail.example"]])
def test_an_egress_host_is_one_exact_host_name(dcx, engine, caplog, host):
    needles = [host] if isinstance(host, str) and len(host) > 8 else []
    detail = _refusal_of(dcx, engine, caplog, config(egress_hosts=["login.fixture-mail.example", host]), needles)
    assert detail.startswith("each egress host must be one exact")


def test_the_egress_hosts_are_one_to_five_distinct_names_and_their_order_does_not_matter(dcx, engine, caplog):
    host = "imap.fixture-mail.example"
    for bad in ([], host, None, {"host": host}, [host, host], [f"h{i}.example" for i in range(6)]):
        assert "egress" in _refusal_of(dcx, engine, caplog, config(egress_hosts=bad), [])
    hosts = [f"h{i}.example" for i in range(5)]
    assert propose(dcx, egress_hosts=hosts[::-1])["configuration"]["egress_hosts"] == hosts


@pytest.mark.parametrize("change", [
    {"provider": "graph"}, {"provider": "Gmail"}, {"provider": "imap"}, {"provider": "sim-local"}, {"provider": None},
    {"mode": "live"}, {"mode": "simulated"}, {"mode": None},
    {"scopes": []}, {"scopes": ["mail-send"]}, {"scopes": ["mail-read", "mail-send"]}, {"scopes": "mail-read"},
    {"scopes": ["mail-read", "mail-read"]}, {"scopes": None},
    {"mailbox": "intake@fixture-org.com"}, {"mailbox": "Intake@fixture-org.example"},
    {"mailbox": "fixture-org.example"}, {"mailbox": "a@b.example, c@d.example"},
    {"mailbox": "Intake <a@b.example>"}, {"mailbox": "a@b.example\n"},
    {"mailbox": "*@fixture-org.example"}, {"mailbox": "a@" + "b." * 97 + "example"}, {"mailbox": None}])
def test_only_the_synthetic_mail_connector_read_only_in_mode_test_may_be_named(dcx, engine, caplog, change):
    (field, value), = change.items()
    needles = [value] if isinstance(value, str) and value not in ("live", "imap", "mail-read") else []
    assert _refusal_of(dcx, engine, caplog, config(**change), needles).startswith(field)


@pytest.mark.parametrize("change", [{"provider": "gmail"}, {"scopes": ["gmail.readonly"]}])
def test_each_provider_takes_its_own_read_only_scope_only(dcx, engine, caplog, change):
    """``gmail`` since slice 14b (R-161); each half of its configuration alone is refused."""
    assert _refusal_of(dcx, engine, caplog, config(**change), []).startswith("scopes")


def test_the_configuration_has_exactly_its_fields_and_an_unknown_one_is_not_echoed(dcx, engine, caplog):
    for field in CONFIG:
        _refusal_of(dcx, engine, caplog, {k: v for k, v in CONFIG.items() if k != field}, [])
    _refusal_of(dcx, engine, caplog, config(secret_value="swordfish"), ["swordfish", "secret_value"])
    _refusal_of(dcx, engine, caplog, config(**{"swordfish-key": 1}), ["swordfish"])
    for bad in (None, [], "swordfish", 3, [CONFIG]):
        _refusal_of(dcx, engine, caplog, bad, ["swordfish"])
    r = dcx.as_(IT).post(VERSIONS, body(dcx, CONFIG, "swordfish"))
    assert r.status_code == 422 and "swordfish" not in r.text
    r = dcx.as_(IT).c.post(VERSIONS, content='{"position_id": 1, "expected_version": 0, "configuration": swordfish}',
                          headers=dcx.as_(IT).h | {"content-type": "application/json"})
    assert r.status_code == 422 and "swordfish" not in r.text


# ---------- it connects to nothing ----------

def test_nothing_opens_a_network_connection(dcx, engine, monkeypatch):
    """Through the routes, where the test client's own event loop may use a loopback pair (Windows): nothing else may
    connect or look up a name."""
    seen: list = []

    def refuse(*a, **kw):
        seen.append(a[-1:])
        raise AssertionError("a connector action opened a network connection or looked up a host")
    real = socket.socket.connect

    def loopback_only(sock, address):
        return real(sock, address) if address[0] == "127.0.0.1" and address[1] != 443 else refuse(address)
    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    v = dcx.in_use()
    dcx.account(CHIEF, False)
    dcx.account(CHIEF, True)
    dcx.done("resume", v)
    assert dcx.waiting()["in_force"] and dcx.usable() == 1
    dcx.done("reject", propose(dcx))
    assert dcx.revoke(v).status_code == 200
    assert [r["status"] for r in rows(engine)] == ["revoked", "rejected"] and seen == []


def _imports(path: Path) -> set[str]:
    """Every module name a file imports, absolute, relative ones resolved against its own package."""
    package = ["qms_os", *path.relative_to(Path(qms_os.__file__).parent).parts[:-1]]
    out: set[str] = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = package[:len(package) - n.level + 1] if n.level else []
            module = ".".join([*base, *([n.module] if n.module else [])])
            out |= {module} | {f"{module}.{a.name}" for a in n.names}
    return out


def test_the_module_imports_nothing_that_connects_and_only_its_routes_import_it():
    package = Path(qms_os.__file__).parent
    network = {"socket", "ssl", "http", "urllib", "smtplib", "imaplib", "poplib", "httpx", "requests", "asyncio",
               "subprocess", "os", "keyring"}
    for path in (*(package / "connectors").glob("*.py"), package / "api" / "connector_routes.py"):
        assert not {n.split(".")[0] for n in _imports(path)} & network, path.name
    users = sorted(p.relative_to(package).as_posix() for p in package.rglob("*.py")
                   if any(n.startswith("qms_os.connectors") for n in _imports(p)))
    authority = {p for p in users if (package / p).read_text(encoding="utf-8").count("changing_rights(s)")}
    # since slice 14b the mail sync asks whether a connection may be used, through ``gate`` alone (R-161), and the
    # application gives the model gateway the same kind of question (R-168); the commands around a mailbox's key ask
    # ``gate`` too, and nothing else (R-171, tested in test_mail_sign_in.py)
    assert users == sorted({"api/connector_routes.py", "connectors/__main__.py", "connectors/service.py",
                            "connectors/gate.py", "mail/live_access.py", "main.py",
                            "services/mail_sync.py"} | authority)
    assert authority == {"auth/service.py", "connectors/authority.py", "services/org.py", "structure/operator.py",
                         "structure/service.py"} - {"connectors/authority.py"}
    readers = sorted(p.relative_to(package).as_posix() for p in package.rglob("*.py")
                     if "ConnectorVersion" in p.read_text(encoding="utf-8")
                     or "connector_versions" in p.read_text(encoding="utf-8"))
    assert readers == ["connectors/authority.py", "connectors/service.py", "models.py"]


def test_an_approval_does_not_open_the_provider_registry_to_live_adapters(dcx, engine):
    dcx.in_use()
    live = SimulatedProvider("live-x", "generic", EgressClass.LOCAL)
    live.spec = ProviderSpec("live-x", "generic", EgressClass.LOCAL, IntegrationMode.LIVE)
    with pytest.raises(ProviderConfigError, match="live adapter"):
        ProviderRegistry([live])
    app = dcx.as_(IT).c.app
    assert {app.state.providers.registry.get(i).spec.integration_mode for i in app.state.providers.registry.ids()} \
        == {IntegrationMode.SIMULATED}
    assert app.state.mail.provider().spec.integration_mode is IntegrationMode.SIMULATED


# ---------- the database ----------

def test_the_database_keeps_two_people_one_approved_version_and_one_row_per_version(dcx, engine):
    insert = text("insert into connector_versions (connector, version, config_json, digest, status, proposed_by_id, "
                  "proposed_at, approved_by_id, approved_at, ended_by_id, ended_at) values ('mail', :v, '{}', :d, :st, "
                  ":p, :t, :a, :at, :e, :et)")
    a, b, now = dcx.users[IT], dcx.users[IT2], "2026-12-22 00:00:00"

    def add(**kw):
        values = {"v": 1, "d": "0" * 64, "st": "proposed", "p": a, "t": now, "a": None, "at": None, "e": None,
                  "et": None} | kw
        with engine.begin() as conn:
            conn.execute(insert, values)
    done = {"a": b, "at": now}
    add(v=1, st="approved", **done)
    for bad in ({"v": 1}, {"v": 2, "st": "approved", **done}, {"v": 2, "st": "superseded", "a": a, "at": now, "e": b,
                                                              "et": now},
                {"v": 0}, {"v": 2, "d": "0" * 63}, {"v": 2, "st": "live"}, {"v": 2, **done}, {"v": 2, "st": "revoked"},
                {"v": 2, "st": "revoked", **done}, {"v": 2, "st": "proposed", "e": b, "et": now},
                {"v": 2, "st": "superseded"}, {"v": 2, "st": "lapsed", "et": now}, {"v": 2, "st": "rejected", "e": b,
                                                                                      "et": now}, {"v": 2, "p": 999}):
        with pytest.raises(IntegrityError):
            add(**bad)
    add(v=2, st="revoked", e=a, et=now, **done)
    add(v=3)
    assert [r["version"] for r in rows(engine)] == [1, 2, 3]
