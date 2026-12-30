"""The approval a local AI model needs before it may be used (R-168): the connector ``model`` with the approval of every
technical connection (R-155, R-156, R-160), and the gateway that asks for it at every call. Mode ``test``; synthetic
only: the adapter here is a Python object that answers with fixed text, so no model exists and nothing is connected to.

The structure is in ``connection_support.py``: ``it_head`` proposes, ``hr_head`` approves first, then ``md``. That the
approval works the same for every connector is tested with ``mail`` in ``tests/test_connection_approval.py`` and
``tests/test_connectors.py``; here is what is particular to a model, and each way an approval ends as the gateway sees
it. Kept mutations: at the end.
"""
from __future__ import annotations

import ast
import dataclasses
import inspect
import json
import logging
import socket
from pathlib import Path

import pytest
from connection_support import (
    BASE,
    CHIEF,
    IT,
    MA,
    MODELS,
    TOP,
    Connections,
    set_clock,
    set_up,
)
from connection_support import refused as refused_by_api
from sqlalchemy import select, update

import qms_bench
import qms_os
from qms_os.connectors import gate
from qms_os.connectors import model as M
from qms_os.connectors import service as CS
from qms_os.models import AuditEvent, ConnectorVersion, ModelEgressLog, ProviderAllowEntry
from qms_os.providers import gateway as G
from qms_os.providers.contract import (
    ApprovedModel,
    DataClass,
    EgressClass,
    IntegrationMode,
    ModelRequest,
    ModelResult,
    ProviderSpec,
)
from qms_os.providers.egress import OLLAMA
from qms_os.providers.registry import ProviderConfigError, ProviderRegistry
from qms_os.providers.simulated import SIMULATED_ANSWER, SimulatedProvider, simulated_providers

PROVIDER, ENDPOINT = MODELS["provider"], MODELS["endpoint"]
MODEL, DIGEST = MODELS["models"][0]["name"], MODELS["models"][0]["digest"]
OTHER_DIGEST = "sha256:" + "b2" * 32
ANSWER = "[fake local adapter: no model was called]"
PROMPT = "CANARY-51d0-synthetic-prompt"
CTX = G.CallContext(actor_id=None, actor_kind="system", channel="test")


class FakeLocal:
    """A local adapter in mode ``test`` that connects to nothing and remembers what it was asked."""

    def __init__(self, *, digest: str | None = DIGEST, **spec):
        self.spec = ProviderSpec(**({"provider_id": PROVIDER, "family": OLLAMA, "base_egress": EgressClass.LOCAL,
                                     "integration_mode": IntegrationMode.TEST, "endpoint": ENDPOINT} | spec))
        self.digest, self.asked, self.prompts = digest, 0, []

    def model_digest(self, model: str) -> str | None:
        self.asked += 1
        return self.digest

    def generate(self, request: ModelRequest) -> ModelResult:
        self.prompts.append(request.prompt)
        return ModelResult(ANSWER)


class Models(Connections):
    """The approval through the API, and calls of a model through the gateway the application builds."""

    def __init__(self, api, engine, now):
        super().__init__(api, engine, now, "model")
        self.app = api.as_(IT).c.app
        self.adapter = FakeLocal()

    def allow(self, model: str = MODEL, digest: str | None = DIGEST, ceiling: str = "confidential") -> None:
        with self.db() as s:
            s.add(ProviderAllowEntry(provider_id=PROVIDER, model=model, model_digest=digest, egress_class="local",
                                     max_data_class=ceiling))
            s.commit()

    def entry(self, **values) -> None:
        with self.db() as s:
            s.execute(update(ProviderAllowEntry).values(**values))
            s.commit()

    def call(self, adapter=None, *, model: str = MODEL, data_class: str = "public", approval=None) -> str:
        """``answered``, or the reason of the refusal; what was logged and what reached the adapter is checked."""
        adapter = adapter or self.adapter
        given, before = len(adapter.prompts), len(self.log())
        check = approval or self.app.state.providers._approval
        gw = G.ProviderGateway(ProviderRegistry([adapter]), self.db, check)
        try:
            result = gw.call(provider_id=PROVIDER, model=model, data_class=data_class, prompt=PROMPT, ctx=CTX)
        except G.ProviderRefused as e:
            assert self.log()[before:] == [("refused", e.reason, "test")] and len(adapter.prompts) == given
            assert e.reason in G.REASONS and PROMPT not in str(e.body())
            return e.reason
        assert result.text == ANSWER and result.integration_mode is IntegrationMode.TEST
        assert self.log()[before:] == [("dispatched", None, "test"), ("completed", None, "test")]
        assert adapter.prompts[given:] == [PROMPT]
        return "answered"

    def log(self) -> list[tuple]:
        with self.db() as s:
            return [(x.outcome, x.reason, x.integration_mode)
                    for x in s.scalars(select(ModelEgressLog).order_by(ModelEgressLog.id))]


