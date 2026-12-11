"""Voice answers, the ``simulated`` speech synthesis, numerical consistency and the audio outage (MVP-3 slice 3; ADR
0010 (a), (b), (f); R-106 B, R-110 A, R-117). Mode ``simulated``; synthetic fixtures only (FXD-01 to FXD-07, the
voice cases of ``qms_os/channels/voice_fixtures.py``); application clock 2026-12-01.

Exit criteria (ADR 0010, *Slices*, row 3), one section each below:
1. V1 to V4 give the same written response as the typed question (G1, G5, G10, G11);
2. the text sent to synthesis equals the checked spoken summary byte for byte, with its SHA-256 recorded;
3. mutations removing the byte-equality check and the R-91 check are caught;
4. a failing TTS health gives the written response with a speech-unavailable status.
Then: only a decided transcript is answered and only for its speaker, through ``text_for_answer`` and the chat
simulator's path; a repeat is replayed; a spoken "approve" answered changes no approval state; the CLI form.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema, with ``pg-fts``."""
from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from test_answers import _index_all, ax  # noqa: F401  (the fixture corpus, ingested)
from test_voice import IDS
from test_voice_transcripts import _snapshot

from qms_os.answers import golden as GS
from qms_os.answers import service as A
from qms_os.auth.testing import TestIdentityProvider
from qms_os.channels import consistency as C
from qms_os.channels import simulator as SIM
from qms_os.channels import transcripts as TR
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_answers as VA
from qms_os.channels import voice_fixtures as VF
from qms_os.channels.__main__ import main as cli
from qms_os.channels.contract import DualPayloadAgentResponse
from qms_os.documents import service as DS
from qms_os.main import create_app
from qms_os.models import AgentChannelEvent, AuditEvent, Document, DocumentRevision, User, VoiceEvent
from qms_os.policy import Mode
from qms_os.providers.contract import DataClass, EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError
from qms_os.providers.speech import (
    SIMULATED_TTS_ID,
    SIMULATED_TTS_VERSION,
    SPEECH_SYNTHESIS,
    SimulatedSpeechSynthesizer,
    SpeechRegistry,
    SynthesisUnavailable,
    default_speech_registry,
    placeholder_audio_sha256,
)
from qms_os.retrieval.adapters import PgFtsAdapter

CHAT = "/api/v1/simulator/chat"
VOICE_ROUTE = "/api/v1/simulator/voice"
EVENTS = "/api/v1/simulator/voice/events"
PAIRS = {"V1": "G1", "V2": "G5", "V3": "G10", "V4": "G11"}          # ADR 0010, voice golden cases
V5_SAID = "Is the audit report issued within fifteen working days?"
SAME = ("written_response", "spoken_summary", "citations", "policy_status", "approval_state", "revision_filter",
        "generated_by", "integration_mode")
UNVERIFIED = "Unverified voice transcript"


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _count(s, model) -> int:
    return s.scalar(select(func.count()).select_from(model))


def _actions(s, action: str) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))


