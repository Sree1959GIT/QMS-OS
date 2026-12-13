"""The chat simulator (MVP-2 slice 6; ADR 0009 (e); R-90, R-91, R-100): one ``InboundAgentEvent`` in, one
``DualPayloadAgentResponse`` out, over the extractive cited-answer service (``answers.service``, ``extractive/1``).
Integration mode ``simulated``: no Telegram, Hermes or model provider is called. The HTTP route
(``api/simulator_routes.py``) and the CLI (``python -m qms_os.channels``) both call ``handle``.

1. **Principal.** ``event.principal_ref`` was resolved by the caller from the authenticated session (HTTP) or named by
   the operator on the host (CLI), never from the message text. An unknown or inactive person, or an agent that is
   unknown, not that person's, or revoked, is ``refused`` with no text and audited ``channel.event.refused`` with a
   reason code. A refused response is not stored, so it is not replayed.
2. **Idempotency.** ``(channel, event_id)`` is unique. A repeat from the same principal with the same request (the
   SHA-256 of its canonical JSON) returns the stored response unchanged and writes no audit event, provided the
   principal is still active and may still read every cited revision; otherwise it is refused
   (``event_conflict``, ``not_readable_now``), never answered with another request's response.
3. **Answer.** ``answers.service.answer`` with the principal's access set (an agent's: the stricter ceiling, R-48),
   the application clock's date and the event's historical flag; its audit event carries the event id.
4. **Consistency check** (``channels/consistency.py``, R-91). A failure gives ``held``: no written response, no
   spoken summary and no citations are released (R-100), and ``channel.response.held`` records the rule codes.
5. **Speech** (voice only; MVP-3 slice 3; ``channels/voice_answers.py``, R-110 A, R-117): when the caller passes
   ``speak``, it gets the checked response and returns the one to record (with its ``speech`` block, or ``held``).
   Text chat passes none, so its responses are unchanged.
   The voice commands "read it" and "explain" (MVP-3 slice 4; ``channels/read_it.py``, R-109 A, R-118) read a stored
   response; ``still_readable`` is the replay's read check for them.
6. **Record** the response under its event id (``agent_channel_events``; the question text is not stored).
"""
from __future__ import annotations

import hashlib
import unicodedata
import uuid
from collections.abc import Callable
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..answers import service as A
from ..evidence.contract import EvidenceStore
from ..models import AgentChannelEvent, AgentProfile, Document, DocumentRevision, User
from ..retrieval import service as RS
from ..retrieval.contract import RetrievalAdapter
from ..services import access as ACC
from ..services.common import ServiceError, log
from ..workflow.digest import dumps
from . import consistency as C
from .contract import (
    INTEGRATION_MODE,
    NOT_GENERATED,
    DualPayloadAgentResponse,
    InboundAgentEvent,
)

APPROVAL_STATE = "not_applicable"            # MVP-2 answers are read-only (ADR 0009 (e))


class EventInProgress(ServiceError):
    """Another request recorded the same event id first; the client retries and gets the stored response."""
    status_code = 409


def _nfc(v):
    if isinstance(v, str):
        return unicodedata.normalize("NFC", v)
    if isinstance(v, dict):
        return {k: _nfc(x) for k, x in v.items()}
    return v


def request_sha256(event: InboundAgentEvent) -> str:
    return hashlib.sha256(dumps(_nfc(event.request_body())).encode("utf-8")).hexdigest()


def _filter(event: InboundAgentEvent) -> str:
    return "historical" if event.historical else "approved_in_effect"


def _new_id() -> str:
    return uuid.uuid4().hex


def refuse(s: Session, event: InboundAgentEvent, reason: str, actor: User | None) -> DualPayloadAgentResponse:
    log(s, actor, "channel.event.refused", "agent_channel_event", None, reason=reason, channel=event.channel,
        event_id=event.event_id)
    return DualPayloadAgentResponse(event.event_id, _new_id(), "", "", (), "refused", APPROVAL_STATE, _filter(event),
                                    NOT_GENERATED, INTEGRATION_MODE, _new_id())


