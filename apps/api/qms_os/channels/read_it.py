"""Read-it and explain (MVP-3 slice 4; ADR 0010 (e), (f); R-109 A, R-110 A, R-118). Mode ``simulated``; synthetic
voice fixtures only. No Telegram, model or speech service is called.

Both are **explicit commands** on an answer already given to a voice message (slice 3), never taken from free text:
``POST /api/v1/simulator/voice/events/{event_id}/read-it`` and ``.../explain`` (signed-in speaker), or the CLI
``voice-read-it`` and ``voice-explain`` (the channel user id). A message whose words say "read it" or "explain" is a
voice message like any other: it is transcribed, decided by the speaker and answered as a question through
``voice_answers.answer``; nothing in this module reads message text.

1. **Only the speaker**, as for the transcript and the answer (``transcripts.speaker_check``): anyone else gets the
   404 of an unknown event; a revoked enrolment or an inactive speaker is refused (403). Audited
   ``voice.speech.refused`` with the reason.
2. **Only a stored answer, named by its id.** The command names the ``response_id`` of the response stored for that
   voice event (``agent_channel_events``); none stored is ``no_response`` (409), another id ``response_mismatch``
   (409), a ``held`` response ``nothing_to_read`` (409). The speaker must still be able to read every cited revision
   (``not_readable_now``, 403), as for a replayed answer (R-100).
3. **Read it** selects the written text verbatim: the whole ``written_response``, or with ``citation`` N (1-based)
   the one quoted passage with its citation, exactly as that line stands in the written response (a citation that
   does not exist is ``no_such_citation``, 409; a line not found in the written response is ``held``, rule
   ``selection``). The selected text is sent to synthesis as it is.
4. **Explain** composes the template summary afresh from the stored citations (``answers.service.spoken_summary_of``,
   the template of every spoken summary; for no authorised source, its fixed spoken reply) and runs the
   spoken-summary consistency check (R-91) against the stored written response and citations; a failure is ``held``
   with the rule codes and nothing is spoken. Known limit (R-89, R-109): no model, so it is not freshly worded.
5. **Byte equality** (R-110 A): the synthesiser's own account of the text it was given must equal the selected text
   (read it) or the checked summary (explain) byte for byte, with that text's SHA-256; otherwise ``held`` (rule
   ``speech_text``), nothing released.
6. **Audio outage:** no synthesiser configured, a failing ``health`` or a failed synthesis gives ``unavailable`` with
   a reason, and the text (the written text is the speaker's already). Nothing is retried.
7. **Never an approval, and nothing stored but the audit.** A command reads the stored response and writes only
   audit events (``voice.speech.given`` with ids and hashes, never the text); it changes no transcript, response,
   approval, revision, workflow or skill record. A repeated command is synthesised and audited again. This module
   imports no documents, workflow, skills, auth, API or business service."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..answers import service as A
from ..models import AgentChannelEvent, User, VoiceEvent
from ..providers.speech import SpeechSynthesizer, SynthesisUnavailable
from ..services.common import log
from . import clarify as CL
from . import consistency as C
from . import simulator as SIM
from . import transcripts as TR
from . import voice as VOICE
from . import voice_answers as VA
from .contract import INTEGRATION_MODE

READ_IT = "read_it"
EXPLAIN = "explain"
COMMANDS = (READ_IT, EXPLAIN)
REFUSED_ACTION = "voice.speech.refused"
GIVEN_ACTION = "voice.speech.given"
SOURCES = ("written_response", "citation", "template_summary")
REFUSAL_REASONS = ("transcript_unverified", "no_response", "response_mismatch", "nothing_to_read",
                   "no_such_citation", "not_readable_now")
MAX_CITATION = 100


@dataclass(frozen=True)
class Command:
    """An explicit command: which one, the response it names and, for read it only, one citation number."""
    name: str
    response_id: str
    citation: int | None = None

    def __post_init__(self):
        if self.name not in COMMANDS:
            raise ValueError(f"command must be one of {', '.join(COMMANDS)}")
        if self.citation is not None and (self.name != READ_IT or not 1 <= self.citation <= MAX_CITATION):
            raise ValueError(f"citation is a number from 1 to {MAX_CITATION}, for read it only")


def citation_line(c: dict) -> str:
    """One quoted passage with its citation, as ``answers.service.written_response`` writes it."""
    return f'"{c["quote"]}" {c["citation"]}'


def selected_text(body: dict, citation: int | None) -> tuple[str, str] | None:
    """What read it sends to synthesis, and its source; None when the citation does not exist."""
    if citation is None:
        return body["written_response"], "written_response"
    cites = body["citations"]
    if not 1 <= citation <= len(cites):
        return None
    return citation_line(cites[citation - 1]), "citation"


def template_summary(body: dict) -> str:
    """What explain composes: the spoken-summary template over the stored citations."""
    if body["policy_status"] == "no_authorised_source":
        return A.NO_AUTHORISED_SOURCE_SPOKEN
    return A.spoken_summary_of(body["citations"])


def _body(ev: VoiceEvent, cmd: Command, rows, status: str, speech: dict, text: str | None) -> dict:
    current = rows[-1]
    return {"event_id": ev.event_id, "channel": ev.channel, "integration_mode": INTEGRATION_MODE,
            "command": cmd.name, "response_id": cmd.response_id, "citation": cmd.citation, "status": status,
            "transcript": {"version": current.version_no, "status": current.status,
                           "label": TR.LABELS[current.status], "text_sha256": TR.text_sha256(current.text)},
            "approval_notice": (TR.APPROVAL_NOTICE if any(CL.has_approval_words(t.text) for t in rows) else None),
            "approval_state": SIM.APPROVAL_STATE, "text": text, "speech": speech}


def _held(s: Session, person: User, ev: VoiceEvent, cmd: Command, rows, rules: list[str], source: str,
          reason: str) -> TR.Outcome:
    log(s, person, "channel.response.held", "agent_channel_event", None, rules=rules, channel=ev.channel,
        event_id=ev.event_id, command=cmd.name, response_id=cmd.response_id)
    return TR.Outcome(200, _body(ev, cmd, rows, "held", {"status": "not_spoken", "reason": reason, "source": source},
                                 None))


def speak(s: Session, event_id: str, who: TR.Speaker, cmd: Command, *, synthesizer: SpeechSynthesizer | None,
          channel: str = VOICE.CHANNEL_VOICE_SIMULATOR) -> TR.Outcome:
    """Run one explicit command: 200 (``synthesised``, ``unavailable`` or ``held``) or a refusal."""
    checked = TR.speaker_check(s, event_id, who, channel, action=REFUSED_ACTION)
    if isinstance(checked, TR.Outcome):
        return checked
    ev, person = checked

    def refused(reason: str, code: int) -> TR.Outcome:
        return TR._refused(s, person, ev, event_id, reason, code, {"command": cmd.name}, action=REFUSED_ACTION)

    try:
        TR.text_for_answer(s, ev)
    except TR.TranscriptUnverified:
        return refused("transcript_unverified", 409)
    row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.channel == ev.channel,
                                                   AgentChannelEvent.event_id == ev.event_id))
    if row is None or row.person_id != person.id:
        return refused("no_response", 409)
    if row.response_id != cmd.response_id:
        return refused("response_mismatch", 409)
    body = row.response
    if body["policy_status"] not in VA.SPOKEN:
        return refused("nothing_to_read", 409)
    if not SIM.still_readable(s, person, body["citations"]):
        return refused("not_readable_now", 403)
    rows = TR.versions(s, ev)

    if cmd.name == READ_IT:
        picked = selected_text(body, cmd.citation)
        if picked is None:
            return refused("no_such_citation", 409)
        text, source = picked
        if source == "citation" and f"\n{text}\n" not in f"\n{body['written_response']}\n":
            return _held(s, person, ev, cmd, rows, ["selection"], source, "selection_mismatch")
    else:
        text, source = template_summary(body), "template_summary"
        failed = C.problems(text, body["written_response"], body["citations"])
        if failed:
            return _held(s, person, ev, cmd, rows, failed, source, "held")

    speech: dict
    if synthesizer is None:
        speech = {"status": "unavailable", "reason": "not_configured", "source": source}
    elif not synthesizer.health():
        speech = {"status": "unavailable", "reason": "health_failed", "source": source}
    else:
        try:
            out = synthesizer.synthesize(text, data_class=VOICE.DATA_CLASS)
        except SynthesisUnavailable:
            speech = {"status": "unavailable", "reason": "synthesis_failed", "source": source}
        else:
            if not VA.speech_text_matches(out, text):
                return _held(s, person, ev, cmd, rows, ["speech_text"], source, "speech_text_mismatch")
            speech = {"status": "synthesised", "source": source, "text": out.text,
                      "text_sha256": VA.sha256_text(text), "audio_sha256": out.audio_sha256,
                      "audio_placeholder": out.audio_placeholder, "provider_id": out.provider_id,
                      "provider_version": out.provider_version, "integration_mode": out.integration_mode}
    log(s, person, GIVEN_ACTION, "voice_event", ev.id, event_id=ev.event_id, command=cmd.name,
        response_id=cmd.response_id, citation=cmd.citation, source=source, speech_status=speech["status"],
        text_sha256=VA.sha256_text(text), audio_sha256=speech.get("audio_sha256"))
    return TR.Outcome(200, _body(ev, cmd, rows, speech["status"], speech, text))