@pytest.fixture
def va(ax, engine, clock):  # noqa: F811
    clock.d = GS.TODAY
    with ax.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            _index_all(s, PgFtsAdapter(s))                       # pg-fts index entries, committed
        people = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
        for who, uid in IDS.items():
            VOICE.enrol(s, uid, people[who])
        s.commit()
        uids = {k: u.id for k, u in people.items()}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=ax.store)
    client = TestClient(app)

    class Va:
        session = ax.session
        store = ax.store
        uid = uids

        def __init__(self):
            self.app = app

        @property
        def tts(self) -> SimulatedSpeechSynthesizer:
            return app.state.speech.synthesizer()

        def _h(self, who: str) -> dict:
            return {TestIdentityProvider.header: str(uids[who])}

        def send(self, case_id: str, event_id: str | None = None) -> dict:
            case = VF.BY_ID[case_id]
            body = {"event_id": event_id or f"ev-{case_id}", "channel_message_id": f"9{case_id[1:]:0>4}",
                    "session_id": "sess-1", "channel_user_id": IDS[case.speaker],
                    "audio_base64": base64.b64encode(VF.recording(case_id)).decode("ascii"),
                    "audio_mime": "audio/ogg", "duration_ms": case.duration_ms}
            r = client.post(VOICE_ROUTE, json=body, headers=self._h(case.speaker))
            assert r.status_code == 200, r.text
            return r.json()

        def confirm(self, case_id: str, event_id: str | None = None):
            event_id = event_id or f"ev-{case_id}"
            who = VF.BY_ID[case_id].speaker
            view = client.get(f"{EVENTS}/{event_id}", headers=self._h(who)).json()
            r = client.post(f"{EVENTS}/{event_id}/confirm", headers=self._h(who),
                            json={"version": 1, "text_sha256": view["transcript"]["text_sha256"],
                                  "acknowledged": [it["id"] for it in view["clarification"]["items"]]})
            assert r.status_code == 200 and r.json()["status"] == "confirmed", r.text
            return r

        def correct(self, case_id: str, text: str):
            who = VF.BY_ID[case_id].speaker
            r = client.post(f"{EVENTS}/ev-{case_id}/correct", headers=self._h(who),
                            json={"version": 1, "text_sha256": _sha(VF.BY_ID[case_id].transcript), "text": text})
            assert r.status_code == 200 and r.json()["status"] == "corrected", r.text
            return r

        def answer(self, case_id: str, who: str | None = None, event_id: str | None = None):
            return client.post(f"{EVENTS}/{event_id or f'ev-{case_id}'}/answer",
                               headers=self._h(who or VF.BY_ID[case_id].speaker))

        def typed(self, g: GS.Golden, event_id: str) -> dict:
            r = client.post(CHAT, json={"event_id": event_id, "session_id": "sess-1", "text": g.question},
                            headers=self._h(g.asker))
            assert r.status_code == 200, r.text
            return r.json()

        def cli(self, *args):
            out = io.StringIO()
            rc = cli(list(args), env={"QMS_MODE": "test", "QMS_EVIDENCE_DIR": str(ax.store.root)},
                     today=lambda: GS.TODAY, out=out, engine=engine)
            return rc, (json.loads(out.getvalue()) if out.getvalue() else None)

        def http(self, who: str):
            from conftest import _As
            return _As(client, self._h(who))

    return Va()


# ---------- exit criterion 1: V1 to V4 give the same written response as the typed question ----------

@pytest.mark.parametrize("case_id", sorted(PAIRS))
def test_v1_to_v4_give_the_same_written_response_as_the_typed_question(va, case_id):
    g = GS.BY_ID[PAIRS[case_id]]
    assert VF.BY_ID[case_id].transcript == g.question and VF.BY_ID[case_id].speaker == g.asker
    va.send(case_id)
    va.confirm(case_id)
    r = va.answer(case_id)
    assert r.status_code == 200, r.text
    b = r.json()
    voiced, typed = b["response"], va.typed(g, f"typed-{case_id}")
    assert {k: voiced[k] for k in SAME} == {k: typed[k] for k in SAME}
    assert [c["citation"] for c in voiced["citations"]] == list(g.expect)        # the golden citation strings
    if not g.expect:                                                              # V4: G11's reply, byte for byte
        assert (voiced["policy_status"], voiced["written_response"], voiced["spoken_summary"]) == \
            ("no_authorised_source", A.NO_AUTHORISED_SOURCE, A.NO_AUTHORISED_SOURCE_SPOKEN)
    assert "speech" not in typed                                                  # text chat is unchanged
    assert (b["status"], b["transcript"]["status"], b["transcript"]["version"]) == (voiced["policy_status"],
                                                                                    "confirmed", 2)
    assert b["transcript"]["label"] == TR.LABELS["confirmed"] and b["approval_notice"] is None


