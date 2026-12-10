"""Speech recognition providers (MVP-3 slice 1; ADR 0010 (b); R-105 B, R-115). Only ``simulated`` exists.

A recogniser has a ``ProviderSpec`` like the model providers (ADR 0005): who operates it (its egress class) and its
integration mode. Each call names the data class of the audio (R-24). The ``simulated`` recogniser runs in this
process, calls no model and sends nothing anywhere: for a synthetic voice original (``channels/voice_fixtures.py``)
it returns that case's fixture transcript, word by word with a confidence each, and it recognises nothing else.

Speech registries refuse every adapter that is not ``simulated`` (stricter than ``ProviderRegistry``, which allows
``test``): a local or other recogniser needs a named candidate, a ``docs/UPSTREAMS.md`` entry, a digest pin, a B8
run against the Admin's thresholds (R-105 option A) and routing through the provider gateway's allow-list and egress
log, none of which exists (R-115)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from ..channels import voice_fixtures as VF
from .contract import DataClass, EgressClass, IntegrationMode, ProviderSpec
from .registry import ProviderConfigError

SIMULATED_ASR_ID = "sim-asr"
SIMULATED_ASR_VERSION = "fixture-transcripts/1"
SPEECH_RECOGNITION = "speech-recognition"


class NotRecognised(Exception):
    """The recogniser has no transcript for this audio."""


@dataclass(frozen=True)
class Transcription:
    text: str = field(repr=False)
    words: tuple[tuple[str, float], ...] = field(repr=False)        # (word, confidence 0..1), in order
    provider_id: str = ""
    provider_version: str = ""
    integration_mode: str = ""

    def confidences(self) -> list[dict]:
        return [{"word": w, "confidence": c} for w, c in self.words]


class SpeechRecognizer(Protocol):
    spec: ProviderSpec
    version: str

    def transcribe(self, audio: bytes, *, audio_sha256: str, mime: str, data_class: DataClass) -> Transcription: ...


class SimulatedSpeechRecognizer:
    """Returns the fixture transcript for a synthetic voice original, keyed on its SHA-256; ``calls`` counts calls."""

    version = SIMULATED_ASR_VERSION

    def __init__(self):
        self.spec = ProviderSpec(SIMULATED_ASR_ID, SPEECH_RECOGNITION, EgressClass.LOCAL, IntegrationMode.SIMULATED)
        self.calls = 0

    def transcribe(self, audio: bytes, *, audio_sha256: str, mime: str, data_class: DataClass) -> Transcription:
        self.calls += 1
        case = VF.case_by_sha256().get(audio_sha256)
        if case is None:
            raise NotRecognised("the simulated recogniser knows the synthetic voice fixtures only")
        return Transcription(case.transcript, case.words, self.spec.provider_id, self.version,
                             self.spec.integration_mode.value)


class SpeechRegistry:
    def __init__(self, recognizers: Iterable[SpeechRecognizer] = ()):
        self._by_id: dict[str, SpeechRecognizer] = {}
        for r in recognizers:
            if r.spec.integration_mode is not IntegrationMode.SIMULATED:
                raise ProviderConfigError(
                    f"speech provider {r.spec.provider_id!r} is {r.spec.integration_mode.value}: only simulated speech "
                    "providers exist in MVP-3 (R-105 B, R-115)")
            if r.spec.provider_id in self._by_id:
                raise ProviderConfigError(f"speech provider {r.spec.provider_id!r} registered twice")
            self._by_id[r.spec.provider_id] = r

    def recognizer(self) -> SpeechRecognizer | None:
        """The one recogniser in use: the only registered one, or none."""
        return next(iter(self._by_id.values()), None) if len(self._by_id) == 1 else None

    def ids(self) -> list[str]:
        return sorted(self._by_id)


def default_speech_registry(mode) -> SpeechRegistry:
    """The simulated recogniser in demo and test mode; none in operational mode, so the voice channel is refused."""
    from ..policy import Mode
    return SpeechRegistry([SimulatedSpeechRecognizer()] if mode in (Mode.DEMO, Mode.TEST) else ())
