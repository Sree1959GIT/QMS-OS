"""The simulated voice channel (MVP-3 slice 1; ADR 0010 (a) to (d); R-104 B, R-105 B, R-107 A, R-115). Mode
``simulated``; synthetic voice originals only (``qms_os/channels/voice_fixtures.py``, generated at run time).

Exit criteria (ADR 0010, *Slices*, row 1), one section each below:
- a voice event stores its synthetic original by hash (refused types and sizes refused before storing);
- the ``simulated`` ASR returns the fixture transcript as ``unverified``;
- a repeated update id gives one event and one work item;
- an unenrolled id or a display name alone is ``refused`` with no text.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from test_answers import _store

from qms_os.auth.testing import TestIdentityProvider
from qms_os.channels import simulator as SIM
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_fixtures as VF
from qms_os.channels.__main__ import main as cli
from qms_os.channels.contract import InboundAgentEvent, PrincipalRef
from qms_os.db import make_sessionmaker
from qms_os.evidence import service as EV
from qms_os.evidence.contract import AUDIO_MAX_BYTES
from qms_os.main import create_app
from qms_os.models import (
    AgentChannelEvent,
    AuditEvent,
    EvidenceObject,
    User,
    VoiceEvent,
    VoiceTranscript,
)
from qms_os.policy import Mode
from qms_os.providers.contract import EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError
from qms_os.providers.speech import (
    SIMULATED_ASR_ID,
    SIMULATED_ASR_VERSION,
    SimulatedSpeechRecognizer,
    SpeechRegistry,
    default_speech_registry,
)

VOICE_ROUTE = "/api/v1/simulator/voice"
TEST_ENV = {"QMS_MODE": "test"}
IDS = {"qa_auditor": "700001", "ma": "700002"}         # synthetic numeric channel user ids


def _count(s, model) -> int:
    return s.scalar(select(func.count()).select_from(model))


def _actions(s, action: str) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))


@pytest.fixture
def vx(engine, tmp_path, monkeypatch, clock):
    store = _store(tmp_path, monkeypatch)
    maker = make_sessionmaker(engine)
    with maker() as s:
        people = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
        for who, uid in IDS.items():
            VOICE.enrol(s, uid, people[who])
        s.commit()
        uids = {k: u.id for k, u in people.items()}
        names = {k: u.name for k, u in people.items()}
        emails = {k: u.email for k, u in people.items()}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=store)
    client = TestClient(app)

    class Vx:
        session = maker
        uid = uids
        name = names
        email = emails

        def __init__(self):
            self.store = store
            self.asr = app.state.speech.recognizer()
            self.app = app

        def body(self, case_id="V1", who="qa_auditor", event_id="ev-1", update_id="10001", **over):
            case = VF.BY_ID[case_id]
            b = {"event_id": event_id, "channel_message_id": update_id, "session_id": "sess-1",
                 "channel_user_id": IDS.get(who, who),
                 "audio_base64": base64.b64encode(VF.recording(case_id)).decode("ascii"),
                 "audio_mime": "audio/ogg", "duration_ms": case.duration_ms}
            b.update(over)
            return {k: v for k, v in b.items() if v is not None}

        def post(self, signed_in: str, body: dict):
            return client.post(VOICE_ROUTE, json=body, headers={TestIdentityProvider.header: str(uids[signed_in])})

        def cli(self, *args, env=None):
            out = io.StringIO()
            rc = cli(list(args), env=env or {**TEST_ENV, "QMS_EVIDENCE_DIR": str(store.root)}, out=out,
                     engine=engine)
            return rc, (json.loads(out.getvalue()) if out.getvalue() else None)

        def nothing_stored(self, s) -> bool:
            return (_count(s, VoiceEvent), _count(s, VoiceTranscript), _count(s, EvidenceObject),
                    list(self.store.iter_hashes())) == (0, 0, 0, [])

    return Vx()


# ---------- the synthetic recordings (R-107 A: generated, never a real voice) ----------

def _pages(data: bytes):
    pos = 0
    while pos < len(data):
        assert data[pos:pos + 4] == b"OggS"
        n = data[pos + 26]
        size = 27 + n + sum(data[pos + 27:pos + 27 + n])
        yield data[pos:pos + size]
        pos += size


@pytest.mark.parametrize("case_id", sorted(VF.BY_ID))
def test_each_fixture_recording_is_a_well_formed_synthetic_ogg_opus_container(case_id):
    data = VF.recording(case_id)
    assert data == VF.recording.__wrapped__(case_id)             # deterministic: the same bytes on every run
    assert EV.ogg_opus_header_ok(data)
    pages = list(_pages(data))
    for page in pages:                                            # every page checksum as RFC 3533 defines it
        zeroed = page[:22] + b"\0\0\0\0" + page[26:]
        assert struct.unpack_from("<I", page, 22)[0] == VF.ogg_crc(zeroed)
    assert pages[0][5] & 0x02 and pages[-1][5] & 0x04             # beginning and end of stream
    assert f"QMS_SYNTHETIC=1;CASE={case_id}".encode() in pages[1]
    assert len(data) < AUDIO_MAX_BYTES


def test_the_fixture_recordings_have_distinct_hashes():
    assert len(VF.case_by_sha256()) == len(VF.CASES)


# ---------- exit criterion 1: the synthetic original stored by hash; refused types and sizes before storing -------

def test_a_voice_event_stores_its_synthetic_original_by_hash(vx):
    r = vx.post("qa_auditor", vx.body())
    assert r.status_code == 200, r.text
    data = VF.recording("V1")
    sha = hashlib.sha256(data).hexdigest()
    assert r.json()["audio"] == {"sha256": sha, "mime": "audio/ogg", "duration_ms": VF.BY_ID["V1"].duration_ms}
    assert vx.store.read(sha) == data
    with vx.session() as s:
        obj = s.get(EvidenceObject, sha)
        assert (obj.mime, obj.owner_id, obj.classification, obj.synthetic, obj.size) == (
            "audio/ogg", vx.uid["qa_auditor"], "confidential", True, len(data))
        ev = s.scalar(select(VoiceEvent))
        assert (ev.audio_sha256, ev.person_id, ev.channel_message_id, ev.session_id, ev.integration_mode) == (
            sha, vx.uid["qa_auditor"], "10001", "sess-1", "simulated")
        assert s.scalar(select(VoiceTranscript)).audio_sha256 == sha


def _not_ogg() -> bytes:
    return b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + bytes(24)


def _oversized() -> bytes:
    data = VF.recording("V1")
    return data + bytes(AUDIO_MAX_BYTES + 1 - len(data))


REFUSED_AUDIO = {
    "type audio/mpeg": ("audio/mpeg", lambda: VF.recording("V1"), "audio_mime must be one of audio/ogg"),
    "type text/plain": ("text/plain", lambda: b"How often must controlled documents be reviewed?",
                        "audio_mime must be one of audio/ogg"),
    "not an Ogg container": ("audio/ogg", _not_ogg, "not an Ogg container"),
    "over 1 MiB": ("audio/ogg", _oversized, "at most 1048576 bytes"),
    "not a synthetic fixture": ("audio/ogg", lambda: VF.recording("V1") + b"\0", "synthetic voice fixtures only"),
}


@pytest.mark.parametrize("case", sorted(REFUSED_AUDIO))
def test_refused_types_and_sizes_are_refused_before_anything_is_stored(vx, case):
    mime, data, message = REFUSED_AUDIO[case]
    r = vx.post("qa_auditor", vx.body(audio_mime=mime, audio_base64=base64.b64encode(data()).decode("ascii")))
    assert r.status_code == 422, r.text
    assert message in r.text
    with vx.session() as s:
        assert vx.nothing_stored(s)
        assert not _actions(s, "voice.event.received")
    assert vx.asr.calls == 0


def test_the_audio_size_limit_holds_in_the_evidence_store_itself():
    with pytest.raises(EV.RuleViolation, match="at most 1048576 bytes"):
        EV.check_content(_oversized(), "audio/ogg")
    EV.check_content(VF.recording("V1"), "audio/ogg")


def test_a_voice_original_is_never_read_back_without_a_grant(vx):
    """The stored original is evidence like any other (R-51): the speaker reads it only through the grant rules."""
    vx.post("qa_auditor", vx.body())
    sha = VF.recording_sha256("V1")
    with vx.session() as s:
        viewer = s.scalar(select(User).where(User.role == "VIEWER"))
        with pytest.raises(EV.NotFound):
            EV.read_content(s, vx.store, viewer, sha)


# ---------- exit criterion 2: the simulated ASR returns the fixture transcript as unverified ----------

@pytest.mark.parametrize("case_id", sorted(VF.BY_ID))
def test_the_simulated_recogniser_returns_the_fixture_transcript_as_unverified(vx, case_id):
    case = VF.BY_ID[case_id]
    r = vx.post(case.speaker, vx.body(case_id, who=case.speaker, event_id=f"ev-{case_id}"))
    assert r.status_code == 200, r.text
    t = r.json()["transcript"]
    assert r.json()["status"] == "awaiting_confirmation"
    assert t == {"version": 1, "status": "unverified", "label": "Unverified voice transcript",
                 "text": case.transcript, "confidences": [{"word": w, "confidence": c} for w, c in case.words],
                 "provider_id": SIMULATED_ASR_ID, "provider_version": SIMULATED_ASR_VERSION,
                 "integration_mode": "simulated"}
    with vx.session() as s:
        row = s.scalar(select(VoiceTranscript))
        assert (row.version_no, row.status, row.text, row.decided_by_id, row.decided_at, row.data_class,
                row.provider_id, row.integration_mode) == (1, "unverified", case.transcript, None, None,
                                                            "confidential", SIMULATED_ASR_ID, "simulated")
        # nothing is answered from an unverified transcript (R-108): no answer, no chat event
        assert _count(s, AgentChannelEvent) == 0
        assert not [e for e in s.scalars(select(AuditEvent)) if e.action.startswith("answer")]
        received = _actions(s, "voice.event.received")
        assert len(received) == 1 and case.transcript not in json.dumps(received[0].detail)
    assert vx.asr.calls == 1


def test_the_misrecognised_number_is_kept_as_recognised_with_its_low_confidence(vx):
    """V5: "fifty" for "fifteen"; slice 2 asks the speaker. Here the transcript keeps what was recognised."""
    r = vx.post("qa_auditor", vx.body("V5"))
    words = {c["word"]: c["confidence"] for c in r.json()["transcript"]["confidences"]}
    assert "fifty" in r.json()["transcript"]["text"] and words["fifty"] < 0.5


def test_the_cli_sends_a_fixture_and_gets_the_same_unverified_transcript(vx):
    rc, receipt = vx.cli("voice", "--fixture", "V2", "--channel-user-id", IDS["qa_auditor"], "--event-id", "c-1",
                         "--update-id", "20001")
    assert rc == 0, receipt
    assert receipt["transcript"]["status"] == "unverified"
    assert receipt["transcript"]["text"] == VF.BY_ID["V2"].transcript
    assert receipt["audio"]["sha256"] == VF.recording_sha256("V2")


# ---------- exit criterion 3: a repeated update id gives one event and one work item ----------

def test_a_repeated_update_id_gives_one_event_and_one_work_item(vx):
    first = vx.post("qa_auditor", vx.body())
    with vx.session() as s:
        audits = _count(s, AuditEvent)
    # the same update again, even with a display name added (never part of the request)
    again = vx.post("qa_auditor", vx.body(display_name="Someone Else"))
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == first.json()
    with vx.session() as s:
        assert (_count(s, VoiceEvent), _count(s, VoiceTranscript), _count(s, EvidenceObject)) == (1, 1, 1)
        assert _count(s, AuditEvent) == audits                    # the repeat wrote nothing
        assert len(_actions(s, "voice.event.received")) == 1
        assert len(_actions(s, "evidence.stored")) == 1 and not _actions(s, "evidence.duplicate")
    assert vx.asr.calls == 1


def test_a_repeated_update_through_the_cli_replays_the_receipt(vx):
    args = ("voice", "--fixture", "V1", "--channel-user-id", IDS["qa_auditor"], "--event-id", "c-7",
            "--update-id", "30007")
    rc1, r1 = vx.cli(*args)
    rc2, r2 = vx.cli(*args)
    assert (rc1, rc2) == (0, 0) and r1 == r2
    with vx.session() as s:
        assert (_count(s, VoiceEvent), _count(s, VoiceTranscript)) == (1, 1)


@pytest.mark.parametrize("change", ["another recording, same update id", "another update id, same event id",
                                    "another event id, same update id", "another sender, same update id"])
def test_a_reused_update_id_or_event_id_with_another_request_is_refused_not_replayed(vx, change):
    assert vx.post("qa_auditor", vx.body()).status_code == 200
    body, who = {
        "another recording, same update id": (vx.body("V2"), "qa_auditor"),
        "another update id, same event id": (vx.body(update_id="10002"), "qa_auditor"),
        "another event id, same update id": (vx.body(event_id="ev-2"), "qa_auditor"),
        "another sender, same update id": (vx.body("V3", who="ma", event_id="ev-2"), "ma"),
    }[change]
    r = vx.post(who, body)
    assert r.status_code == 403
    assert r.json() == VOICE.refused_receipt(VOICE.InboundVoiceMessage(
        body["event_id"], body["channel_message_id"], "s", None, datetime.now(UTC), b"", "", 1))
    with vx.session() as s:
        assert (_count(s, VoiceEvent), _count(s, VoiceTranscript)) == (1, 1)
        assert [e.detail["reason"] for e in _actions(s, "voice.event.refused")] == ["event_conflict"]


# ---------- exit criterion 4: an unenrolled id or a display name alone is refused with no text ----------

def _refusal(vx, s, reason: str, r) -> None:
    assert r.status_code == 403, r.text
    assert set(r.json()) == {"event_id", "channel", "status", "integration_mode"}
    assert r.json()["status"] == "refused"
    assert "transcript" not in r.text and "How often" not in r.text
    assert vx.nothing_stored(s)
    assert [e.detail["reason"] for e in _actions(s, "voice.event.refused")] == [reason]
    assert vx.asr.calls == 0


def test_a_display_name_alone_is_refused_with_no_text(vx):
    r = vx.post("qa_auditor", vx.body(channel_user_id=None, display_name=vx.name["qa_auditor"]))
    with vx.session() as s:
        _refusal(vx, s, "no_channel_user_id", r)


def test_an_unenrolled_id_is_refused_even_with_the_right_display_name(vx):
    r = vx.post("qa_auditor", vx.body(who="999999", display_name=vx.name["qa_auditor"]))
    with vx.session() as s:
        _refusal(vx, s, "not_enrolled", r)


def test_an_id_enrolled_for_someone_else_is_refused(vx):
    """Over HTTP the channel user id must be enrolled for the signed-in person; the refusal does not say whose."""
    r = vx.post("qa_auditor", vx.body(who="ma"))
    with vx.session() as s:
        _refusal(vx, s, "not_enrolled", r)


def test_a_revoked_enrolment_is_refused(vx):
    with vx.session() as s:
        VOICE.revoke(s, IDS["qa_auditor"], "device lost (synthetic)")
        s.commit()
    r = vx.post("qa_auditor", vx.body())
    with vx.session() as s:
        _refusal(vx, s, "not_enrolled", r)


def test_an_inactive_person_is_refused(vx):
    with vx.session() as s:
        s.get(User, vx.uid["ma"]).active = False
        s.commit()
    msg = VOICE.InboundVoiceMessage("ev-1", "10001", "s", IDS["ma"], datetime.now(UTC), VF.recording("V3"),
                                    "audio/ogg", 2800)
    with vx.session() as s:
        receipt = VOICE.receive(s, msg, vx.store, vx.asr)
        s.commit()
        assert receipt["status"] == "refused" and "transcript" not in receipt
        assert vx.nothing_stored(s)
        assert [e.detail["reason"] for e in _actions(s, "voice.event.refused")] == ["inactive_principal"]


@pytest.mark.parametrize("args,reason", [
    (("--display-name", "Fixture Auditor (Quality)"), "no_channel_user_id"),
    (("--channel-user-id", "999999"), "not_enrolled"),
])
def test_the_cli_refuses_a_display_name_alone_or_an_unenrolled_id(vx, args, reason):
    rc, receipt = vx.cli("voice", "--fixture", "V1", *args)
    assert rc == 2 and receipt["status"] == "refused" and "transcript" not in receipt
    with vx.session() as s:
        assert vx.nothing_stored(s)
        assert [e.detail["reason"] for e in _actions(s, "voice.event.refused")] == [reason]


# ---------- enrolment, records and providers (R-115) ----------

def test_an_id_or_a_person_has_one_active_enrolment_and_the_cli_enrols_and_revokes(vx):
    with vx.session() as s:
        auditor = s.get(User, vx.uid["qa_auditor"])
        with pytest.raises(VOICE.Conflict):
            VOICE.enrol(s, "700009", auditor)                      # the person already has one
        with pytest.raises(VOICE.Conflict):
            VOICE.enrol(s, IDS["ma"], s.scalar(select(User).where(User.role == "VIEWER")))   # the id is taken
        with pytest.raises(SIM.ServiceError):
            VOICE.enrol(s, "12a", auditor)
    rc, out = vx.cli("voice-revoke", "--channel-user-id", IDS["qa_auditor"], "--reason", "synthetic")
    assert rc == 0 and out["revoked"] is True
    rc, out = vx.cli("voice-enrol", "--channel-user-id", "700009", "--person-email", vx.email["qa_auditor"])
    assert rc == 0 and out["channel_user_id"] == "700009"
    rc, receipt = vx.cli("voice", "--fixture", "V1", "--channel-user-id", "700009")
    assert rc == 0 and receipt["transcript"]["status"] == "unverified"


def test_voice_rows_refuse_changes_and_deletion_in_the_database(vx):
    from sqlalchemy.exc import DBAPIError
    assert vx.post("qa_auditor", vx.body()).status_code == 200
    for sql in ("update voice_events set session_id = 'x'", "delete from voice_events",
                "update voice_transcripts set status = 'confirmed'", "delete from voice_transcripts",
                "delete from voice_channel_enrolments",
                "update voice_channel_enrolments set revoke_reason = 'x' where revoked_at is null"):
        with vx.session() as s, pytest.raises(DBAPIError, match=r"R-115"):
            s.execute(text(sql))
            s.flush()
    with vx.session() as s:                                         # revoking once is the one permitted change
        VOICE.revoke(s, IDS["ma"], "synthetic")
        s.commit()
    with vx.session() as s, pytest.raises(DBAPIError, match=r"R-115"):
        s.execute(text("update voice_channel_enrolments set revoked_at = null where revoked_at is not null"))
        s.flush()


def test_speech_registries_refuse_every_recogniser_that_is_not_simulated():
    class Other(SimulatedSpeechRecognizer):
        def __init__(self, mode):
            super().__init__()
            self.spec = ProviderSpec("other-asr", "speech-recognition", EgressClass.LOCAL, mode)
    for mode in (IntegrationMode.TEST, IntegrationMode.LIVE):
        with pytest.raises(ProviderConfigError, match="only simulated speech providers"):
            SpeechRegistry([Other(mode)])
    assert default_speech_registry(Mode.OPERATIONAL).recognizer() is None
    assert default_speech_registry(Mode.TEST).ids() == [SIMULATED_ASR_ID]


def test_without_a_store_or_a_recogniser_nothing_is_stored_or_transcribed(vx):
    msg = VOICE.InboundVoiceMessage("ev-1", "10001", "s", IDS["qa_auditor"], datetime.now(UTC),
                                    VF.recording("V1"), "audio/ogg", 3200)
    with vx.session() as s:
        for store, asr in ((None, vx.asr), (vx.store, None)):
            with pytest.raises(VOICE.VoiceUnavailable):
                VOICE.receive(s, msg, store, asr)
        assert vx.nothing_stored(s)


def test_the_voice_cli_refuses_operational_mode(vx):
    rc, out = vx.cli("voice", "--fixture", "V1", "--channel-user-id", IDS["qa_auditor"],
                     env={"QMS_MODE": "operational"})
    assert rc == 2 and out is None


def test_the_voice_fields_extend_the_event_contract_additively():
    """A text event's idempotency digest is unchanged by the voice fields (pinned before they were added)."""
    base = dict(event_id="ev-1", channel="simulator", channel_message_id="ev-1", session_id="sess-1",
                principal_ref=PrincipalRef(7, None), received_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
                text="How often must controlled documents be reviewed?")
    assert SIM.request_sha256(InboundAgentEvent(**base)) == \
        "8022b40ca56cb85bd47f389526a1042053be6ccde8c13a8747fac0d24c79d2e2"
    voice = InboundAgentEvent(**base, audio_sha256=VF.recording_sha256("V1"), audio_mime="audio/ogg",
                              duration_ms=3200)
    assert voice.request_body()["audio_sha256"] == VF.recording_sha256("V1")
    assert SIM.request_sha256(voice) != SIM.request_sha256(InboundAgentEvent(**base))
    for bad in ({"audio_sha256": VF.recording_sha256("V1")},
                {"audio_sha256": "x" * 64, "audio_mime": "audio/ogg", "duration_ms": 1},
                {"audio_sha256": VF.recording_sha256("V1"), "audio_mime": "audio/mpeg", "duration_ms": 1},
                {"audio_sha256": VF.recording_sha256("V1"), "audio_mime": "audio/ogg", "duration_ms": 60_001}):
        with pytest.raises(ValueError):
            InboundAgentEvent(**base, **bad)
