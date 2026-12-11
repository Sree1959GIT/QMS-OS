"""The chat simulator route (MVP-2 slice 6; ADR 0009 (e); R-90, R-91, R-100). Mode ``simulated``.

``POST /api/v1/simulator/chat`` takes the message fields of an ``InboundAgentEvent``; the principal is the signed-in
person (``current_user``: agents and Telegram principals cannot call it), optionally with ``agent_profile_id`` naming
the agent enrolled for that same person, so the simulator can play that agent assisting them. The body cannot name
another person. The channel is always ``simulator`` and the receipt time is the server's.

The response is ``DualPayloadAgentResponse.body()``: 200 for ``answered``, ``no_authorised_source`` and ``held``; 403
for ``refused`` (no text); 409 when a concurrent request recorded the same event id first (send it again).

``POST /api/v1/simulator/voice`` (MVP-3 slice 1; ADR 0010 (a); R-104 B, R-115) takes one voice message as a channel
would deliver it: the update id, the sender's numeric channel user id, an optional display name (never used to
identify anyone) and the audio (base64). The channel user id must be enrolled for the signed-in person; anything else
is ``refused`` (403, no text). The audio must be a synthetic voice fixture of an allowed type and size (422
otherwise, nothing stored). The response is the receipt: the stored original's hash and the ``unverified``
transcript, labelled as such, with its clarification request; 503 when the evidence store or the recogniser is not
configured.

``GET /api/v1/simulator/voice/events/{event_id}``, ``POST .../confirm`` and ``POST .../correct`` (MVP-3 slice 2; ADR
0010 (d); R-108 A, R-116): the transcript view, the speaker's confirmation (bound to the version and text SHA-256
shown, every clarification item acknowledged) and correction (a new version; the original never changes). Only the
speaker, signed in, may use them; anyone else gets the 404 of an unknown event.

``POST /api/v1/simulator/voice/events/{event_id}/answer`` (MVP-3 slice 3; ADR 0010 (a), (b), (f); R-106 B, R-110 A,
R-117): the answer to the speaker's decided transcript, through the same path as ``/chat`` (``channels/
voice_answers.py``), with the ``simulated`` synthesiser's speech block; 409 while the transcript is unverified. Only
the speaker, signed in.

``POST /api/v1/simulator/voice/events/{event_id}/read-it`` and ``.../explain`` (MVP-3 slice 4; ADR 0010 (e), (f);
R-109 A, R-110 A, R-118): the explicit commands on that answer, naming its ``response_id`` (read it: optionally one
citation number). Read it sends the selected written text to the ``simulated`` synthesiser verbatim; explain sends the
template summary after the consistency check (``channels/read_it.py``). No free text is taken as a command. Only the
speaker, signed in. Nothing here approves, releases or signs anything.

``GET /api/v1/simulator/voice/status`` (MVP-3 slice 5; ADR 0010 (g); R-111 A, R-119): the voice channel's degraded
state as this server process sees it (``channels/voice_status.py``): the recogniser and synthesiser up, down or not
configured, the evidence store configured or not, and what that means. Signed-in humans; read-only."""
from __future__ import annotations

import base64
import binascii
from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from ..channels import read_it as RI
from ..channels import simulator as SIM
from ..channels import transcripts as TR
from ..channels import voice as VOICE
from ..channels import voice_answers as VA
from ..channels import voice_status as VS
from ..channels.contract import CHANNEL_SIMULATOR, ID_PATTERN, MAX_TEXT, MAX_VOICE_MS, InboundAgentEvent, PrincipalRef
from ..evidence.contract import AUDIO_MAX_BYTES
from ..models import User
from ..retrieval.contract import RetrievalAdapter
from ..services.common import RuleViolation
from .answer_routes import retrieval_adapter
from .deps import DB_SESSION, current_user, today

router = APIRouter(prefix="/api/v1/simulator")
ID = Field(min_length=1, max_length=128, pattern=f"^{ID_PATTERN.pattern}$")


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = ID
    channel_message_id: str | None = Field(default=None, min_length=1, max_length=128,
                                           pattern=f"^{ID_PATTERN.pattern}$")
    session_id: str = ID
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    agent_profile_id: int | None = None
    historical: bool = False
    as_of: date | None = None

    @model_validator(mode="after")
    def _as_of_needs_historical(self):
        if self.as_of is not None and not self.historical:
            raise ValueError("as_of is only allowed with historical search")
        return self


@router.post("/chat")
def chat(body: ChatIn, request: Request, u: User = Depends(current_user), s: Session = DB_SESSION,
         d: date = Depends(today), adapter: RetrievalAdapter = Depends(retrieval_adapter)):
    event = InboundAgentEvent(
        event_id=body.event_id, channel=CHANNEL_SIMULATOR, channel_message_id=body.channel_message_id or body.event_id,
        session_id=body.session_id, principal_ref=PrincipalRef(u.id, body.agent_profile_id),
        received_at=request.app.state.auth.now(), text=body.text, historical=body.historical, as_of=body.as_of)
    resp = SIM.handle(s, event, adapter, on=d, store=request.app.state.evidence_store)
    return JSONResponse(status_code=403 if resp.policy_status == "refused" else 200, content=resp.body())


class VoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = ID
    channel_message_id: str = ID                     # the update id
    session_id: str = ID
    channel_user_id: str | None = Field(default=None, min_length=1, max_length=20, pattern="^[0-9]+$")
    display_name: str | None = Field(default=None, max_length=VOICE.MAX_DISPLAY_NAME)
    audio_base64: str = Field(min_length=4, max_length=4 * ((AUDIO_MAX_BYTES + 2) // 3) + 4096)
    audio_mime: str = Field(min_length=1, max_length=128)
    duration_ms: int = Field(ge=1, le=MAX_VOICE_MS)


@router.post("/voice")
def voice(body: VoiceIn, request: Request, u: User = Depends(current_user), s: Session = DB_SESSION):
    try:
        audio = base64.b64decode(body.audio_base64, validate=True)
    except (binascii.Error, ValueError):
        raise RuleViolation("audio_base64 is not valid base64") from None
    msg = VOICE.InboundVoiceMessage(
        event_id=body.event_id, channel_message_id=body.channel_message_id, session_id=body.session_id,
        channel_user_id=body.channel_user_id, received_at=request.app.state.auth.now(), audio=audio,
        audio_mime=body.audio_mime, duration_ms=body.duration_ms, display_name=body.display_name)
    receipt = VOICE.receive(s, msg, request.app.state.evidence_store, request.app.state.speech.recognizer(),
                            signed_in=u)
    return JSONResponse(status_code=403 if receipt["status"] == "refused" else 200, content=receipt)


@router.get("/voice/status")
def voice_status(request: Request, _: User = Depends(current_user)):
    return VS.status(request.app.state.speech, request.app.state.evidence_store)


EVENT_ID = PathParam(min_length=1, max_length=128, pattern=f"^{ID_PATTERN.pattern}$")
SHA256 = Field(pattern="^[0-9a-f]{64}$")


class VoiceConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=1000)
    text_sha256: str = SHA256
    acknowledged: list[str] = Field(default_factory=list, max_length=100)


class VoiceCorrectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=1000)
    text_sha256: str = SHA256
    text: str = Field(max_length=2000)            # normalised and limited to 500 characters by the service


def _out(o: TR.Outcome) -> JSONResponse:
    return JSONResponse(status_code=o.status_code, content=o.body)


@router.get("/voice/events/{event_id}")
def voice_view(event_id: str = EVENT_ID, u: User = Depends(current_user), s: Session = DB_SESSION):
    return _out(TR.view(s, event_id, TR.Speaker(signed_in=u)))


@router.post("/voice/events/{event_id}/confirm")
def voice_confirm(body: VoiceConfirmIn, event_id: str = EVENT_ID, u: User = Depends(current_user),
                  s: Session = DB_SESSION):
    return _out(TR.confirm(s, event_id, TR.Speaker(signed_in=u), version=body.version,
                           text_sha256_shown=body.text_sha256, acknowledged=body.acknowledged))


@router.post("/voice/events/{event_id}/correct")
def voice_correct(body: VoiceCorrectIn, event_id: str = EVENT_ID, u: User = Depends(current_user),
                  s: Session = DB_SESSION):
    return _out(TR.correct(s, event_id, TR.Speaker(signed_in=u), version=body.version,
                           text_sha256_shown=body.text_sha256, text=body.text))


@router.post("/voice/events/{event_id}/answer")
def voice_answer(request: Request, event_id: str = EVENT_ID, u: User = Depends(current_user),
                 s: Session = DB_SESSION, d: date = Depends(today),
                 adapter: RetrievalAdapter = Depends(retrieval_adapter)):
    return _out(VA.answer(s, event_id, TR.Speaker(signed_in=u), adapter, on=d,
                          store=request.app.state.evidence_store, synthesizer=request.app.state.speech.synthesizer()))


class VoiceReadItIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response_id: str = ID
    citation: int | None = Field(default=None, ge=1, le=RI.MAX_CITATION)


class VoiceExplainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response_id: str = ID


@router.post("/voice/events/{event_id}/read-it")
def voice_read_it(body: VoiceReadItIn, request: Request, event_id: str = EVENT_ID, u: User = Depends(current_user),
                  s: Session = DB_SESSION):
    return _out(RI.speak(s, event_id, TR.Speaker(signed_in=u), RI.Command(RI.READ_IT, body.response_id, body.citation),
                         synthesizer=request.app.state.speech.synthesizer()))


@router.post("/voice/events/{event_id}/explain")
def voice_explain(body: VoiceExplainIn, request: Request, event_id: str = EVENT_ID, u: User = Depends(current_user),
                  s: Session = DB_SESSION):
    return _out(RI.speak(s, event_id, TR.Speaker(signed_in=u), RI.Command(RI.EXPLAIN, body.response_id),
                         synthesizer=request.app.state.speech.synthesizer()))
