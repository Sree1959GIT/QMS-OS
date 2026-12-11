"""Voice answers, the ``simulated`` speech synthesis, numerical consistency and the audio outage (MVP-3 slice 3; ADR
0010 (a), (b), (f); R-106 B, R-110 A, R-117). Mode ``simulated``; synthetic voice fixtures only. No Telegram, model
or speech service is called.

The speaker asks for the answer to a voice message once they have confirmed or corrected its transcript (slice 2):
``POST /api/v1/simulator/voice/events/{event_id}/answer`` or the CLI ``voice-answer``. Confirming does not answer by
itself (R-117).

1. **Only the speaker**, as for the transcript (``transcripts.speaker_check``): anyone else gets the 404 of an
   unknown event; a revoked enrolment or an inactive speaker is refused (403). Audited ``voice.answer.refused``.
2. **Only a decided transcript.** The text comes from ``transcripts.text_for_answer`` and nowhere else; it refuses
   while the transcript is ``unverified`` (``transcript_unverified``, 409, with the view and its unverified label).
   Numbers stay as the speaker confirmed or corrected them: the text is passed on unchanged.
3. **The same path as text chat.** An ``InboundAgentEvent`` (channel ``simulator-voice``, the voice event's id,
   update id and session id, the speaker as principal, the decided text, the audio hash, type and duration) goes to
   ``simulator.handle``: the same retrieval, role filtering, citation re-check, "no authorised source" reply,
   spoken-summary consistency check (R-91, ``held`` on a failure) and idempotency record as ``POST
   /api/v1/simulator/chat``. A repeat returns the stored response: no audit event, no answer, no synthesis.
4. **Speech** (before the response is recorded): only the checked ``spoken_summary`` of an ``answered`` or
   ``no_authorised_source`` response is sent to synthesis, as it is. The synthesiser's own account of the text it
   was given must equal the checked summary byte for byte and its SHA-256 must be that text's
   (``speech_text_matches``, R-110 A); otherwise the whole response is ``held`` (rule ``speech_text``, audited
   ``channel.response.held``), as for a failed R-91 check: nothing is spoken and no text is released. The speech
   block records the exact text sent, its SHA-256 and the audio's SHA-256 (a placeholder when simulated).
5. **Audio outage.** No synthesiser configured, a failing ``health`` or a failed synthesis gives the written
   response with ``speech.status`` ``unavailable`` and a reason (specification section 8). Nothing is retried.
6. **Never an approval.** The answer is read-only (``approval_state`` ``not_applicable``); a transcript holding
   approval words is answered as a question like any other and the reply carries the approval notice. This module
   imports no documents, workflow, skills, auth, API or business service.

Audit events carry ids, versions and hashes, never transcript or answer text."""
from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence.contract import EvidenceStore
from ..models import AgentChannelEvent, User, VoiceEvent
from ..providers.speech import SpeechSynthesizer, Synthesis, SynthesisUnavailable
from ..retrieval.contract import RetrievalAdapter
from ..services.common import log
from . import clarify as CL
from . import simulator as SIM
from . import transcripts as TR
from . import voice as VOICE
from .contract import INTEGRATION_MODE, DualPayloadAgentResponse, InboundAgentEvent, PrincipalRef

REFUSED_ACTION = "voice.answer.refused"
SPEECH_SOURCE = "spoken_summary"                 # slice 3 speaks the spoken summary only (read-it is slice 4)
SPOKEN = ("answered", "no_authorised_source")
UNAVAILABLE_REASONS = ("not_configured", "health_failed", "synthesis_failed")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def speech_text_matches(sent: Synthesis, checked: str) -> bool:
    """R-110 A: the text the synthesiser was given equals the checked spoken summary byte for byte, and the SHA-256
    it reports is that text's."""
    return sent.text.encode("utf-8") == checked.encode("utf-8") and sent.text_sha256 == sha256_text(checked)


def _unavailable(reason: str) -> dict:
    return {"status": "unavailable", "reason": reason, "source": SPEECH_SOURCE}