@pytest.fixture
def lm(api, engine, monkeypatch):
    c = Models(api, engine, set_clock(monkeypatch))
    c.write(set_up)
    return c


@pytest.fixture
def used(lm):
    """An approval in use and the allow-list entry with the same digest."""
    lm.allow()
    lm.version = lm.in_use()
    return lm


def one(**changes) -> list[dict]:
    return [{**MODELS["models"][0], **changes}]


# ---------- propose, approve, put into use, and only then an answer ----------

def test_a_local_model_answers_only_after_it_was_proposed_approved_and_put_into_use(lm):
    lm.allow()
    assert lm.call() == "connection_not_in_use"
    v = lm.propose()
    assert (v["connector"], v["state"], v["configuration"]) == ("model", "proposed", MODELS)
    assert lm.call() == "connection_not_in_use"
    refused_by_api(lm.activate(v), 409, "wrong_state")
    assert lm.waiting(CHIEF)["decide"][0]["configuration"] == MODELS         # the approver sees it in full
    lm.done("approve", v)
    assert lm.call() == "connection_not_in_use" and lm.adapter.asked == 0    # not even the digest was asked for
    assert lm.activate(v).json()["state"] == "active"
    assert lm.call() == "answered"
    assert [e.detail["connector"] for e in lm.events("proposed", "approved", "activated")] == ["model"] * 3


def test_the_application_asks_for_the_approval_and_registers_simulated_providers_only(lm):
    providers = lm.app.state.providers
    assert providers._approval is gate.approved_model
    assert {providers.registry.get(i).spec.integration_mode for i in providers.registry.ids()} \
        == {IntegrationMode.SIMULATED}


def test_a_simulated_provider_needs_no_approval(lm):
    lm.allow()
    gw = G.ProviderGateway(ProviderRegistry(simulated_providers()), lm.db)
    with lm.db() as s:
        s.add(ProviderAllowEntry(provider_id="sim-local", model=MODEL, egress_class="local", max_data_class="public"))
        s.commit()
    r = gw.call(provider_id="sim-local", model=MODEL, data_class="public", prompt=PROMPT, ctx=CTX)
    assert r.text == SIMULATED_ANSWER


# ---------- who, and how an approval ends ----------

def test_own_approval_a_wrong_digest_and_the_quality_manager_are_refused(lm):
    lm.allow()
    v = lm.propose()
    refused_by_api(lm.act("approve", v, IT), 403, "self")
    refused_by_api(lm.act("approve", v, digest="0" * 64), 409, "digest_mismatch")
    assert lm.act("approve", v, MA).status_code == 404                       # outside the route: not found
    lm.hold("c", MA, replaces=True)                                          # and in the position whose turn it is
    refused_by_api(lm.act("approve", v, MA), 403, "quality_role")
    assert lm.state(v) == "proposed" and lm.call() == "connection_not_in_use"


def test_a_paused_model_is_refused_until_the_holder_approves_it_again(used):
    assert used.call() == "answered"
    used.account(CHIEF, False)
    assert used.state(used.version) == "paused" and used.call() == "connection_not_in_use"
    used.account(CHIEF, True)
    assert used.call() == "connection_not_in_use"                            # the right back is not the approval back
    used.done("resume", used.version)
    assert used.call() == "answered"


def test_a_revoked_model_is_refused_at_once(used):
    assert used.call() == "answered"
    assert used.revoke(used.version).status_code == 200
    assert used.call() == "connection_not_in_use"