def test_the_cross_role_case_is_filtered_as_for_typed_questions(va):
    """V3 (MA) is answered from the confidential FXD-06; V4, the same words from the auditor, is not."""
    for case_id in ("V3", "V4"):
        va.send(case_id)
        va.confirm(case_id)
    v3, v4 = (va.answer(c).json()["response"] for c in ("V3", "V4"))
    assert v3["policy_status"] == "answered" and {c["classification"] for c in v3["citations"]} == {"confidential"}
    assert v4["policy_status"] == "no_authorised_source" and v4["citations"] == []
    assert "Alder" not in v4["written_response"] + v4["spoken_summary"] + json.dumps(v4["speech"])


def test_v5_corrected_by_the_speaker_is_answered_from_the_corrected_words_as_g16(va):
    va.send("V5")
    va.correct("V5", V5_SAID)
    b = va.answer("V5").json()
    voiced = b["response"]
    typed = va.typed(GS.BY_ID["G16"], "typed-G16")
    assert {k: voiced[k] for k in SAME} == {k: typed[k] for k in SAME}
    assert [c["citation"] for c in voiced["citations"]] == list(GS.BY_ID["G16"].expect)
    assert (b["transcript"]["status"], b["transcript"]["label"]) == ("corrected", TR.LABELS["corrected"])
    with va.session() as s:                    # the question answered is the speaker's text, numbers as corrected
        ev = s.scalar(select(VoiceEvent).where(VoiceEvent.event_id == "ev-V5"))
        person = s.get(User, ev.person_id)
        row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.event_id == "ev-V5"))
        assert row.channel == VOICE.CHANNEL_VOICE_SIMULATOR
        assert row.request_sha256 == SIM.request_sha256(VA._event(ev, person, V5_SAID))
        assert row.request_sha256 != SIM.request_sha256(VA._event(ev, person, VF.BY_ID["V5"].transcript))


# ---------- exit criterion 2: the text sent to synthesis equals the checked spoken summary, byte for byte ----------

@pytest.mark.parametrize("case_id", sorted(PAIRS))
def test_the_text_sent_to_synthesis_equals_the_checked_spoken_summary_byte_for_byte(va, case_id):
    va.send(case_id)
    va.confirm(case_id)
    body = va.answer(case_id).json()["response"]
    sp, spoken = body["speech"], body["spoken_summary"]
    assert va.tts.given == [spoken] and va.tts.given[0].encode("utf-8") == spoken.encode("utf-8")
    assert sp == {"status": "synthesised", "source": "spoken_summary", "text": spoken, "text_sha256": _sha(spoken),
                  "audio_sha256": placeholder_audio_sha256(spoken), "audio_placeholder": True,
                  "provider_id": SIMULATED_TTS_ID, "provider_version": SIMULATED_TTS_VERSION,
                  "integration_mode": "simulated"}
    assert C.problems(sp["text"], body["written_response"], body["citations"]) == []   # R-91 holds on the text sent
    assert sp["text"] != body["written_response"]                # composed separately, not the written text read
    with va.session() as s:                                      # the SHA-256 recorded with the stored response
        row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.event_id == f"ev-{case_id}"))
        assert row.response["speech"] == sp and row.policy_status == body["policy_status"]
        given = _actions(s, "voice.answer.given")
        assert len(given) == 1 and given[0].detail["speech_text_sha256"] == _sha(spoken)
        assert given[0].detail["audio_sha256"] == sp["audio_sha256"] and given[0].detail["speech_status"] == \
            "synthesised"
        assert spoken not in json.dumps(given[0].detail)          # ids and hashes only, never the text


# ---------- exit criterion 3: mutations removing the byte-equality check and the R-91 check are caught ----------

def _with_extra_number(monkeypatch):
    original = A.spoken_summary
    monkeypatch.setattr(A, "spoken_summary", lambda cites: original(cites) + " Allow 45 days.")


