"""Transcript confirmation, correction and provenance (MVP-3 slice 2; ADR 0010 (d); R-108 A, R-116). Mode
``simulated``; synthetic voice fixtures only.

1. **Unverified until the speaker acts.** Version 1 of a transcript is the recogniser's, ``unverified``. Every view
   of it (the receipt, ``view``, a refusal that shows it, the CLI) carries the label "Unverified voice transcript";
   the label of a version never changes, so version 1 keeps it in the history after a decision.
2. **Only the speaker** (the person the event's channel user id was enrolled for, with that enrolment still active)
   may see, confirm or correct the transcript. Anyone else gets the same 404 as for an event that does not exist
   (audited ``voice.transcript.refused``, reason ``not_speaker``); an org admin cannot rewrite it either.
3. **Confirm** binds to what the speaker saw: the version number and the SHA-256 of its text, and every clarification
   item (``clarify.py``) acknowledged by id. A mismatch is ``transcript_mismatch``; a missing or extra
   acknowledgement is ``clarification_required`` (409, with the clarification request). The confirmed version is a
   new row (version 2, ``confirmed``) with the same text, linked to version 1 and to the same audio hash, recording
   who confirmed it and when.
4. **Correct** binds to the version and text SHA-256 the same way and stores the speaker's text as a new row
   (version 2, ``corrected``; provider ``speaker-correction``, no confidences), linked to version 1 and the audio
   hash. Version 1 is never changed (database triggers, R-115): both versions are kept.
5. **One decision.** A transcript is decided once; a second, different decision is ``already_decided`` (409). The
   same request again returns the current view and writes nothing.
6. **Nothing is answered from an unverified transcript.** ``text_for_answer`` is the only way to the text an answer
   may use, and refuses unless the latest version is ``confirmed`` or ``corrected``. Answers (slice 3) are in
   ``voice_answers.py``, which reaches the text only through it.
7. **A transcript never approves.** Nothing here reads or writes an approval, a revision, a workflow or a skill
   record; a transcript with approval words gets a clarification item saying so and the view's
   ``approval_notice``. Approval stays the authenticated, step-up, digest-bound route (ADR 0006, R-86, R-101).

Audit events carry ids, versions and hashes, never transcript text."""
from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import User, VoiceChannelEnrolment, VoiceEvent, VoiceTranscript
from ..services.common import RuleViolation, ServiceError, log
from ..timeutil import utcnow
from . import clarify as CL
from . import voice as VOICE
from .contract import INTEGRATION_MODE
from .simulator import EventInProgress

LABELS = {"unverified": VOICE.UNVERIFIED_LABEL, "confirmed": "Voice transcript confirmed by the speaker",
          "corrected": "Voice transcript corrected by the speaker"}
CORRECTION_PROVIDER_ID = "speaker-correction"
CORRECTION_PROVIDER_VERSION = "1"
MAX_TEXT = 500                                 # the column's length (voice_transcripts.text)
APPROVAL_NOTICE = CL.APPROVAL_NOTICE
NOT_FOUND = "no voice event with this id for you"
REFUSAL_REASONS = ("not_speaker", "unknown_event", "enrolment_revoked", "inactive_principal", "transcript_mismatch",
                   "clarification_required", "already_decided")


class TranscriptUnverified(ServiceError):
    status_code = 409


@dataclass(frozen=True)
class Outcome:
    """What a view, confirmation or correction returns: an HTTP status and a JSON body."""
    status_code: int
    body: dict


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def versions(s: Session, ev: VoiceEvent) -> list[VoiceTranscript]:
    return list(s.scalars(select(VoiceTranscript).where(VoiceTranscript.voice_event_id == ev.id)
                          .order_by(VoiceTranscript.version_no)))


def version_body(t: VoiceTranscript) -> dict:
    return {"version": t.version_no, "status": t.status, "label": LABELS[t.status], "text": t.text,
            "text_sha256": text_sha256(t.text), "confidences": list(t.confidences), "provider_id": t.provider_id,
            "provider_version": t.provider_version, "integration_mode": t.integration_mode,
            "previous_version": None if t.previous_id is None else t.version_no - 1,
            "decided_by_id": t.decided_by_id,
            "decided_at": None if t.decided_at is None else t.decided_at.isoformat()}