def test_an_approval_that_lapsed_cannot_be_used(lm):
    lm.allow()
    v = lm.propose()
    lm.done("approve", v)
    lm.now.to(2026, 3, 20)
    refused_by_api(lm.activate(v), 409, "lapsed")
    assert lm.state(v) == "lapsed" and lm.call() == "connection_not_in_use"


def test_a_proposal_nobody_decided_lapses_and_opens_nothing(lm):
    lm.allow()
    v = lm.propose()
    lm.now.to(2026, 4, 20)
    refused_by_api(lm.act("approve", v, TOP), 409, "lapsed")
    assert lm.call() == "connection_not_in_use"


def test_a_newer_version_ends_the_one_in_use_until_it_is_put_into_use(used):
    v = used.propose(models=one(digest=OTHER_DIGEST))
    assert used.call() == "answered"                                         # a proposal ends no approval
    used.done("approve", v)
    assert used.call() == "connection_not_in_use"
    assert used.activate(v).status_code == 200
    assert used.call() == "allowlist_digest_differs"                         # the entry still has the old digest
    used.entry(model_digest=OTHER_DIGEST)
    assert used.call() == "digest_differs"                                   # and so has the endpoint
    assert used.call(FakeLocal(digest=OTHER_DIGEST)) == "answered"


# ---------- exactly what was approved ----------

def test_another_model_digest_or_endpoint_is_refused(used):
    used.allow("other-model:1b")
    assert used.call(model="other-model:1b") == "connection_differs"
    assert used.call(model="fixture-model:1B") == "not_allowlisted"          # another spelling is another model
    for endpoint in ("http://127.0.0.1:11440", "http://localhost:11439", ENDPOINT + "/", None):
        adapter = FakeLocal(endpoint=endpoint)
        assert used.call(adapter) == "connection_differs" and adapter.asked == 0, endpoint
    for digest in (OTHER_DIGEST, DIGEST.upper(), DIGEST[7:], "", None):
        assert used.call(FakeLocal(digest=digest)) == "digest_differs", digest
    assert used.call() == "answered"


def test_another_provider_mode_or_egress_class_is_refused(used):
    """Straight to the check: the registry and the allow-list refuse most of these before it is asked."""
    good = used.adapter.spec
    with used.db() as s:
        assert gate.approved_model(s, good, MODEL) == ApprovedModel(DIGEST, DataClass.INTERNAL)
        for change in ({"provider_id": "ollama-other"}, {"integration_mode": IntegrationMode.LIVE},
                       {"integration_mode": IntegrationMode.SIMULATED}, {"base_egress": EgressClass.ORG_PRIVATE},
                       {"base_egress": EgressClass.THIRD_PARTY_CLOUD}):
            assert gate.approved_model(s, dataclasses.replace(good, **change), MODEL) == "connection_differs", change


def test_the_stricter_of_the_two_data_class_limits_wins(used):
    """The approval allows up to ``internal``, the allow-list entry first ``confidential`` and then ``public``."""
    assert [used.call(data_class=d) for d in ("public", "internal", "confidential")] \
        == ["answered", "answered", "approval_data_class"]
    used.entry(max_data_class="public")
    assert [used.call(data_class=d) for d in ("public", "internal", "confidential")] \
        == ["answered", "data_class_forbidden", "data_class_forbidden"]


def test_the_allow_list_still_applies_and_must_carry_the_same_digest(lm):
    lm.in_use()
    assert lm.call() == "not_allowlisted"
    lm.allow(digest=None)
    assert lm.call() == "allowlist_digest_differs"
    for digest in (OTHER_DIGEST, DIGEST[7:], DIGEST.upper()):
        lm.entry(model_digest=digest)
        assert lm.call() == "allowlist_digest_differs", digest
    lm.entry(model_digest=DIGEST, status="disabled")
    assert lm.call() == "entry_disabled" and lm.adapter.asked == 0
    lm.entry(status="enabled")
    assert lm.call() == "answered"


def test_an_adapter_that_cannot_name_its_digest_is_refused_and_its_error_is_not_kept(used, caplog):
    class Down(FakeLocal):
        def model_digest(self, model):
            raise RuntimeError("the endpoint is down at a-host-name.example")

    class Silent(FakeLocal):
        model_digest = None
    with caplog.at_level(logging.DEBUG):
        assert used.call(Down()) == used.call(Silent()) == "digest_differs"
    assert "a-host-name" not in caplog.text


