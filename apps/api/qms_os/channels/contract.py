"""The agent-channel contract (MVP-2 slice 6; ADR 0009 (e); R-90, R-91, R-100).

Requests are ``InboundAgentEvent`` and responses ``DualPayloadAgentResponse``: the types the chat simulator uses now
(``channel = "simulator"``, integration mode ``simulated``) and that Telegram (MVP-3) and Hermes adapters will use
later, without a contract change.

- The principal (``PrincipalRef``) is resolved from the authenticated session (HTTP) or named by the operator on the
  host (CLI), never from the message text, and never from a display name.
- ``event_id`` is the idempotency key: a repeat from the same principal with the same request returns the stored
  response and writes no audit event (R-90).
- ``written_response`` is the complete cited answer; ``spoken_summary`` is composed separately and never the written
  text read aloud. Both pass the consistency check (``channels/consistency.py``, R-91) before they are returned.
- Answers are read-only in MVP-2, so ``approval_state`` is always ``not_applicable``.
- Voice (MVP-3 slice 1; ADR 0010 (a); R-104 B, R-115): an event from a voice message also carries ``audio_sha256``
  (the original in the evidence store), ``audio_mime`` and ``duration_ms``, all three or none, and its ``text`` is
  the confirmed transcript only. The three fields enter the idempotency digest only when present, so the digest of
  every text event is unchanged.
- Speech (MVP-3 slice 3; ADR 0010 (a), (f); R-106 B, R-110 A, R-117): a voice response may carry a ``speech`` block,
  added only when present (so every text response's body is unchanged): ``status`` ``synthesised`` (with ``text``,
  the exact text sent to synthesis, its ``text_sha256`` and the audio's ``audio_sha256``, a placeholder when
  simulated), ``unavailable`` (the written response only, with a ``reason``) or ``not_spoken`` (nothing was sent to
  synthesis). A refused or held response never carries speech text or audio.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from ..evidence.contract import AUDIO_TYPES, HASH_RE

CHANNEL_SIMULATOR = "simulator"
INTEGRATION_MODE = "simulated"                     # CLAUDE.md: simulated | test | live; nothing here is live
POLICY_STATUSES = ("answered", "no_authorised_source", "refused", "held")
APPROVAL_STATES = ("not_applicable", "draft_for_approval", "approved", "rejected")
NOT_GENERATED = "none"                             # generated_by of a refused response: nothing was composed (R-100)
ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")    # event, channel message and session ids
MAX_TEXT = 500                                     # as POST /api/v1/answers
MAX_VOICE_MS = 60_000                              # declared duration of a voice message (R-115)
REFUSAL_REASONS = ("unknown_principal", "inactive_principal", "unknown_agent", "inactive_agent", "event_conflict",
                   "not_readable_now")
SPEECH_STATUSES = ("synthesised", "unavailable", "not_spoken")


@dataclass(frozen=True)
class PrincipalRef:
    """A person id, or an enrolled agent profile id together with the person it assists (R-48)."""
    person_id: int
    agent_profile_id: int | None = None

    def body(self) -> dict:
        return {"person_id": self.person_id, "agent_profile_id": self.agent_profile_id}


@dataclass(frozen=True)
class InboundAgentEvent:
    event_id: str                   # idempotency key; a repeat returns the stored response, no new audit event
    channel: str                    # "simulator" now; "telegram", "hermes" later
    channel_message_id: str         # e.g. a Telegram update id later
    session_id: str
    principal_ref: PrincipalRef     # from the authenticated session or the operator; never a display name
    received_at: datetime           # timezone-aware UTC
    text: str = field(repr=False)
    historical: bool = False
    as_of: date | None = None       # only with historical
    integration_mode: str = INTEGRATION_MODE
    audio_sha256: str | None = None   # voice only: the original in the evidence store (ADR 0010 (a))
    audio_mime: str | None = None
    duration_ms: int | None = None    # declared by the channel; nothing decodes the audio (R-107 A)

    def __post_init__(self):
        for name in ("event_id", "channel_message_id", "session_id"):
            if not ID_PATTERN.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be 1 to 128 of A-Z, a-z, 0-9, '.', '_', ':' or '-'")
        if not 1 <= len(self.text) <= MAX_TEXT:
            raise ValueError(f"text must be 1 to {MAX_TEXT} characters")
        if self.received_at.tzinfo is None:
            raise ValueError("received_at must be timezone-aware UTC")
        if self.as_of is not None and not self.historical:
            raise ValueError("as_of is only allowed with historical search")
        if self.integration_mode != INTEGRATION_MODE:
            raise ValueError("only the simulated channel exists in MVP-2 (R-90)")
        voice = (self.audio_sha256, self.audio_mime, self.duration_ms)
        if any(v is not None for v in voice):
            if any(v is None for v in voice):
                raise ValueError("audio_sha256, audio_mime and duration_ms go together")
            if not HASH_RE.fullmatch(self.audio_sha256 or ""):
                raise ValueError("audio_sha256 must be a SHA-256 hex digest")
            if self.audio_mime not in AUDIO_TYPES:
                raise ValueError(f"audio_mime must be one of {', '.join(AUDIO_TYPES)}")
            if not isinstance(self.duration_ms, int) or not 1 <= self.duration_ms <= MAX_VOICE_MS:
                raise ValueError(f"duration_ms must be 1 to {MAX_VOICE_MS}")

    def request_body(self) -> dict:
        """What the idempotency digest covers: everything but the receipt time."""
        return {"event_id": self.event_id, "channel": self.channel, "channel_message_id": self.channel_message_id,
                "session_id": self.session_id, "principal": self.principal_ref.body(), "text": self.text,
                "historical": self.historical, "as_of": self.as_of.isoformat() if self.as_of else None,
                "integration_mode": self.integration_mode,
                **({"audio_sha256": self.audio_sha256, "audio_mime": self.audio_mime, "duration_ms": self.duration_ms}
                   if self.audio_sha256 is not None else {})}


@dataclass(frozen=True)
class DualPayloadAgentResponse:
    event_id: str
    response_id: str
    written_response: str           # complete, cited (ADR 0009 (d)); empty when refused or held
    spoken_summary: str             # separately composed; empty when refused or held
    citations: tuple[dict, ...]     # the machine-readable citations (answers.service.Citation.body())
    policy_status: str              # answered | no_authorised_source | refused | held
    approval_state: str             # not_applicable in MVP-2 (read-only answers)
    revision_filter: str            # approved_in_effect | historical
    generated_by: str               # "extractive/1"; "none" when refused
    integration_mode: str           # simulated
    trace_id: str
    speech: dict | None = None      # voice only (MVP-3 slice 3; R-110 A, R-117); see the module docstring

    def __post_init__(self):
        assert self.policy_status in POLICY_STATUSES, self.policy_status
        assert self.approval_state in APPROVAL_STATES, self.approval_state
        if self.policy_status in ("refused", "held"):
            assert not (self.written_response or self.spoken_summary or self.citations), "refused/held carry no text"
        if self.speech is not None:
            assert self.speech.get("status") in SPEECH_STATUSES, self.speech.get("status")
            spoken = self.speech["status"] == "synthesised"
            assert spoken == ("text" in self.speech) == ("audio_sha256" in self.speech), "speech text and audio"
            assert not (spoken and self.policy_status in ("refused", "held")), "refused/held carry no speech"

    def body(self) -> dict:
        return {"event_id": self.event_id, "response_id": self.response_id,
                "written_response": self.written_response, "spoken_summary": self.spoken_summary,
                "citations": [dict(c) for c in self.citations], "policy_status": self.policy_status,
                "approval_state": self.approval_state, "revision_filter": self.revision_filter,
                "generated_by": self.generated_by, "integration_mode": self.integration_mode,
                "trace_id": self.trace_id, **({"speech": dict(self.speech)} if self.speech is not None else {})}

    @classmethod
    def from_body(cls, b: dict) -> DualPayloadAgentResponse:
        return cls(b["event_id"], b["response_id"], b["written_response"], b["spoken_summary"],
                   tuple(b["citations"]), b["policy_status"], b["approval_state"], b["revision_filter"],
                   b["generated_by"], b["integration_mode"], b["trace_id"], b.get("speech"))