def _held_when_the_summary_contradicts_the_written_response(va, monkeypatch) -> None:
    """R-91 on the voice path: a summary with a number absent from the written response is held; nothing is
    sent to synthesis."""
    _with_extra_number(monkeypatch)
    va.send("V1")
    va.confirm("V1")
    b = va.answer("V1").json()
    assert b["status"] == "held"
    r = b["response"]
    assert (r["written_response"], r["spoken_summary"], r["citations"]) == ("", "", [])
    assert r["speech"] == {"status": "not_spoken", "reason": "held", "source": "spoken_summary"}
    assert va.tts.given == [] and va.tts.health_checks == 0
    with va.session() as s:
        assert [e.detail["rules"] for e in _actions(s, "channel.response.held")] == [["number"]]


def test_a_spoken_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken(va, monkeypatch):
    _held_when_the_summary_contradicts_the_written_response(va, monkeypatch)


def test_mutation_removing_the_r91_check_is_caught(va, monkeypatch):
    monkeypatch.setattr(C, "problems", lambda *_a, **_k: [])
    with pytest.raises(AssertionError):
        _held_when_the_summary_contradicts_the_written_response(va, monkeypatch)
    assert any("45 days" in t for t in va.tts.given)              # without the check the contradiction is spoken


class _Unfaithful(SimulatedSpeechSynthesizer):
    """A synthesiser whose own account of what it speaks is not the text it was given, byte for byte."""

    def __init__(self, how: str):
        super().__init__()
        self.how = how

    def synthesize(self, text, *, data_class):
        out = super().synthesize(text, data_class=data_class)
        if self.how == "added_number":
            return replace(out, text=text + " Allow 45 days.", text_sha256=_sha(text + " Allow 45 days."))
        if self.how == "trailing_space":
            return replace(out, text=text + " ", text_sha256=_sha(text + " "))
        if self.how == "other_sha256":
            return replace(out, text_sha256=_sha(text + "."))
        raise AssertionError(self.how)


def _held_when_the_speech_is_not_the_checked_summary(va, how: str) -> None:
    va.app.state.speech = SpeechRegistry([va.app.state.speech.recognizer()], [_Unfaithful(how)])
    va.send("V1")
    va.confirm("V1")
    b = va.answer("V1").json()
    assert b["status"] == "held"
    r = b["response"]
    assert (r["written_response"], r["spoken_summary"], r["citations"]) == ("", "", [])
    assert r["speech"] == {"status": "not_spoken", "reason": "speech_text_mismatch", "source": "spoken_summary"}
    with va.session() as s:
        assert [e.detail["rules"] for e in _actions(s, "channel.response.held")] == [["speech_text"]]
        assert s.scalar(select(AgentChannelEvent.policy_status)) == "held"


@pytest.mark.parametrize("how", ["added_number", "trailing_space", "other_sha256"])
def test_speech_that_is_not_the_checked_summary_byte_for_byte_is_held(va, how):
    _held_when_the_speech_is_not_the_checked_summary(va, how)


def test_mutation_removing_the_byte_equality_check_is_caught(va, monkeypatch):
    monkeypatch.setattr(VA, "speech_text_matches", lambda *_a, **_k: True)
    with pytest.raises(AssertionError):
        _held_when_the_speech_is_not_the_checked_summary(va, "trailing_space")


# ---------- exit criterion 4: a failing TTS health gives the written response, speech unavailable ----------

def test_a_failing_tts_health_gives_the_written_response_with_a_speech_unavailable_status(va):
    va.tts.outage = True
    va.send("V1")
    va.confirm("V1")
    b = va.answer("V1").json()
    voiced, typed = b["response"], va.typed(GS.BY_ID["G1"], "typed-G1")
    assert b["status"] == "answered" and {k: voiced[k] for k in SAME} == {k: typed[k] for k in SAME}
    assert voiced["speech"] == {"status": "unavailable", "reason": "health_failed", "source": "spoken_summary"}
    assert va.tts.given == [] and va.tts.health_checks == 1
    with va.session() as s:
        assert _actions(s, "voice.answer.given")[0].detail["speech_status"] == "unavailable"