@pytest.mark.parametrize("change", ["revoked", "another digest"])
def test_an_approval_that_changes_while_the_adapter_answers_is_noticed_before_anything_is_sent(used, change):
    class Slow(FakeLocal):
        def model_digest(self, model):
            if change == "revoked":
                assert used.revoke(used.version).status_code == 200
            else:
                v = used.propose(models=one(digest=OTHER_DIGEST))
                used.done("approve", v)
                assert used.activate(v).status_code == 200
            return DIGEST
    assert used.call(Slow()) == {"revoked": "connection_not_in_use", "another digest": "connection_differs"}[change]


def test_a_gateway_without_an_approval_check_refuses(used):
    gw = G.ProviderGateway(ProviderRegistry([used.adapter]), used.db)
    with pytest.raises(G.ProviderRefused) as e:
        gw.call(provider_id=PROVIDER, model=MODEL, data_class="public", prompt=PROMPT, ctx=CTX)
    assert e.value.reason == "no_approval_check" and used.log() == [("refused", "no_approval_check", "test")]
    assert used.adapter.prompts == [] and used.adapter.asked == 0


def test_a_stored_configuration_that_was_changed_opens_nothing(used):
    """Only the database can do this: the digest no longer fits, so the version is not usable."""
    with used.db() as s:
        v = s.scalar(select(ConnectorVersion))
        s.execute(update(ConnectorVersion).values(config_json=v.config_json.replace("internal", "confidential")))
        s.commit()
    assert used.call() == "connection_not_in_use"


# ---------- one kind of approval never stands for the other ----------

def test_a_mail_approval_never_opens_a_model_nor_the_other_way_round(lm, api, engine):
    from qms_os.mail.provider import SimulatedMailProvider

    mail = Connections(api, engine, lm.now)
    mailbox = SimulatedMailProvider().spec
    as_mail = dataclasses.replace(mailbox, integration_mode=IntegrationMode.TEST)
    lm.allow()

    def says():
        with lm.db() as s:
            return lm.call(), gate.refusal(s, as_mail, None)
    v = mail.in_use()
    assert says() == ("connection_not_in_use", None)
    w = lm.propose()
    assert (w["version"], mail.state(v)) == (1, "active")                    # each connector has its own versions
    lm.done("approve", w)
    assert lm.activate(w).status_code == 200
    assert says() == ("answered", None)
    assert mail.revoke(v).status_code == 200
    assert says() == ("answered", "connection_not_in_use")
    assert lm.revoke(w).status_code == 200
    assert says() == ("connection_not_in_use", "connection_not_in_use")


def test_the_digest_of_one_connector_is_not_that_of_the_other(lm, api, engine):
    assert CS._digest("model", 1, MODELS) != CS._digest("mail", 1, MODELS)
    v = lm.propose()
    refused = lm.as_(CHIEF).post(f"{BASE}/mail/versions/1/approve", {"digest": v["digest"]})
    assert refused.status_code == 404
    from connection_support import CONFIG
    for path, configuration in ((lm.admin, CONFIG), (lm.admin.replace("model", "mail"), MODELS)):
        r = lm.as_(IT).post(f"{path}/versions", {"position_id": lm.pos("i"), "configuration": configuration,
                                                 "expected_version": 1 if path == lm.admin else 0})
        assert r.status_code == 422 and "exactly these fields" in r.json()["detail"]


def test_mail_configurations_and_their_digests_are_unchanged():
    """Worked out on ``main`` before the connector ``model`` existed (8a02eb2)."""
    from connection_support import CONFIG
    gmail = {**CONFIG, "provider": "gmail", "scopes": ["gmail.readonly"],
             "egress_hosts": ["oauth.fixture-mail.example", "api.fixture-mail.example"]}
    assert [CS._digest("mail", n, CS.CONFIGURATIONS["mail"](c)) for n, c in ((1, CONFIG), (2, gmail))] == [
        "f0488b29d780871c54112d5e9e2880b629584de8dd38ebdf039a5353296c2982",
        "cf3aa6b91e69d4e1e2599f641ad3e668c73d29dde8be2da95c7245e407c8b576"]


