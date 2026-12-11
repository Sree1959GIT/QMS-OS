"""Speech recognition and synthesis providers (MVP-3 slices 1, 3 and 5; ADR 0010 (b), (g); R-105 B, R-106 B, R-115,
R-117, R-119). Only ``simulated`` exists.

A recogniser or synthesiser has a ``ProviderSpec`` like the model providers (ADR 0005): who operates it (its egress
class) and its integration mode. Each call names the data class of what it is given (R-24).

- The ``simulated`` recogniser runs in this process, calls no model and sends nothing anywhere: for a synthetic voice
  original (``channels/voice_fixtures.py``) it returns that case's fixture transcript, word by word with a confidence
  each, and it recognises nothing else. Its ``outage`` switch (slice 5, R-119) stands for a recogniser that is down:
  ``health`` then fails and so does any recognition, and the voice channel refuses new messages (503).
- The ``simulated`` synthesiser (R-106 B) runs in this process, calls no model and sends nothing anywhere: it records
  the exact text it was given and returns a deterministic placeholder audio hash (the SHA-256 of a fixed prefix and
  that text). No audio is produced, stored, played or sent. Its ``outage`` switch stands for an audio-service outage:
  ``health`` then fails and so does any synthesis (specification section 8: the written response only, with a
  speech-unavailable status).

Speech registries refuse every adapter that is not ``simulated`` (stricter than ``ProviderRegistry``, which allows
``test``): a local or other recogniser or synthesiser needs a named candidate, a ``docs/UPSTREAMS.md`` entry, a
digest pin, a B8 run against the Admin's thresholds (R-105 and R-106 option A) and routing through the provider
gateway's allow-list and egress log, none of which exists (R-115, R-117).

``QMS_SIMULATED_SPEECH_OUTAGE`` (R-119), read once when a demo or test server starts: ``recognition``, ``synthesis``
or both (comma-separated) start the ``simulated`` recogniser and/or synthesiser in an outage, so a server process can
show its degraded state; any other value, or the variable set in operational mode, is a start-up error."""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from ..channels import voice_fixtures as VF
from .contract import DataClass, EgressClass, IntegrationMode, ProviderSpec
from .registry import ProviderConfigError

SIMULATED_ASR_ID = "sim-asr"
SIMULATED_ASR_VERSION = "fixture-transcripts/1"
SPEECH_RECOGNITION = "speech-recognition"
SIMULATED_TTS_ID = "sim-tts"
SIMULATED_TTS_VERSION = "placeholder-audio/1"
SPEECH_SYNTHESIS = "speech-synthesis"
PLACEHOLDER_PREFIX = b"QMS OS simulated speech: placeholder, no audio/1\n"
OUTAGE_ENV = "QMS_SIMULATED_SPEECH_OUTAGE"
OUTAGE_RECOGNITION, OUTAGE_SYNTHESIS = "recognition", "synthesis"


class NotRecognised(Exception):
    """The recogniser has no transcript for this audio."""


class RecognitionUnavailable(Exception):
    """The recogniser is down (an outage): nothing was recognised."""


class SynthesisUnavailable(Exception):
    """The synthesiser produced no speech (an audio-service outage)."""


@dataclass(frozen=True)
class Transcription:
    text: str = field(repr=False)
    words: tuple[tuple[str, float], ...] = field(repr=False)        # (word, confidence 0..1), in order
    provider_id: str = ""
    provider_version: str = ""
    integration_mode: str = ""

    def confidences(self) -> list[dict]:
        return [{"word": w, "confidence": c} for w, c in self.words]


@dataclass(frozen=True)
class Synthesis:
    """The synthesiser's own account of one call: the text it was given (and so speaks), that text's SHA-256 as it
    computed it, and the audio's SHA-256 (``simulated``: a placeholder; no audio exists)."""
    text: str = field(repr=False)
    text_sha256: str = ""
    audio_sha256: str = ""
    audio_placeholder: bool = True
    provider_id: str = ""
    provider_version: str = ""
    integration_mode: str = ""


class SpeechRecognizer(Protocol):
    spec: ProviderSpec
    version: str

    def health(self) -> bool: ...

    def transcribe(self, audio: bytes, *, audio_sha256: str, mime: str, data_class: DataClass) -> Transcription: ...


class SpeechSynthesizer(Protocol):
    spec: ProviderSpec
    version: str

    def health(self) -> bool: ...

    def synthesize(self, text: str, *, data_class: DataClass) -> Synthesis: ...


class SimulatedSpeechRecognizer:
    """Returns the fixture transcript for a synthetic voice original, keyed on its SHA-256; ``calls`` counts calls.
    ``outage`` stands for a recogniser that is down: ``health`` is False and ``transcribe`` raises
    ``RecognitionUnavailable``."""

    version = SIMULATED_ASR_VERSION

    def __init__(self, *, outage: bool = False):
        self.spec = ProviderSpec(SIMULATED_ASR_ID, SPEECH_RECOGNITION, EgressClass.LOCAL, IntegrationMode.SIMULATED)
        self.outage = outage
        self.calls = 0
        self.health_checks = 0

    def health(self) -> bool:
        self.health_checks += 1
        return not self.outage

    def transcribe(self, audio: bytes, *, audio_sha256: str, mime: str, data_class: DataClass) -> Transcription:
        self.calls += 1
        if self.outage:
            raise RecognitionUnavailable("the simulated recogniser is in an outage")
        case = VF.case_by_sha256().get(audio_sha256)
        if case is None:
            raise NotRecognised("the simulated recogniser knows the synthetic voice fixtures only")
        return Transcription(case.transcript, case.words, self.spec.provider_id, self.version,
                             self.spec.integration_mode.value)