def speak(s: Session, person: User, resp: DualPayloadAgentResponse, synthesizer: SpeechSynthesizer | None,
          event: InboundAgentEvent) -> DualPayloadAgentResponse:
    """The response to record: with its speech block, or ``held`` when the text spoken would not be the checked
    summary (step 4 of the module docstring)."""
    if resp.policy_status not in SPOKEN:
        return replace(resp, speech={"status": "not_spoken", "reason": resp.policy_status, "source": SPEECH_SOURCE})
    if synthesizer is None:
        return replace(resp, speech=_unavailable("not_configured"))
    if not synthesizer.health():
        return replace(resp, speech=_unavailable("health_failed"))
    checked = resp.spoken_summary
    try:
        out = synthesizer.synthesize(checked, data_class=VOICE.DATA_CLASS)
    except SynthesisUnavailable:
        return replace(resp, speech=_unavailable("synthesis_failed"))
    if not speech_text_matches(out, checked):
        log(s, person, "channel.response.held", "agent_channel_event", None, rules=["speech_text"],
            channel=event.channel, event_id=event.event_id)
        return DualPayloadAgentResponse(
            resp.event_id, resp.response_id, "", "", (), "held", resp.approval_state, resp.revision_filter,
            resp.generated_by, resp.integration_mode, resp.trace_id,
            {"status": "not_spoken", "reason": "speech_text_mismatch", "source": SPEECH_SOURCE})
    return replace(resp, speech={
        "status": "synthesised", "source": SPEECH_SOURCE, "text": out.text, "text_sha256": sha256_text(checked),
        "audio_sha256": out.audio_sha256, "audio_placeholder": out.audio_placeholder, "provider_id": out.provider_id,
        "provider_version": out.provider_version, "integration_mode": out.integration_mode})


def _event(ev: VoiceEvent, person: User, text: str) -> InboundAgentEvent:
    return InboundAgentEvent(
        event_id=ev.event_id, channel=ev.channel, channel_message_id=ev.channel_message_id, session_id=ev.session_id,
        principal_ref=PrincipalRef(person.id), received_at=ev.received_at, text=text, integration_mode=INTEGRATION_MODE,
        audio_sha256=ev.audio_sha256, audio_mime=ev.audio_mime, duration_ms=ev.duration_ms)


def _body(ev: VoiceEvent, rows, resp: DualPayloadAgentResponse) -> dict:
    current = rows[-1]
    return {"event_id": ev.event_id, "channel": ev.channel, "integration_mode": INTEGRATION_MODE,
            "status": resp.policy_status,
            "transcript": {"version": current.version_no, "status": current.status,
                           "label": TR.LABELS[current.status], "text_sha256": TR.text_sha256(current.text)},
            "approval_notice": (TR.APPROVAL_NOTICE if any(CL.has_approval_words(t.text) for t in rows) else None),
            "response": resp.body()}


def answer(s: Session, event_id: str, who: TR.Speaker, adapter: RetrievalAdapter, *, on: date,
           store: EvidenceStore | None, synthesizer: SpeechSynthesizer | None,
           channel: str = VOICE.CHANNEL_VOICE_SIMULATOR) -> TR.Outcome:
    """The answer to a voice message whose transcript the speaker has decided: 200 (``answered``,
    ``no_authorised_source`` or ``held``), 403 when ``simulator.handle`` refuses, or a refusal of the speaker check
    or of an unverified transcript."""
    checked = TR.speaker_check(s, event_id, who, channel, action=REFUSED_ACTION)
    if isinstance(checked, TR.Outcome):
        return checked
    ev, person = checked
    try:
        version, text = TR.text_for_answer(s, ev)
    except TR.TranscriptUnverified:
        return TR._refused(s, person, ev, event_id, "transcript_unverified", 409,
                           {"view": TR.view_body(ev, TR.versions(s, ev))}, action=REFUSED_ACTION)
    event = _event(ev, person, text)
    replay = s.scalar(select(AgentChannelEvent.id).where(AgentChannelEvent.channel == event.channel,
                                                         AgentChannelEvent.event_id == event.event_id)) is not None
    resp = SIM.handle(s, event, adapter, on=on, store=store,
                      speak=lambda s_, p, r: speak(s_, p, r, synthesizer, event))
    rows = TR.versions(s, ev)
    if resp.policy_status == "refused":
        return TR.Outcome(403, _body(ev, rows, resp))
    if not replay:
        speech = resp.speech or {}
        log(s, person, "voice.answer.given", "voice_event", ev.id, event_id=ev.event_id, transcript_version=version,
            transcript_text_sha256=TR.text_sha256(text), response_id=resp.response_id,
            policy_status=resp.policy_status, speech_status=speech.get("status"),
            speech_text_sha256=speech.get("text_sha256"), audio_sha256=speech.get("audio_sha256"))
    return TR.Outcome(200, _body(ev, rows, resp))
