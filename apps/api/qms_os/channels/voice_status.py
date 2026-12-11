"""The voice channel's degraded state (MVP-3 slice 5; ADR 0010 (g); R-111 A, R-119). Mode ``simulated``.

Specification journey 6: after a restart "operator sees explicit degraded state". ``GET
/api/v1/simulator/voice/status`` (signed-in humans) says, for the server process that answers it, whether the speech
recogniser and the speech synthesiser are up, down or not configured and whether the evidence store is configured,
and what that means for the voice channel:

- recogniser down or not configured, or no evidence store: a new voice message is refused (503) and nothing is
  stored; a repeated update already received still returns its stored receipt; pending transcripts can still be
  viewed, confirmed or corrected;
- synthesiser down or not configured: answers, read it and explain give the written text with speech ``unavailable``.

The state is read when asked (each adapter's ``health`` once per request); nothing is stored, audited or retried. The
body names providers and states only: no transcript, answer, person or count."""
from __future__ import annotations

from ..evidence.contract import EvidenceStore
from ..providers.speech import SpeechRegistry
from .contract import INTEGRATION_MODE

UP, DOWN, NOT_CONFIGURED = "up", "down", "not_configured"
OK, DEGRADED = "ok", "degraded"
RECEIVING_REFUSED = "receiving_refused"
SPEECH_UNAVAILABLE = "speech_unavailable"


def _adapter(a) -> dict:
    if a is None:
        return {"status": NOT_CONFIGURED}
    return {"status": UP if a.health() else DOWN, "provider_id": a.spec.provider_id, "provider_version": a.version,
            "integration_mode": a.spec.integration_mode.value}


def status(speech: SpeechRegistry, store: EvidenceStore | None) -> dict:
    asr, tts = _adapter(speech.recognizer()), _adapter(speech.synthesizer())
    effects = []
    if asr["status"] != UP or store is None:
        effects.append(RECEIVING_REFUSED)
    if tts["status"] != UP:
        effects.append(SPEECH_UNAVAILABLE)
    return {"integration_mode": INTEGRATION_MODE, "state": DEGRADED if effects else OK,
            "speech_recognition": asr, "speech_synthesis": tts,
            "evidence_store": {"status": "configured" if store is not None else NOT_CONFIGURED},
            "effects": effects}