def placeholder_audio_sha256(text: str) -> str:
    """The simulated synthesiser's placeholder audio hash for ``text`` (no audio exists)."""
    return hashlib.sha256(PLACEHOLDER_PREFIX + text.encode("utf-8")).hexdigest()


class SimulatedSpeechSynthesizer:
    """Records every text it is given, exactly (``given``), and returns a placeholder audio hash. ``outage`` stands for
    an audio-service outage: ``health`` is False and ``synthesize`` raises ``SynthesisUnavailable``."""

    version = SIMULATED_TTS_VERSION

    def __init__(self, *, outage: bool = False):
        self.spec = ProviderSpec(SIMULATED_TTS_ID, SPEECH_SYNTHESIS, EgressClass.LOCAL, IntegrationMode.SIMULATED)
        self.outage = outage
        self.given: list[str] = []
        self.health_checks = 0

    def health(self) -> bool:
        self.health_checks += 1
        return not self.outage

    def synthesize(self, text: str, *, data_class: DataClass) -> Synthesis:
        if self.outage:
            raise SynthesisUnavailable("the simulated synthesiser is in an outage")
        self.given.append(text)
        return Synthesis(text, hashlib.sha256(text.encode("utf-8")).hexdigest(), placeholder_audio_sha256(text), True,
                         self.spec.provider_id, self.version, self.spec.integration_mode.value)


def _only_simulated(providers: Iterable, kind: str) -> dict:
    by_id: dict = {}
    for p in providers:
        if p.spec.integration_mode is not IntegrationMode.SIMULATED:
            raise ProviderConfigError(
                f"speech provider {p.spec.provider_id!r} is {p.spec.integration_mode.value}: only simulated speech "
                "providers exist in MVP-3 (R-105 B, R-106 B, R-115)")
        if p.spec.provider_id in by_id:
            raise ProviderConfigError(f"{kind} {p.spec.provider_id!r} registered twice")
        by_id[p.spec.provider_id] = p
    return by_id


class SpeechRegistry:
    def __init__(self, recognizers: Iterable[SpeechRecognizer] = (), synthesizers: Iterable[SpeechSynthesizer] = ()):
        self._by_id: dict[str, SpeechRecognizer] = _only_simulated(recognizers, "speech provider")
        self._synth_by_id: dict[str, SpeechSynthesizer] = _only_simulated(synthesizers, "speech synthesiser")

    def recognizer(self) -> SpeechRecognizer | None:
        """The one recogniser in use: the only registered one, or none."""
        return next(iter(self._by_id.values()), None) if len(self._by_id) == 1 else None

    def synthesizer(self) -> SpeechSynthesizer | None:
        """The one synthesiser in use: the only registered one, or none (then speech is unavailable)."""
        return next(iter(self._synth_by_id.values()), None) if len(self._synth_by_id) == 1 else None

    def ids(self) -> list[str]:
        return sorted(self._by_id)

    def synthesizer_ids(self) -> list[str]:
        return sorted(self._synth_by_id)


def outages(mode, env: Mapping[str, str] | None) -> frozenset[str]:
    """The outages ``QMS_SIMULATED_SPEECH_OUTAGE`` asks for (R-119); a start-up error for any other value, or for the
    variable set in operational mode. ``env`` None (the CLI) reads nothing."""
    from ..policy import Mode
    raw = (env or {}).get(OUTAGE_ENV)
    if raw is None:
        return frozenset()
    if mode not in (Mode.DEMO, Mode.TEST):
        raise ProviderConfigError(f"{OUTAGE_ENV} is for the simulated speech providers in demo or test mode only")
    names = [n.strip() for n in raw.split(",")]
    allowed = (OUTAGE_RECOGNITION, OUTAGE_SYNTHESIS)
    if any(n not in allowed for n in names) or len(set(names)) != len(names):
        raise ProviderConfigError(f"{OUTAGE_ENV} must be {OUTAGE_RECOGNITION}, {OUTAGE_SYNTHESIS} or both, "
                                  "comma-separated")
    return frozenset(names)


def default_speech_registry(mode, env: Mapping[str, str] | None = None) -> SpeechRegistry:
    """The simulated recogniser and synthesiser in demo and test mode, each in an outage when ``env`` asks for it
    (R-119); none in operational mode, so the voice channel is refused."""
    from ..policy import Mode
    down = outages(mode, env)
    if mode in (Mode.DEMO, Mode.TEST):
        return SpeechRegistry([SimulatedSpeechRecognizer(outage=OUTAGE_RECOGNITION in down)],
                              [SimulatedSpeechSynthesizer(outage=OUTAGE_SYNTHESIS in down)])
    return SpeechRegistry()
