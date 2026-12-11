"""The voice channel's degraded state and a down recogniser, in-process (MVP-3 slice 5; ADR 0010 (g); R-111 A, R-119).
Mode ``simulated``; synthetic fixtures only. The stop-and-restart of the server process itself is
``tests/test_voice_restart_pg.py`` (PostgreSQL).

Exit criterion 3 (ADR 0010, *Slices*, row 5): "a down ASR or TTS adapter shows a degraded state". Here: the
``QMS_SIMULATED_SPEECH_OUTAGE`` switch and its refusals; ``GET /api/v1/simulator/voice/status`` for every combination;
a new message while the recogniser is down is refused with nothing stored or recognised, while a repeated update
already received still gets its stored receipt and pending work can still be decided and answered; a mutation that
skips the recogniser's health check is caught.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_answers import ax  # noqa: F401
from test_voice import IDS, vx  # noqa: F401  (the voice fixture: enrolments, store, app)
from test_voice_answers import va  # noqa: F401

from qms_os.auth.testing import TestIdentityProvider
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_fixtures as VF
from qms_os.channels import voice_status as VS
from qms_os.main import create_app
from qms_os.models import AuditEvent, EvidenceObject, VoiceEvent, VoiceTranscript
from qms_os.policy import Mode
from qms_os.providers.registry import ProviderConfigError
from qms_os.providers.speech import (
    OUTAGE_ENV,
    SIMULATED_ASR_ID,
    SIMULATED_TTS_ID,
    RecognitionUnavailable,
    SimulatedSpeechRecognizer,
    SpeechRegistry,
    default_speech_registry,
)

STATUS = "/api/v1/simulator/voice/status"
VOICE_ROUTE = "/api/v1/simulator/voice"
EVENTS = "/api/v1/simulator/voice/events"
CASES = (  # outage switch value -> recogniser, synthesiser, effects
    (None, "up", "up", []),
    ("recognition", "down", "up", ["receiving_refused"]),
    ("synthesis", "up", "down", ["speech_unavailable"]),
    ("recognition,synthesis", "down", "down", ["receiving_refused", "speech_unavailable"]),
    ("synthesis, recognition", "down", "down", ["receiving_refused", "speech_unavailable"]),
)


def _counts(s) -> tuple[int, ...]:
    return tuple(s.scalar(select(func.count()).select_from(m))
                 for m in (VoiceEvent, VoiceTranscript, EvidenceObject, AuditEvent))


def _app(engine, clock, store, outage: str | None):
    env = {} if outage is None else {OUTAGE_ENV: outage}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=store, env=env)
    return app, TestClient(app)


def _as(who_id: int) -> dict:
    return {TestIdentityProvider.header: str(who_id)}


# ---------- the outage switch (R-119) ----------

@pytest.mark.parametrize("outage, asr, tts, effects", CASES)
def test_the_outage_switch_starts_the_simulated_providers_down(outage, asr, tts, effects):
    reg = default_speech_registry(Mode.TEST, {} if outage is None else {OUTAGE_ENV: outage})
    assert (reg.recognizer().health(), reg.synthesizer().health()) == (asr == "up", tts == "up")
    if asr == "down":
        with pytest.raises(RecognitionUnavailable):
            reg.recognizer().transcribe(b"", audio_sha256="0" * 64, mime="audio/ogg", data_class=VOICE.DATA_CLASS)


def test_without_an_environment_nothing_is_down():
    """The CLI passes no environment: its providers are never in an outage."""
    for mode in (Mode.DEMO, Mode.TEST):
        reg = default_speech_registry(mode)
        assert reg.recognizer().health() and reg.synthesizer().health()


@pytest.mark.parametrize("value", ["", "asr", "recognition,recognition", "recognition;synthesis", "RECOGNITION",
                                   "recognition,", "speech"])
def test_any_other_outage_value_is_a_start_up_error(value, engine, clock):
    with pytest.raises(ProviderConfigError):
        default_speech_registry(Mode.TEST, {OUTAGE_ENV: value})
    with pytest.raises(ProviderConfigError):
        create_app(engine=engine, today=clock, mode="test", env={OUTAGE_ENV: value})


def test_the_outage_switch_is_refused_in_operational_mode():
    with pytest.raises(ProviderConfigError):
        default_speech_registry(Mode.OPERATIONAL, {OUTAGE_ENV: "recognition"})
    assert default_speech_registry(Mode.OPERATIONAL, {}).recognizer() is None


def test_the_app_reads_the_outage_switch_from_its_environment(engine, clock):
    app = create_app(engine=engine, today=clock, mode="test", env={OUTAGE_ENV: "synthesis"})
    assert app.state.speech.recognizer().health() and not app.state.speech.synthesizer().health()
    app = create_app(engine=engine, today=clock, mode="test", env={})
    assert app.state.speech.recognizer().health() and app.state.speech.synthesizer().health()


# ---------- the degraded state ----------

@pytest.mark.parametrize("outage, asr, tts, effects", CASES)
def test_the_status_route_shows_each_adapter_up_or_down_and_the_effects(vx, engine, clock, outage, asr,  # noqa: F811
                                                                        tts, effects):
    _, client = _app(engine, clock, vx.store, outage)
    r = client.get(STATUS, headers=_as(vx.uid["qa_auditor"]))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "integration_mode": "simulated", "state": "degraded" if effects else "ok",
        "speech_recognition": {"status": asr, "provider_id": SIMULATED_ASR_ID, "provider_version":
                               "fixture-transcripts/1", "integration_mode": "simulated"},
        "speech_synthesis": {"status": tts, "provider_id": SIMULATED_TTS_ID, "provider_version":
                             "placeholder-audio/1", "integration_mode": "simulated"},
        "evidence_store": {"status": "configured"}, "effects": effects}


def test_the_status_shows_what_is_not_configured():
    body = VS.status(SpeechRegistry(), None)
    assert body["state"] == "degraded"
    assert body["speech_recognition"] == {"status": "not_configured"}
    assert body["speech_synthesis"] == {"status": "not_configured"}
    assert body["evidence_store"] == {"status": "not_configured"}
    assert body["effects"] == ["receiving_refused", "speech_unavailable"]
    body = VS.status(default_speech_registry(Mode.TEST), None)            # no store: nothing can be received
    assert (body["state"], body["effects"]) == ("degraded", ["receiving_refused"])


def test_the_status_needs_a_sign_in_and_writes_nothing(vx, engine, clock):  # noqa: F811
    _, client = _app(engine, clock, vx.store, "recognition")
    assert client.get(STATUS).status_code == 401
    with vx.session() as s:
        before = _counts(s)
    for who in ("qa_auditor", "ma", "md", "qa_head"):          # any signed-in person may see it
        r = client.get(STATUS, headers=_as(vx.uid[who]))
        assert r.status_code == 200 and r.json()["state"] == "degraded"
    with vx.session() as s:
        assert _counts(s) == before


def test_the_status_reads_health_once_per_request(vx, engine, clock):  # noqa: F811
    app, client = _app(engine, clock, vx.store, None)
    asr, tts = app.state.speech.recognizer(), app.state.speech.synthesizer()
    client.get(STATUS, headers=_as(vx.uid["qa_auditor"]))
    assert (asr.health_checks, tts.health_checks) == (1, 1)
    asr.outage = True                                          # read when asked, not remembered
    assert client.get(STATUS, headers=_as(vx.uid["qa_auditor"])).json()["speech_recognition"]["status"] == "down"


# ---------- a down recogniser ----------

def test_a_new_message_while_the_recogniser_is_down_is_refused_and_nothing_is_stored(vx, engine, clock):  # noqa: F811
    app, client = _app(engine, clock, vx.store, "recognition")
    asr = app.state.speech.recognizer()
    with vx.session() as s:
        before = _counts(s)
    r = client.post(VOICE_ROUTE, json=vx.body(), headers=_as(vx.uid["qa_auditor"]))
    assert r.status_code == 503, r.text
    assert r.json()["reason"] == "recognition_down"
    assert "transcript" not in r.json()
    assert asr.calls == 0
    with vx.session() as s:
        assert _counts(s) == before and vx.nothing_stored(s)


def test_the_refusals_before_the_recogniser_are_unchanged_while_it_is_down(vx, engine, clock):  # noqa: F811
    _, client = _app(engine, clock, vx.store, "recognition")
    r = client.post(VOICE_ROUTE, json=vx.body(channel_user_id="799999"), headers=_as(vx.uid["qa_auditor"]))
    assert r.status_code == 403 and r.json()["status"] == "refused"           # not enrolled: refused first


def test_without_a_store_or_recogniser_the_503_says_not_configured(vx):  # noqa: F811
    msg = VOICE.InboundVoiceMessage("ev-1", "10001", "s", IDS["qa_auditor"], vx.app.state.auth.now(),
                                    VF.recording("V1"),
                                    "audio/ogg", 3200)
    with vx.session() as s:
        with pytest.raises(VOICE.VoiceUnavailable) as e:
            VOICE.receive(s, msg, None, vx.asr)
        assert e.value.body()["reason"] == "not_configured"


def test_a_recogniser_failing_after_its_health_check_is_503_and_stores_no_row(vx):  # noqa: F811
    class Flaky(SimulatedSpeechRecognizer):
        def health(self) -> bool:
            return True

    asr = Flaky(outage=True)
    msg = VOICE.InboundVoiceMessage("ev-1", "10001", "s", IDS["qa_auditor"], vx.app.state.auth.now(),
                                    VF.recording("V1"),
                                    "audio/ogg", 3200)
    with vx.session() as s:
        with pytest.raises(VOICE.VoiceUnavailable) as e:
            VOICE.receive(s, msg, vx.store, asr)
        assert e.value.reason == "recognition_down"
        s.rollback()
        assert (s.scalar(select(func.count()).select_from(VoiceEvent)),
                s.scalar(select(func.count()).select_from(VoiceTranscript)),
                s.scalar(select(func.count()).select_from(EvidenceObject))) == (0, 0, 0)


def test_a_repeated_update_gets_its_stored_receipt_while_the_recogniser_is_down(vx, engine, clock):  # noqa: F811
    first = vx.post("qa_auditor", vx.body())
    assert first.status_code == 200, first.text
    app, client = _app(engine, clock, vx.store, "recognition")
    with vx.session() as s:
        before = _counts(s)
    again = client.post(VOICE_ROUTE, json=vx.body(), headers=_as(vx.uid["qa_auditor"]))
    assert again.status_code == 200 and again.json() == first.json()
    assert app.state.speech.recognizer().calls == 0
    with vx.session() as s:
        assert _counts(s) == before                                 # nothing written
    other = client.post(VOICE_ROUTE, json=vx.body(update_id="10002", event_id="ev-2"),
                        headers=_as(vx.uid["qa_auditor"]))
    assert other.status_code == 503                                  # a new update is still refused


def _refused_before_anything_is_stored(vx, client, asr) -> bool:  # noqa: F811
    """The property of the test above: 503 ``recognition_down``, the recogniser never called, nothing stored (no
    row, no audit event, no file in the store)."""
    with vx.session() as s:
        before = _counts(s)
    r = client.post(VOICE_ROUTE, json=vx.body(), headers=_as(vx.uid["qa_auditor"]))
    with vx.session() as s:
        unchanged = _counts(s) == before and vx.nothing_stored(s)
    return r.status_code == 503 and r.json().get("reason") == "recognition_down" and asr.calls == 0 and unchanged


def test_mutation_skipping_the_recognisers_health_check_is_caught(vx, engine, clock, monkeypatch):  # noqa: F811
    """Without the health check the down recogniser is reached after the original was written to the store, so the
    property fails (the transaction rolls back the row, not the file)."""
    app, client = _app(engine, clock, vx.store, "recognition")
    assert _refused_before_anything_is_stored(vx, client, app.state.speech.recognizer())
    app, client = _app(engine, clock, vx.store, "recognition")
    monkeypatch.setattr(VOICE, "recognizer_down", lambda _r: False)
    assert not _refused_before_anything_is_stored(vx, client, app.state.speech.recognizer())


def test_pending_work_can_still_be_decided_and_answered_while_both_adapters_are_down(va, engine, clock):  # noqa: F811
    receipt = va.send("V1")
    app, client = _app(engine, clock, va.store, "recognition,synthesis")
    h = _as(va.uid["qa_auditor"])
    view = client.get(f"{EVENTS}/ev-V1", headers=h).json()
    assert view["transcript"]["status"] == "unverified"
    r = client.post(f"{EVENTS}/ev-V1/confirm", headers=h,
                    json={"version": 1, "text_sha256": view["transcript"]["text_sha256"],
                          "acknowledged": [it["id"] for it in view["clarification"]["items"]]})
    assert r.status_code == 200 and r.json()["status"] == "confirmed", r.text
    r = client.post(f"{EVENTS}/ev-V1/answer", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "answered" and body["response"]["written_response"]
    assert body["response"]["speech"] == {"status": "unavailable", "reason": "health_failed",
                                          "source": "spoken_summary"}
    assert receipt["transcript"]["status"] == "unverified"
