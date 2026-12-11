"""The simulated voice channel (MVP-3 slice 1; ADR 0010 (a) to (d); R-104 B, R-105 B, R-107 A, R-115). Mode
``simulated``; synthetic voice originals only (``voice_fixtures.py``). No Telegram, model or speech service is
called. The HTTP route (``api/simulator_routes.py``, ``POST /api/v1/simulator/voice``) and the CLI
(``python -m qms_os.channels voice``) both call ``receive``.

1. **Principal.** Only a numeric channel user id enrolled for an active person is accepted (``voice_channel_
   enrolments``; enrolled by the operator on the host, R-115). The display name is never used: a message with a
   display name and no user id, an unenrolled or revoked id, or (over HTTP) an id enrolled for someone other than
   the signed-in person is ``refused`` with no text, audited ``voice.event.refused`` with a reason code, and nothing
   is stored or transcribed.
2. **The original.** Checked before anything is stored: the type must be an audio type of R-50 (``audio/ogg``), the
   bytes at most 1 MiB with an Ogg/Opus header (no decoder, R-107 A), and the recording one of the synthetic voice
   fixtures (R-115). A refusal is 422 and stores nothing.
3. **Idempotency.** ``(channel, update id)`` and ``(channel, event id)`` are each unique. A repeat of the same update
   by the same principal with the same request (the SHA-256 of its canonical JSON; the display name is not part of
   it) returns the stored receipt and writes nothing: no audit event, no stored object, no recognition. Any other
   reuse of the update id or event id is refused (``event_conflict``).
4. **Recognition** by the ``simulated`` recogniser (``providers/speech.py``); the transcript is version 1,
   ``unverified``, labelled as an unverified voice transcript, with its clarification request (``clarify.py``).
   Nothing is answered: the speaker confirms or corrects it first (``transcripts.py``, slice 2, R-108, R-116);
   answers are slice 3.
5. **Unavailable** (503, nothing stored or recognised): no evidence store or no recogniser configured (reason
   ``not_configured``, R-115), or a recogniser whose ``health`` fails (reason ``recognition_down``, slice 5, R-119).
   The health check comes after the idempotency lookup, so a repeated update already received still returns its
   stored receipt while the recogniser is down.

A voice event is the ``voice_events`` row; its work item is the transcript awaiting the speaker's confirmation (one
``voice_transcripts`` row, version 1), so one event has exactly one work item until the speaker acts on it."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..evidence import service as EV
from ..evidence.contract import AUDIO_TYPES, EvidenceStore
from ..models import User, VoiceChannelEnrolment, VoiceEvent, VoiceTranscript
from ..providers.contract import DataClass
from ..providers.speech import NotRecognised, RecognitionUnavailable, SpeechRecognizer
from ..services.common import NotFound, RuleViolation, ServiceError, log
from ..timeutil import utcnow
from ..workflow.digest import dumps
from . import clarify as CL
from . import voice_fixtures as VF
from .contract import ID_PATTERN, INTEGRATION_MODE, MAX_VOICE_MS
from .simulator import EventInProgress, _nfc

CHANNEL_VOICE_SIMULATOR = "simulator-voice"
CHANNEL_USER_ID = re.compile(r"[0-9]{1,20}")
MAX_DISPLAY_NAME = 120
DATA_CLASS = DataClass.CONFIDENTIAL          # a voice message may hold anything the speaker says (R-115)
UNVERIFIED_LABEL = "Unverified voice transcript"
AWAITING_CONFIRMATION = "awaiting_confirmation"
REFUSAL_REASONS = ("no_channel_user_id", "not_enrolled", "inactive_principal", "event_conflict")


class Conflict(ServiceError):
    status_code = 409


class VoiceUnavailable(ServiceError):
    """No evidence store or speech recogniser is configured (``not_configured``), or the recogniser is down
    (``recognition_down``): nothing is stored or transcribed."""
    status_code = 503

    def __init__(self, message: str, reason: str = "not_configured"):
        super().__init__(message)
        self.reason = reason

    def body(self) -> dict:
        return {"detail": str(self), "reason": self.reason}


class AudioRefused(ServiceError):
    status_code = 422


@dataclass(frozen=True)
class InboundVoiceMessage:
    """A voice message as a channel delivers it, before any transcript exists."""
    event_id: str
    channel_message_id: str             # the update id
    session_id: str
    channel_user_id: str | None         # numeric, as the channel identifies the sender; None when it gave none
    received_at: datetime
    audio: bytes = field(repr=False)
    audio_mime: str = ""
    duration_ms: int = 0                # declared by the channel; not measured (no decoder)
    display_name: str | None = field(default=None, repr=False)   # never used to identify anyone
    channel: str = CHANNEL_VOICE_SIMULATOR

    def __post_init__(self):
        for name in ("event_id", "channel_message_id", "session_id"):
            if not ID_PATTERN.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be 1 to 128 of A-Z, a-z, 0-9, '.', '_', ':' or '-'")
        if self.channel_user_id is not None and not CHANNEL_USER_ID.fullmatch(self.channel_user_id):
            raise ValueError("channel_user_id must be 1 to 20 digits")
        if self.display_name is not None and len(self.display_name) > MAX_DISPLAY_NAME:
            raise ValueError(f"display_name must be at most {MAX_DISPLAY_NAME} characters")
        if self.received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware UTC")
        if not isinstance(self.duration_ms, int) or not 1 <= self.duration_ms <= MAX_VOICE_MS:
            raise ValueError(f"duration_ms must be 1 to {MAX_VOICE_MS}")

    def request_sha256(self, audio_sha256: str) -> str:
        body = {"event_id": self.event_id, "channel": self.channel, "channel_message_id": self.channel_message_id,
                "session_id": self.session_id, "channel_user_id": self.channel_user_id,
                "audio_sha256": audio_sha256, "audio_mime": self.audio_mime, "duration_ms": self.duration_ms,
                "integration_mode": INTEGRATION_MODE}
        return hashlib.sha256(dumps(_nfc(body)).encode("utf-8")).hexdigest()


# ---------- enrolment (the operator on the host; R-115) ----------

def active_enrolment(s: Session, channel_user_id: str,
                     channel: str = CHANNEL_VOICE_SIMULATOR) -> VoiceChannelEnrolment | None:
    return s.scalar(select(VoiceChannelEnrolment).where(
        VoiceChannelEnrolment.channel == channel, VoiceChannelEnrolment.channel_user_id == channel_user_id,
        VoiceChannelEnrolment.revoked_at.is_(None)))


def enrol(s: Session, channel_user_id: str, person: User, channel: str = CHANNEL_VOICE_SIMULATOR,
          actor: User | None = None) -> VoiceChannelEnrolment:
    if not CHANNEL_USER_ID.fullmatch(channel_user_id or ""):
        raise RuleViolation("channel_user_id must be 1 to 20 digits")
    if not person.active:
        raise RuleViolation("only an active person can be enrolled")
    taken = s.scalar(select(VoiceChannelEnrolment).where(
        VoiceChannelEnrolment.channel == channel, VoiceChannelEnrolment.revoked_at.is_(None),
        or_(VoiceChannelEnrolment.channel_user_id == channel_user_id, VoiceChannelEnrolment.person_id == person.id)))
    if taken is not None:
        raise Conflict("this channel user id, or this person, already has an active enrolment; revoke it first")
    row = VoiceChannelEnrolment(channel=channel, channel_user_id=channel_user_id, person_id=person.id)
    s.add(row)
    s.flush()
    log(s, actor, "voice.enrolment.added", "voice_channel_enrolment", row.id, channel=channel, person_id=person.id)
    return row


def revoke(s: Session, channel_user_id: str, reason: str, channel: str = CHANNEL_VOICE_SIMULATOR,
           actor: User | None = None) -> VoiceChannelEnrolment:
    row = active_enrolment(s, channel_user_id, channel)
    if row is None:
        raise NotFound("no active enrolment for this channel user id")
    if not 1 <= len(reason.strip()) <= 200:
        raise RuleViolation("a reason of 1 to 200 characters is required")
    row.revoked_at, row.revoke_reason = utcnow(), reason.strip()
    s.flush()
    log(s, actor, "voice.enrolment.revoked", "voice_channel_enrolment", row.id, channel=channel)
    return row


# ---------- receiving a voice message ----------

def refused_receipt(msg: InboundVoiceMessage) -> dict:
    """What a refused message gets back: no transcript, no text."""
    return {"event_id": msg.event_id, "channel": msg.channel, "status": "refused",
            "integration_mode": INTEGRATION_MODE}


def refuse(s: Session, msg: InboundVoiceMessage, reason: str, actor: User | None) -> dict:
    log(s, actor, "voice.event.refused", "voice_event", None, reason=reason, channel=msg.channel,
        event_id=msg.event_id)
    return refused_receipt(msg)


def _check_audio(msg: InboundVoiceMessage) -> str:
    """Before anything is stored: the type, size and header (R-50, R-107 A) and a synthetic fixture (R-115)."""
    if msg.audio_mime not in AUDIO_TYPES:
        raise AudioRefused(f"audio_mime must be one of {', '.join(AUDIO_TYPES)}")
    try:
        EV.check_content(msg.audio, msg.audio_mime)
    except RuleViolation as e:
        raise AudioRefused(str(e)) from None
    sha = hashlib.sha256(msg.audio).hexdigest()
    if sha not in VF.case_by_sha256():
        raise AudioRefused("the simulated voice channel accepts the synthetic voice fixtures only (R-115)")
    return sha


def _receipt(msg: InboundVoiceMessage, audio_sha256: str, t: VoiceTranscript) -> dict:
    return {"event_id": msg.event_id, "channel": msg.channel, "channel_message_id": msg.channel_message_id,
            "session_id": msg.session_id, "status": AWAITING_CONFIRMATION, "integration_mode": INTEGRATION_MODE,
            "audio": {"sha256": audio_sha256, "mime": msg.audio_mime, "duration_ms": msg.duration_ms},
            "transcript": {"version": t.version_no, "status": t.status, "label": UNVERIFIED_LABEL,
                           "text": t.text, "confidences": list(t.confidences), "provider_id": t.provider_id,
                           "provider_version": t.provider_version, "integration_mode": t.integration_mode},
            "clarification": CL.request(t.text, t.confidences),
            "approval_notice": CL.APPROVAL_NOTICE if CL.has_approval_words(t.text) else None}


def recognizer_down(recognizer: SpeechRecognizer) -> bool:
    """R-119: the recogniser's ``health``, read once per new message, before anything is stored or recognised."""
    return not recognizer.health()


