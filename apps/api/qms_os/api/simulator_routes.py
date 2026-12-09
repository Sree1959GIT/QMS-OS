"""The chat simulator route (MVP-2 slice 6; ADR 0009 (e); R-90, R-91, R-100). Mode ``simulated``.

``POST /api/v1/simulator/chat`` takes the message fields of an ``InboundAgentEvent``; the principal is the signed-in
person (``current_user``: agents and Telegram principals cannot call it), optionally with ``agent_profile_id`` naming
the agent enrolled for that same person, so the simulator can play that agent assisting them. The body cannot name
another person. The channel is always ``simulator`` and the receipt time is the server's.

The response is ``DualPayloadAgentResponse.body()``: 200 for ``answered``, ``no_authorised_source`` and ``held``; 403
for ``refused`` (no text); 409 when a concurrent request recorded the same event id first (send it again)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from ..channels import simulator as SIM
from ..channels.contract import CHANNEL_SIMULATOR, ID_PATTERN, MAX_TEXT, InboundAgentEvent, PrincipalRef
from ..models import User
from ..retrieval.contract import RetrievalAdapter
from .answer_routes import retrieval_adapter
from .deps import current_user, get_session, today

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
def chat(body: ChatIn, request: Request, u: User = Depends(current_user), s: Session = Depends(get_session),
         d: date = Depends(today), adapter: RetrievalAdapter = Depends(retrieval_adapter)):
    event = InboundAgentEvent(
        event_id=body.event_id, channel=CHANNEL_SIMULATOR, channel_message_id=body.channel_message_id or body.event_id,
        session_id=body.session_id, principal_ref=PrincipalRef(u.id, body.agent_profile_id),
        received_at=request.app.state.auth.now(), text=body.text, historical=body.historical, as_of=body.as_of)
    resp = SIM.handle(s, event, adapter, on=d, store=request.app.state.evidence_store)
    return JSONResponse(status_code=403 if resp.policy_status == "refused" else 200, content=resp.body())