def view_body(ev: VoiceEvent, rows: list[VoiceTranscript]) -> dict:
    current = rows[-1]
    body = {"event_id": ev.event_id, "channel": ev.channel, "channel_message_id": ev.channel_message_id,
            "session_id": ev.session_id, "integration_mode": INTEGRATION_MODE,
            "status": VOICE.AWAITING_CONFIRMATION if current.status == "unverified" else current.status,
            "audio": {"sha256": ev.audio_sha256, "mime": ev.audio_mime, "duration_ms": ev.duration_ms},
            "transcript": version_body(current), "history": [version_body(t) for t in rows],
            "clarification": (CL.request(current.text, current.confidences) if current.status == "unverified"
                              else None),
            "approval_notice": (APPROVAL_NOTICE if any(CL.has_approval_words(t.text) for t in rows) else None)}
    return body


# ---------- who may act: the speaker only ----------

def _event(s: Session, event_id: str, channel: str) -> VoiceEvent | None:
    return s.scalar(select(VoiceEvent).where(VoiceEvent.channel == channel, VoiceEvent.event_id == event_id))


def _refused(s: Session, actor: User | None, ev: VoiceEvent | None, event_id: str, reason: str, status_code: int,
             extra: dict | None = None, action: str = "voice.transcript.refused") -> Outcome:
    log(s, actor, action, "voice_event", ev.id if ev is not None else None, reason=reason, event_id=event_id)
    if status_code == 404:                              # the same answer as for an event that does not exist
        return Outcome(404, {"event_id": event_id, "status": "not_found", "detail": NOT_FOUND})
    return Outcome(status_code, {"event_id": event_id, "status": "refused", "reason": reason,
                                 "integration_mode": INTEGRATION_MODE, **(extra or {})})


@dataclass(frozen=True)
class Speaker:
    """Who is acting: the signed-in person (HTTP) or the person a channel user id is enrolled for (the channel's own
    identity, CLI). Exactly one is given."""
    signed_in: User | None = None
    channel_user_id: str | None = None


def speaker_check(s: Session, event_id: str, who: Speaker, channel: str,
                  action: str = "voice.transcript.refused") -> tuple[VoiceEvent, User] | Outcome:
    """The event and the speaker acting on it, or the refusal (audited as ``action``)."""
    if (who.signed_in is None) == (who.channel_user_id is None):
        raise ValueError("name the speaker by exactly one of signed_in or channel_user_id")
    ev = _event(s, event_id, channel)
    if who.signed_in is not None:
        actor: User | None = who.signed_in
    else:
        enrolment = VOICE.active_enrolment(s, who.channel_user_id or "", channel)
        actor = s.get(User, enrolment.person_id) if enrolment is not None else None
    if ev is None:
        return _refused(s, actor, None, event_id, "unknown_event", 404, action=action)
    if actor is None or actor.id != ev.person_id:
        return _refused(s, actor, ev, event_id, "not_speaker", 404, action=action)
    enrolment_row = s.get(VoiceChannelEnrolment, ev.enrolment_id)
    if enrolment_row is None or enrolment_row.revoked_at is not None or (
            who.channel_user_id is not None and enrolment_row.channel_user_id != who.channel_user_id):
        return _refused(s, actor, ev, event_id, "enrolment_revoked", 403, action=action)
    if not actor.active:
        return _refused(s, actor, ev, event_id, "inactive_principal", 403, action=action)
    return ev, actor


# ---------- view, confirm, correct ----------

def view(s: Session, event_id: str, who: Speaker, channel: str = VOICE.CHANNEL_VOICE_SIMULATOR) -> Outcome:
    checked = speaker_check(s, event_id, who, channel)
    if isinstance(checked, Outcome):
        return checked
    ev, _ = checked
    return Outcome(200, view_body(ev, versions(s, ev)))