class _FailsToSpeak(SimulatedSpeechSynthesizer):
    def synthesize(self, text, *, data_class):
        raise SynthesisUnavailable("down after its health check")


@pytest.mark.parametrize("synthesizers, reason", [([], "not_configured"), ([_FailsToSpeak()], "synthesis_failed")])
def test_no_synthesiser_or_a_failed_synthesis_gives_the_written_response_too(va, synthesizers, reason):
    va.app.state.speech = SpeechRegistry([va.app.state.speech.recognizer()], synthesizers)
    va.send("V2")
    va.confirm("V2")
    b = va.answer("V2").json()
    assert b["status"] == "answered" and b["response"]["written_response"]
    assert [c["citation"] for c in b["response"]["citations"]] == list(GS.BY_ID["G5"].expect)
    assert b["response"]["speech"] == {"status": "unavailable", "reason": reason, "source": "spoken_summary"}


# ---------- only a decided transcript, only for its speaker, only through text_for_answer ----------

@pytest.mark.parametrize("case_id", sorted(VF.BY_ID))
def test_an_unverified_transcript_is_not_answered(va, monkeypatch, case_id):
    def boom(*_a, **_k):
        raise AssertionError("answers.answer was called for an unverified transcript")
    monkeypatch.setattr(A, "answer", boom)
    va.send(case_id)
    r = va.answer(case_id)
    assert r.status_code == 409
    b = r.json()
    assert (b["status"], b["reason"]) == ("refused", "transcript_unverified")
    assert b["view"]["transcript"]["label"] == UNVERIFIED and b["view"]["status"] == "awaiting_confirmation"
    assert va.tts.given == [] and va.tts.health_checks == 0
    with va.session() as s:
        assert _count(s, AgentChannelEvent) == 0
        assert [e.detail["reason"] for e in _actions(s, "voice.answer.refused")] == ["transcript_unverified"]


def test_the_answer_reaches_the_transcript_only_through_text_for_answer(va, monkeypatch):
    va.send("V1")
    va.confirm("V1")

    def refuse_all(_s, _ev):
        raise TR.TranscriptUnverified("refused by the test")
    monkeypatch.setattr(TR, "text_for_answer", refuse_all)          # a confirmed transcript is now refused too
    assert va.answer("V1").status_code == 409
    with va.session() as s:
        assert _count(s, AgentChannelEvent) == 0


def test_only_the_speaker_may_ask_for_the_answer(va):
    va.send("V1")
    va.confirm("V1")
    unknown = va.answer("V1", event_id="ev-none")
    assert unknown.status_code == 404
    assert unknown.json() == {"event_id": "ev-none", "status": "not_found", "detail": TR.NOT_FOUND}
    for who in sorted(set(va.uid) - {"qa_auditor"}):                  # every other fixture person, MA included
        r = va.answer("V1", who=who)
        assert r.status_code == 404 and r.json() == {"event_id": "ev-V1", "status": "not_found",
                                                     "detail": TR.NOT_FOUND}, who
    assert va.tts.given == []
    with va.session() as s:
        assert _count(s, AgentChannelEvent) == 0
        reasons = [e.detail["reason"] for e in _actions(s, "voice.answer.refused")]
        assert reasons == ["unknown_event"] + ["not_speaker"] * (len(va.uid) - 1)
    assert va.answer("V1").status_code == 200


def test_after_the_enrolment_is_revoked_the_answer_is_refused(va):
    va.send("V1")
    va.confirm("V1")
    with va.session() as s:
        VOICE.revoke(s, IDS["qa_auditor"], "test")
        s.commit()
    r = va.answer("V1")
    assert r.status_code == 403 and r.json()["reason"] == "enrolment_revoked"
    with va.session() as s:
        assert _count(s, AgentChannelEvent) == 0