# ---------- what may be named ----------

BAD_ENDPOINTS = [
    "http://localhost:11439", "https://127.0.0.1:11439", "http://127.0.0.1", "http://127.0.0.1:", "http://127.0.0.1:0",
    "http://127.0.0.1:011439", "http://127.0.0.1:65536", "http://127.0.0.1:99999", "http://127.0.0.1:11439/",
    "http://127.0.0.1:11439/api", "http://127.0.0.1:11439?x=1", "http://127.0.0.1:11439#x", "HTTP://127.0.0.1:11439",
    "http://user@127.0.0.1:11439", "http://127.0.0.1:11439@models.fixture-org.example",
    "http://127.0.0.1.fixture-org.example:11439", "http://127.0.0.1.:11439", "http://127.1:11439",
    "http://127.0.0.2:11439", "http://127.0.0.01:11439", "http://2130706433:11439", "http://0x7f.0.0.1:11439",
    "http://0.0.0.0:11439", "http://[::1]:11439", "http://192.0.2.10:11439", "http://models.fixture-org.example:11439",
    "http://127.0.0.1:11439\n", " http://127.0.0.1:11439", "http://127.0.0.1:\u0661\u0661\u0664",
    "http://127\u30020.0.1:11439", "http://\uff11\uff12\uff17.0.0.1:11439", "127.0.0.1:11439", "", None, 11439,
    ["http://127.0.0.1:11439"]]
CLOUD_NAMES = ["fixture-model:cloud", "fixture-model:120b-cloud", "Fixture-Model:CLOUD", "cloud-model:1b"]
BAD = {
    **{f"endpoint {i}": ({"endpoint": e}, "endpoint") for i, e in enumerate(BAD_ENDPOINTS)},
    **{f"cloud {n}": ({"models": one(name=n)}, "a model's name must not be") for n in CLOUD_NAMES},
    **{f"name {i}": ({"models": one(name=n)}, "a model's name must be") for i, n in enumerate(
        ["", " ", "two words", "-model", "model\n", "m" * 201, "mod\u00e9l:1b", None, 7, ["fixture-model:1b"]])},
    **{f"digest {i}": ({"models": one(digest=d)}, "a model's digest") for i, d in enumerate(
        ["a1" * 32, "sha256:" + "a1" * 31, "sha256:" + "A1" * 32, "sha256:" + "a1" * 33, "sha512:" + "a1" * 32,
         DIGEST + "\n", "sha256:" + "g1" * 32, "", None, 7])},
    **{f"class {i}": ({"models": one(max_data_class=c)}, "a model's max_data_class") for i, c in enumerate(
        ["secret", "PUBLIC", "", None, 1, ["public"]])},
    **{f"provider {i}": ({"provider": p}, "provider must be") for i, p in enumerate(
        ["claude", "codex", "chatgpt", "sim-local", "sim-cloud", "gmail", "Ollama-Local", "", None, ["ollama-local"]])},
    **{f"mode {m}": ({"mode": m}, "mode must be") for m in ("live", "simulated", "TEST", None)},
    "no models": ({"models": []}, "models must be"), "nine models": (
        {"models": [{**one()[0], "name": f"m{i}:1b"} for i in range(9)]}, "models must be"),
    "models no list": ({"models": one()[0]}, "models must be"),
    "one model twice": ({"models": one() + one(digest=OTHER_DIGEST)}, "each model may be given once"),
    "a model with a field more": ({"models": one(api_key="swordfish")}, "each model must have exactly"),
    "a model without a digest": ({"models": [{"name": MODEL, "max_data_class": "public"}]}, "each model must have"),
    "a model that is text": ({"models": ["swordfish"]}, "each model must have"),
}


@pytest.mark.parametrize("kind", sorted({case.split()[0] for case in BAD}))
def test_a_configuration_with_anything_else_is_refused_and_no_value_is_repeated(lm, caplog, kind):
    audited = len(lm.rows(AuditEvent))
    for case in (c for c in BAD if c.split()[0] == kind):
        _refused_without_repeating(lm, caplog, case)
    assert len(lm.rows(AuditEvent)) == audited and lm.rows() == []