def _decide(s: Session, ev: VoiceEvent, actor: User, rows: list[VoiceTranscript], *, status: str,
            corrected_text: str | None, version: int, shown_sha256: str, acknowledged: list[str] | None) -> Outcome:
    """Write the speaker's decision on version ``version`` as the next version. ``corrected_text`` is the speaker's
    text for a correction, None for a confirmation (the decided version keeps the recognised text)."""
    current = rows[-1]
    if current.status != "unverified":
        base = rows[-2]
        text = base.text if corrected_text is None else corrected_text
        same = (current.status == status and current.decided_by_id == actor.id and current.text == text
                and version == base.version_no and shown_sha256 == text_sha256(base.text))
        if same:
            return Outcome(200, {**view_body(ev, rows), "replayed": True})       # nothing written
        return _refused(s, actor, ev, ev.event_id, "already_decided", 409, {"view": view_body(ev, rows)})
    if version != current.version_no or shown_sha256 != text_sha256(current.text):
        return _refused(s, actor, ev, ev.event_id, "transcript_mismatch", 409, {"view": view_body(ev, rows)})
    if status == "confirmed":
        wanted = sorted(it.item_id for it in CL.items(current.text, current.confidences))
        if acknowledged is None or sorted(acknowledged) != wanted:
            return _refused(s, actor, ev, ev.event_id, "clarification_required", 409, {"view": view_body(ev, rows)})
    row = VoiceTranscript(
        voice_event_id=ev.id, version_no=current.version_no + 1, previous_id=current.id,
        audio_sha256=current.audio_sha256,
        provider_id=current.provider_id if status == "confirmed" else CORRECTION_PROVIDER_ID,
        provider_version=current.provider_version if status == "confirmed" else CORRECTION_PROVIDER_VERSION,
        integration_mode=current.integration_mode, data_class=current.data_class,
        text=current.text if corrected_text is None else corrected_text,
        confidences=list(current.confidences) if status == "confirmed" else [], status=status,
        decided_by_id=actor.id, decided_at=utcnow())
    try:
        with s.begin_nested():
            s.add(row)
            s.flush()
    except IntegrityError:
        raise EventInProgress("this transcript was decided by another request; fetch it again") from None
    log(s, actor, f"voice.transcript.{status}", "voice_event", ev.id, event_id=ev.event_id,
        version=row.version_no, previous_version=current.version_no, audio_sha256=ev.audio_sha256,
        previous_text_sha256=text_sha256(current.text), text_sha256=text_sha256(row.text),
        clarification_items=len(CL.items(current.text, current.confidences)))
    return Outcome(200, view_body(ev, [*rows, row]))


def confirm(s: Session, event_id: str, who: Speaker, *, version: int, text_sha256_shown: str,
            acknowledged: list[str] | None = None, channel: str = VOICE.CHANNEL_VOICE_SIMULATOR) -> Outcome:
    checked = speaker_check(s, event_id, who, channel)
    if isinstance(checked, Outcome):
        return checked
    ev, actor = checked
    return _decide(s, ev, actor, versions(s, ev), status="confirmed", corrected_text=None, version=version,
                   shown_sha256=text_sha256_shown, acknowledged=list(acknowledged or []))


def normalise_correction(text: str) -> str:
    text = unicodedata.normalize("NFC", text).strip()
    if not 1 <= len(text) <= MAX_TEXT:
        raise RuleViolation(f"the corrected text must be 1 to {MAX_TEXT} characters")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in text):
        raise RuleViolation("the corrected text may not hold control or unassigned characters")
    return " ".join(text.split())


def correct(s: Session, event_id: str, who: Speaker, *, version: int, text_sha256_shown: str, text: str,
            channel: str = VOICE.CHANNEL_VOICE_SIMULATOR) -> Outcome:
    new_text = normalise_correction(text)
    checked = speaker_check(s, event_id, who, channel)
    if isinstance(checked, Outcome):
        return checked
    ev, actor = checked
    rows = versions(s, ev)
    if rows[-1].status == "unverified" and new_text == rows[-1].text:
        raise RuleViolation("the corrected text equals the transcript; confirm it instead")
    return _decide(s, ev, actor, rows, status="corrected", corrected_text=new_text, version=version,
                   shown_sha256=text_sha256_shown, acknowledged=None)


# ---------- the one way to the text an answer may use ----------

def text_for_answer(s: Session, ev: VoiceEvent) -> tuple[int, str]:
    """The version number and text of the transcript an answer may use: the speaker's confirmed or corrected
    version. Refuses while the transcript is unverified (R-108 A)."""
    rows = versions(s, ev)
    if not rows or rows[-1].status not in ("confirmed", "corrected") or rows[-1].decided_by_id != ev.person_id:
        raise TranscriptUnverified("the transcript is unverified: the speaker must confirm or correct it first")
    return rows[-1].version_no, rows[-1].text