def test_the_same_answer_request_again_returns_the_stored_response_and_writes_nothing(va, monkeypatch):
    va.send("V1")
    va.confirm("V1")
    first = va.answer("V1")
    with va.session() as s:
        audits = _count(s, AuditEvent)
    calls: list[int] = []
    original = A.answer
    monkeypatch.setattr(A, "answer", lambda *a, **k: calls.append(1) or original(*a, **k))
    again = va.answer("V1")
    assert again.status_code == 200 and again.content == first.content
    assert calls == [] and len(va.tts.given) == 1 and va.tts.health_checks == 1
    with va.session() as s:
        assert _count(s, AuditEvent) == audits and _count(s, AgentChannelEvent) == 1


def test_the_speech_block_is_optional_and_text_responses_are_unchanged():
    plain = DualPayloadAgentResponse("e-1", "r-1", "Written.", "Spoken.", (), "answered", "not_applicable",
                                     "approved_in_effect", "extractive/1", "simulated", "t-1")
    assert "speech" not in plain.body() and DualPayloadAgentResponse.from_body(plain.body()) == plain
    spoken = {"status": "synthesised", "text": "Spoken.", "text_sha256": _sha("Spoken."), "audio_sha256": "0" * 64}
    voiced = replace(plain, speech=spoken)
    assert voiced.body()["speech"] == spoken and DualPayloadAgentResponse.from_body(voiced.body()) == voiced
    held = DualPayloadAgentResponse("e-1", "r-1", "", "", (), "held", "not_applicable", "approved_in_effect",
                                    "extractive/1", "simulated", "t-1")
    for bad in ({"status": "spoken"}, {"status": "synthesised"}, {"status": "unavailable", "text": "x"}):
        with pytest.raises(AssertionError):
            replace(plain, speech=bad)
    with pytest.raises(AssertionError):                                # a held response carries no speech
        replace(held, speech=spoken)
    assert replace(held, speech={"status": "not_spoken"}).speech == {"status": "not_spoken"}


# ---------- the simulated synthesiser and the speech registry (R-106 B) ----------

def test_the_simulated_synthesiser_records_the_exact_text_and_returns_a_placeholder_hash():
    t = SimulatedSpeechSynthesizer()
    assert (t.spec.provider_id, t.spec.family, t.spec.base_egress, t.spec.integration_mode) == \
        (SIMULATED_TTS_ID, SPEECH_SYNTHESIS, EgressClass.LOCAL, IntegrationMode.SIMULATED)
    out = t.synthesize("Review every 24 months.", data_class=DataClass.CONFIDENTIAL)
    assert t.given == ["Review every 24 months."] and t.health() is True
    assert (out.text, out.text_sha256) == ("Review every 24 months.", _sha("Review every 24 months."))
    assert out.audio_sha256 == placeholder_audio_sha256("Review every 24 months.") and out.audio_placeholder
    assert t.synthesize("Review every 24 months.", data_class=DataClass.CONFIDENTIAL).audio_sha256 == \
        out.audio_sha256 != placeholder_audio_sha256("Review every 25 months.")
    down = SimulatedSpeechSynthesizer(outage=True)
    assert down.health() is False
    with pytest.raises(SynthesisUnavailable):
        down.synthesize("x", data_class=DataClass.PUBLIC)
    assert down.given == []