def _refused_without_repeating(lm, caplog, case: str) -> None:
    change, rule = BAD[case]
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        r = lm.try_propose(**change)
    assert r.status_code == 422 and r.json()["detail"].startswith(rule), (case, r.text)
    values = [change.get("endpoint"), change.get("provider"), *(v for m in change.get("models") or [] if
              isinstance(m, dict) and isinstance(change["models"], list) for v in m.values()), "swordfish", "api_key"]
    for value in values:
        if isinstance(value, str) and len(value) > 3 and value != "http://127.0.0.1":        # the rule itself says it
            shown = json.dumps(value)[1:-1]
            assert value not in r.text and shown not in r.text and value not in caplog.text, value


def test_a_model_configuration_has_exactly_its_fields_and_an_unknown_one_is_not_echoed(lm):
    for bad in ({k: v for k, v in MODELS.items() if k != "endpoint"}, {**MODELS, "swordfish-key": "swordfish"}, None,
                [], "swordfish", 3, [MODELS]):
        r = lm.as_(IT).post(f"{lm.admin}/versions", {"position_id": lm.pos("i"), "expected_version": 0,
                                                     "configuration": bad})
        assert r.status_code == 422 and "swordfish" not in r.text
        assert "endpoint, mode, models, provider" in r.json()["detail"]
    assert lm.rows() == []


def test_one_to_eight_models_whose_order_does_not_matter(lm):
    many = [{**one()[0], "name": f"m{i}:1b"} for i in range(8)]
    v = lm.propose(models=many[::-1], endpoint="http://127.0.0.1:65535")
    assert v["configuration"]["models"] == many
    assert CS._digest("model", 1, M.configuration({**MODELS, "models": many, "endpoint": "http://127.0.0.1:65535"})) \
        == v["digest"]


def test_the_digest_covers_every_field_of_every_model():
    changes = [{"provider": "x"}, {"mode": "live"}, {"endpoint": "http://127.0.0.1:1"}, {"models": one(name="m:1b")},
               {"models": one(digest=OTHER_DIGEST)}, {"models": one(max_data_class="public")},
               {"models": one() + one(name="m:1b")}]
    assert {k for c in changes for k in c} == set(MODELS) == M.FIELDS
    assert set(MODELS["models"][0]) == M.MODEL_FIELDS
    digests = {CS._digest("model", 1, {**MODELS, **c}) for c in [{}, *changes]} | {CS._digest("model", 2, MODELS)}
    assert len(digests) == len(changes) + 2


def test_every_action_on_a_model_needs_a_fresh_step_up_and_the_right_person(lm):
    v = lm.propose()
    stale = {"X-Test-Step-Up": "stale"}
    for who, method, url in ((IT, "get", lm.admin), (IT, "post", f"{lm.admin}/versions"),
                             (IT, "post", f"{lm.admin}/versions/1/activate"),
                             (CHIEF, "post", f"{BASE}/model/versions/1/approve")):
        p = lm.as_(who)
        p.h = p.h | stale
        r = p.get(url) if method == "get" else p.post(url, {"digest": v["digest"], "position_id": 1,
                                                            "expected_version": 1, "configuration": MODELS})
        refused_by_api(r, 401, "step_up_required")
    assert lm.as_(CHIEF).get(lm.admin).status_code == 403                    # an approver is no account admin
    assert lm.try_propose(CHIEF).status_code == 403
    assert lm.state(v) == "proposed"


# ---------- the registry ----------

def test_the_registry_refuses_live_adapters_and_cloud_adapters_that_are_not_simulated(used):
    for egress in EgressClass:
        with pytest.raises(ProviderConfigError, match="live adapter"):
            ProviderRegistry([FakeLocal(integration_mode=IntegrationMode.LIVE, base_egress=egress)])
    with pytest.raises(ProviderConfigError, match="local models only"):
        ProviderRegistry([FakeLocal(base_egress=EgressClass.THIRD_PARTY_CLOUD)])
    assert ProviderRegistry([FakeLocal()]).ids() == [PROVIDER]
    cloud = SimulatedProvider("sim-cloud", "generic", EgressClass.THIRD_PARTY_CLOUD)
    assert ProviderRegistry([cloud]).ids() == ["sim-cloud"]