def receive(s: Session, msg: InboundVoiceMessage, store: EvidenceStore | None, recognizer: SpeechRecognizer | None,
            *, signed_in: User | None = None) -> dict:
    """The receipt (``status`` ``awaiting_confirmation`` or ``refused``). ``signed_in``: over HTTP, the signed-in
    person, who must be the person the channel user id is enrolled for."""
    if msg.channel_user_id is None:
        return refuse(s, msg, "no_channel_user_id", signed_in)
    enrolment = active_enrolment(s, msg.channel_user_id, msg.channel)
    person = s.get(User, enrolment.person_id) if enrolment is not None else None
    if enrolment is None or person is None or (signed_in is not None and person.id != signed_in.id):
        return refuse(s, msg, "not_enrolled", signed_in)
    if not person.active:
        return refuse(s, msg, "inactive_principal", signed_in or person)
    if store is None or recognizer is None:
        raise VoiceUnavailable("the voice channel needs the evidence store and a speech recogniser; nothing was "
                               "stored")
    audio_sha256 = _check_audio(msg)
    digest = msg.request_sha256(audio_sha256)

    earlier = list(s.scalars(select(VoiceEvent).where(
        VoiceEvent.channel == msg.channel,
        or_(VoiceEvent.channel_message_id == msg.channel_message_id, VoiceEvent.event_id == msg.event_id))))
    if earlier:
        if len(earlier) == 1 and (earlier[0].person_id, earlier[0].request_sha256) == (person.id, digest):
            return dict(earlier[0].receipt)                     # the stored receipt; nothing written (R-90, R-115)
        return refuse(s, msg, "event_conflict", signed_in or person)
    if recognizer_down(recognizer):                             # R-119: down, so nothing is stored or recognised
        raise VoiceUnavailable("speech recognition is down; nothing was stored. Send the message again later",
                               "recognition_down")

    try:
        with s.begin_nested():
            EV.store_object(s, store, data=msg.audio, mime=msg.audio_mime, owner_id=person.id,
                            classification=DATA_CLASS.value, synthetic=True, actor=signed_in)
            try:
                heard = recognizer.transcribe(msg.audio, audio_sha256=audio_sha256, mime=msg.audio_mime,
                                              data_class=DATA_CLASS)
            except NotRecognised as e:
                raise AudioRefused(str(e)) from None
            except RecognitionUnavailable:
                raise VoiceUnavailable("speech recognition is down; nothing was stored. Send the message again "
                                       "later", "recognition_down") from None
            transcript = VoiceTranscript(version_no=1, previous_id=None, audio_sha256=audio_sha256,
                                         provider_id=heard.provider_id, provider_version=heard.provider_version,
                                         integration_mode=heard.integration_mode, data_class=DATA_CLASS.value,
                                         text=heard.text, confidences=heard.confidences(), status="unverified")
            receipt = _receipt(msg, audio_sha256, transcript)
            ev = VoiceEvent(channel=msg.channel, event_id=msg.event_id, channel_message_id=msg.channel_message_id,
                            session_id=msg.session_id, enrolment_id=enrolment.id, person_id=person.id,
                            audio_sha256=audio_sha256, audio_mime=msg.audio_mime, duration_ms=msg.duration_ms,
                            request_sha256=digest, integration_mode=INTEGRATION_MODE, receipt=receipt,
                            received_at=msg.received_at)
            s.add(ev)
            s.flush()
            transcript.voice_event_id = ev.id
            s.add(transcript)
            s.flush()
    except IntegrityError:
        raise EventInProgress("this update was recorded by another request; send it again") from None
    log(s, signed_in, "voice.event.received", "voice_event", ev.id, channel=msg.channel, event_id=msg.event_id,
        channel_message_id=msg.channel_message_id, audio_sha256=audio_sha256, transcript_version=1,
        provider_id=heard.provider_id)
    return receipt