def test_the_speech_registry_refuses_a_synthesiser_that_is_not_simulated():
    class Other(SimulatedSpeechSynthesizer):
        def __init__(self, mode):
            super().__init__()
            self.spec = ProviderSpec("other-tts", SPEECH_SYNTHESIS, EgressClass.LOCAL, mode)

    for mode in (IntegrationMode.TEST, IntegrationMode.LIVE):
        with pytest.raises(ProviderConfigError, match="only simulated speech providers"):
            SpeechRegistry([], [Other(mode)])
    with pytest.raises(ProviderConfigError, match="registered twice"):
        SpeechRegistry([], [SimulatedSpeechSynthesizer(), SimulatedSpeechSynthesizer()])
    for mode in (Mode.TEST, Mode.DEMO):
        assert default_speech_registry(mode).synthesizer_ids() == [SIMULATED_TTS_ID]
    assert default_speech_registry(Mode.OPERATIONAL).synthesizer() is None


# ---------- a spoken "approve", answered, changes no approval state (R-108) ----------

def test_answering_a_spoken_approve_changes_no_approval_state(va, engine):
    with va.session() as s:                                           # a pending approval: FXD-01 rev C submitted
        qa_head = s.scalar(select(User).where(User.email.startswith("qa_head@")))
        doc = s.scalar(select(Document).where(Document.doc_ref == "FXD-01"))
        rev = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                      DocumentRevision.revision_label == "C"))
        DS.submit_revision(s, qa_head, rev.id)
        s.commit()
        rev_id, digest = rev.id, rev.submitted_digest
        before = {k: v for k, v in _snapshot(s).items() if k != "agent_channel_events"}

    writes: list[str] = []

    def capture(conn, cursor, statement, params, context, executemany):
        head = statement.lstrip().split(None, 3)
        if head and head[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        va.send("V6")                                                 # MA: "Approve revision C of ..."
        va.confirm("V6")
        b = va.answer("V6").json()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert b["approval_notice"] == TR.APPROVAL_NOTICE and b["response"]["approval_state"] == "not_applicable"
    written = {w.split()[2 if w.lstrip().upper().startswith(("INSERT", "DELETE")) else 1].strip('"').lower()
               for w in writes}
    assert written <= {"voice_events", "voice_transcripts", "evidence_objects", "audit_events",
                       "agent_channel_events"}, written
    with va.session() as s:
        assert {k: v for k, v in _snapshot(s).items() if k != "agent_channel_events"} == before
        r = s.get(DocumentRevision, rev_id)
        assert (r.status, r.submitted_digest) == ("draft", digest)
    # the approval was genuinely pending: the approval route, with its own checks, still works afterwards
    r = va.http("ma").post(f"/api/v1/documents/revisions/{rev_id}/approve", {"digest": digest})
    assert r.status_code == 200, r.text


# ---------- the CLI form ----------

def test_the_cli_answers_a_decided_transcript_as_its_speaker(va):
    va.send("V1")
    va.send("V2")
    va.confirm("V1")
    rc, b = va.cli("voice-answer", "--event-id", "ev-V1", "--channel-user-id", IDS["qa_auditor"])
    typed = va.typed(GS.BY_ID["G1"], "typed-G1")
    assert rc == 0 and {k: b["response"][k] for k in SAME} == {k: typed[k] for k in SAME}
    assert b["response"]["speech"]["status"] == "synthesised"
    assert b["response"]["speech"]["text"] == typed["spoken_summary"]
    rc2, again = va.cli("voice-answer", "--event-id", "ev-V1", "--channel-user-id", IDS["qa_auditor"])
    assert (rc2, again) == (0, b)                                     # the stored response
    rc, refused = va.cli("voice-answer", "--event-id", "ev-V1", "--channel-user-id", IDS["ma"])
    assert rc == 2 and refused == {"event_id": "ev-V1", "status": "not_found", "detail": TR.NOT_FOUND}
    rc, unverified = va.cli("voice-answer", "--event-id", "ev-V2", "--channel-user-id", IDS["qa_auditor"])
    assert rc == 2 and unverified["reason"] == "transcript_unverified"
    with va.session() as s:
        assert [e.actor_id for e in _actions(s, "voice.answer.given")] == [va.uid["qa_auditor"]]