# ---------- it connects to nothing ----------

def test_the_approval_and_a_call_open_no_connection(lm, monkeypatch):
    real, seen = socket.socket.connect, []

    def refuse(*a, **kw):
        seen.append(a[-1:])
        raise AssertionError("a connection was opened or a host looked up")

    def loop_pair_only(sock, address):                 # the test client's own event loop (Windows)
        return refuse(address) if address[:2] == ("127.0.0.1", 11439) or address[0] != "127.0.0.1" \
            else real(sock, address)
    monkeypatch.setattr(socket.socket, "connect", loop_pair_only)
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    lm.allow()
    lm.in_use()
    assert lm.call() == "answered" and seen == []


# ---------- the benchmark's exemption ----------

API = Path(qms_os.__file__).parents[1]
GATEWAY = "qms_os/providers/gateway.py"


def exemption_users(root: Path) -> list[str]:
    """Every file of the code below ``root``, tests apart, that names the exemption or its class."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*.py")
                  if not {"tests", ".venv", "build"} & set(p.relative_to(root).parts)
                  and any(n in p.read_text(encoding="utf-8") for n in ("BENCHMARK_EXEMPTION", "BenchmarkExemption")))


def check_only_the_benchmark_uses_the_exemption(root: Path) -> None:
    assert [p for p in exemption_users(root) if p != GATEWAY and not p.startswith("qms_bench/")] == []


def test_the_exemption_is_used_only_in_the_benchmark():
    check_only_the_benchmark_uses_the_exemption(API)
    assert exemption_users(API) == ["qms_bench/harness.py", GATEWAY]
    assert Path(qms_bench.__file__).parents[1] == API
    inside = [n for n in ast.walk(ast.parse((API / GATEWAY).read_text(encoding="utf-8")))
              if isinstance(n, ast.Name) and n.id in ("BENCHMARK_EXEMPTION", "BenchmarkExemption")]
    # its own constant, made once; the type of the parameter; the one place that looks at it
    assert len(inside) == 4


def test_the_exemption_covers_public_data_and_a_local_model_only(lm):
    lm.allow()
    assert lm.call(approval=G.BENCHMARK_EXEMPTION) == "answered"
    for dc in ("internal", "confidential"):
        assert lm.call(data_class=dc, approval=G.BENCHMARK_EXEMPTION) == "exemption_limits"
    with lm.db() as s:
        s.execute(update(ProviderAllowEntry).values(egress_class="org_private"))
        s.commit()
    assert lm.call(FakeLocal(base_egress=EgressClass.ORG_PRIVATE), approval=G.BENCHMARK_EXEMPTION) \
        == "exemption_limits"


# ---------- kept mutations: each check taken out of the source, and the test above that must fail ----------
# The test must fail at its own assertion, in the words given: a crash is not a catch.

def _changed(monkeypatch, module, name: str, old: str, new: str) -> None:
    """The class or function ``name`` as it stands in the file, with one piece of its source replaced."""
    source = inspect.getsource(module)
    node = next(n for n in ast.parse(source).body if getattr(n, "name", None) == name)
    piece = ast.get_source_segment(source, node) or ""
    assert piece.count(old) == 1, old
    made: dict = {}
    exec(compile("from __future__ import annotations\n" + piece.replace(old, new), "<changed>", "exec"),
         vars(module), made)
    monkeypatch.setattr(module, name, made[name])


GATE, CALLS = (gate, "approved_model"), (G, "ProviderGateway")
MUTATIONS = {
    "the approval is not asked": (CALLS, "integration_mode is not IntegrationMode.SIMULATED",
                                  "integration_mode is None",
                                  test_a_local_model_answers_only_after_it_was_proposed_approved_and_put_into_use,
                                  "assert 'answered' == 'connection_not_in_use'"),
    "a missing check lets the call through": (CALLS, 'return "no_approval_check"', "return None",
                                              test_a_gateway_without_an_approval_check_refuses,
                                              "DID NOT RAISE .*ProviderRefused"),
    "the reported digest is not compared": (CALLS, "_reported_digest(provider, model) != approved.digest", "False",
                                            test_another_model_digest_or_endpoint_is_refused,
                                            "assert 'answered' == 'digest_differs'"),
    "the allow-list's digest is not compared": (CALLS, "entry_digest != approved.digest", "False",
                                                test_the_allow_list_still_applies_and_must_carry_the_same_digest,
                                                "assert 'answered' == 'allowlist_digest_differs'"),
    "the data class is not compared": (CALLS, "not permits(approved.max_data_class, data_class)", "False",
                                       test_the_stricter_of_the_two_data_class_limits_wins,
                                       "assert .*'answered'] == .*data_class'"),
    "the exemption takes any data": (CALLS, "data_class is DataClass.PUBLIC and egress", "egress",
                                     test_the_exemption_covers_public_data_and_a_local_model_only,
                                     "assert 'answered' == 'exemption_limits'"),
    "the exemption takes any egress": (CALLS, "PUBLIC and egress is EgressClass.LOCAL", "PUBLIC",
                                       test_the_exemption_covers_public_data_and_a_local_model_only,
                                       "assert 'answered' == 'exemption_limits'"),
    "the endpoint is not compared": (GATE, 'c["endpoint"]) == (', "spec.endpoint) == (",
                                     test_another_model_digest_or_endpoint_is_refused,
                                     "assert .*'answered' == 'connection_differs'"),
    "the provider is not compared": (GATE, '(c["provider"],', "(spec.provider_id,",
                                     test_another_provider_mode_or_egress_class_is_refused,
                                     "'provider_id': 'ollama-other'"),
    "the mode is not compared": (GATE, 'c["mode"]', "spec.integration_mode.value",
                                 test_another_provider_mode_or_egress_class_is_refused, "IntegrationMode.LIVE"),
    "the egress class is not looked at": (GATE, "effective_egress(spec, model) is not EgressClass.LOCAL", "False",
                                          test_another_provider_mode_or_egress_class_is_refused,
                                          "EgressClass.ORG_PRIVATE"),
}
AGAIN = {"revoked": ("if isinstance(still, str):\n            return still\n        return None if still == approved "
                     'else "connection_differs"', "return None"),
         "another digest": ('return None if still == approved else "connection_differs"', "return None")}


@pytest.mark.parametrize("name", MUTATIONS)
def test_mutation_a_check_that_is_missing_is_caught(name, request, monkeypatch):
    (module, what), old, new, test, failure = MUTATIONS[name]
    given = {p: request.getfixturevalue(p) for p in inspect.signature(test).parameters}
    _changed(monkeypatch, module, what, old, new)
    if module is gate:                                 # the application holds the function it was started with
        given[next(iter(given))].app.state.providers._approval = gate.approved_model
    with pytest.raises((AssertionError, pytest.fail.Exception), match=failure):
        test(**given)


@pytest.mark.parametrize("change", AGAIN)
def test_mutation_an_approval_that_is_not_read_again_is_caught(used, monkeypatch, change):
    _changed(monkeypatch, G, "ProviderGateway", *AGAIN[change])
    with pytest.raises(AssertionError, match="assert 'answered' == 'connection_(not_in_use|differs)'"):
        test_an_approval_that_changes_while_the_adapter_answers_is_noticed_before_anything_is_sent(used, change)


@pytest.mark.parametrize("file, line", [
    ("qms_os/main.py", "from .providers.gateway import BENCHMARK_EXEMPTION\n"),
    ("qms_os/services/answers.py", "import qms_os.providers.gateway as g\ncheck = g.BENCHMARK_EXEMPTION\n"),
    ("qms_superadmin/run.py", "from qms_os.providers.gateway import BenchmarkExemption as Free\n")])
def test_mutation_the_exemption_used_elsewhere_is_caught(tmp_path, file, line):
    for path, text in ((GATEWAY, "BENCHMARK_EXEMPTION = 1\n"), ("qms_bench/harness.py", "BENCHMARK_EXEMPTION\n")):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    check_only_the_benchmark_uses_the_exemption(tmp_path)
    (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / file).write_text(line, encoding="utf-8")
    with pytest.raises(AssertionError, match="assert"):
        check_only_the_benchmark_uses_the_exemption(tmp_path)