def _principal(s: Session, event: InboundAgentEvent) -> tuple[str | None, User | None, AgentProfile | None]:
    ref = event.principal_ref
    person = s.get(User, ref.person_id)
    if person is None:
        return "unknown_principal", None, None
    if not person.active:
        return "inactive_principal", person, None
    if ref.agent_profile_id is None:
        return None, person, None
    agent = s.get(AgentProfile, ref.agent_profile_id)
    if agent is None or agent.person_id != person.id:
        return "unknown_agent", person, None
    if agent.revoked_at is not None:
        return "inactive_agent", person, None
    return None, person, agent


def principal(s: Session, event: InboundAgentEvent) -> tuple[str | None, User | None, AgentProfile | None]:
    """Step 1's principal check, also the first policy gate of the router (MVP-4 slice 5; ``routing/gates.py``,
    R-145): a refusal reason or ``None``, with the person and the agent it resolved."""
    return _principal(s, event)


def _still_readable(s: Session, access: ACC.AccessSet, citations: list[dict]) -> bool:
    for c in citations:
        r = s.get(DocumentRevision, c["revision_id"])
        doc = s.get(Document, r.document_id) if r is not None else None
        if r is None or doc is None or not RS.can_read(access, doc, r):
            return False
    return True


def still_readable(s: Session, person: User, citations: list[dict]) -> bool:
    """Whether ``person`` may still read every cited revision, as a replay requires (the voice commands of slice 4
    act for a person, never an agent)."""
    return _still_readable(s, ACC.effective_access(s, person), citations)


Speak = Callable[[Session, User, DualPayloadAgentResponse], DualPayloadAgentResponse]


def handle(s: Session, event: InboundAgentEvent, adapter: RetrievalAdapter, *, on: date,
           store: EvidenceStore | None = None, speak: Speak | None = None) -> DualPayloadAgentResponse:
    reason, person, agent = _principal(s, event)
    if reason is not None or person is None:
        return refuse(s, event, reason or "unknown_principal", person)
    access = ACC.agent_access(s, agent) if agent is not None else ACC.effective_access(s, person)
    digest = request_sha256(event)

    stored = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.channel == event.channel,
                                                      AgentChannelEvent.event_id == event.event_id))
    if stored is not None:
        same = (stored.person_id, stored.agent_profile_id, stored.request_sha256) == \
            (person.id, agent.id if agent else None, digest)
        if not same:
            return refuse(s, event, "event_conflict", person)
        if not _still_readable(s, access, stored.response["citations"]):
            return refuse(s, event, "not_readable_now", person)
        return DualPayloadAgentResponse.from_body(stored.response)          # no audit event (R-90)

    ans = A.answer(s, adapter, access, event.text, actor=person, on=on, historical=event.historical,
                   as_of=event.as_of, store=store, agent_id=agent.id if agent else None, event_id=event.event_id)
    citations = tuple(c.body() for c in ans.citations)
    failed = C.problems(ans.spoken_summary, ans.written_response, citations)
    if failed:
        log(s, person, "channel.response.held", "agent_channel_event", None, rules=failed, channel=event.channel,
            event_id=event.event_id)
        resp = DualPayloadAgentResponse(event.event_id, _new_id(), "", "", (), "held", APPROVAL_STATE,
                                        ans.revision_filter, ans.generated_by, INTEGRATION_MODE, _new_id())
    else:
        resp = DualPayloadAgentResponse(event.event_id, _new_id(), ans.written_response, ans.spoken_summary,
                                        citations, ans.policy_status, APPROVAL_STATE, ans.revision_filter,
                                        ans.generated_by, INTEGRATION_MODE, _new_id())
    if speak is not None:
        resp = speak(s, person, resp)
    row = AgentChannelEvent(channel=event.channel, event_id=event.event_id,
                            channel_message_id=event.channel_message_id, session_id=event.session_id,
                            person_id=person.id, agent_profile_id=agent.id if agent else None,
                            request_sha256=digest, response_id=resp.response_id, trace_id=resp.trace_id,
                            policy_status=resp.policy_status, integration_mode=INTEGRATION_MODE,
                            response=resp.body(), received_at=event.received_at)
    try:
        with s.begin_nested():
            s.add(row)
    except IntegrityError:
        raise EventInProgress("this event id was recorded by another request; send it again") from None
    return resp
