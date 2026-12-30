"""What one version of the connector ``model`` may name (R-168): the local AI models the application may use. Mode
``test``; the approval itself is that of every technical connection (``service.py``, ``authority.py``; R-160).

The configuration has exactly: the ``provider`` (one that is known here to run on this computer), the ``mode``, the
``endpoint`` (``http://127.0.0.1`` with a port, in that one spelling) and 1 to 8 ``models``, each with its exact name,
its digest and the most sensitive data class it may be given. A model name whose egress would not be local, such as an
Ollama cloud model, is refused. **No refusal repeats a submitted value**, nor an unknown field's name.

This module reaches no endpoint and calls no model."""
from __future__ import annotations

import re

from ..providers.contract import DataClass, EgressClass, IntegrationMode, ProviderSpec
from ..providers.egress import LOCAL_PROVIDERS, effective_egress
from ..providers.gateway import IDENTIFIER
from ..services.common import RuleViolation

MODE = IntegrationMode.TEST
FIELDS = frozenset({"provider", "mode", "endpoint", "models"})
MODEL_FIELDS = frozenset({"name", "digest", "max_data_class"})
MAX_MODELS, NAME_LIMIT = 8, 200
ENDPOINT_RE = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")       # no other host, spelling, user, path or slash
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
CLASSES = tuple(d.value for d in DataClass)


def _endpoint(value: object) -> str:
    found = ENDPOINT_RE.fullmatch(value) if isinstance(value, str) else None
    if found is None or int(found.group(1)) > 65535:
        raise RuleViolation("endpoint must be http://127.0.0.1 with a port, and nothing else")
    return found.group(0)


def _model(value: object, provider: str) -> dict:
    if not isinstance(value, dict) or set(value) != MODEL_FIELDS:
        raise RuleViolation("each model must have exactly these fields: " + ", ".join(sorted(MODEL_FIELDS)))
    name, digest, ceiling = value["name"], value["digest"], value["max_data_class"]
    if not isinstance(name, str) or len(name) > NAME_LIMIT or not IDENTIFIER.fullmatch(name):
        raise RuleViolation(f"a model's name must be its exact name without spaces, at most {NAME_LIMIT} characters")
    spec = ProviderSpec(provider, LOCAL_PROVIDERS[provider], EgressClass.LOCAL, MODE)
    if effective_egress(spec, name) is not EgressClass.LOCAL:
        raise RuleViolation("a model's name must not be that of a cloud model: only local models may be used")
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise RuleViolation("a model's digest must be sha256: and 64 lower-case hexadecimal characters")
    if not isinstance(ceiling, str) or ceiling not in CLASSES:
        raise RuleViolation(f"a model's max_data_class must be one of: {', '.join(CLASSES)}")
    return {"name": name, "digest": digest, "max_data_class": ceiling}


def configuration(value: object) -> dict:
    """The canonical configuration, or a refusal that names the rule and never the value."""
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise RuleViolation("configuration must have exactly these fields: " + ", ".join(sorted(FIELDS)))
    provider = value["provider"]
    if not isinstance(provider, str) or provider not in LOCAL_PROVIDERS:
        raise RuleViolation(f"provider must be one of: {', '.join(LOCAL_PROVIDERS)}")
    if value["mode"] != MODE.value:
        raise RuleViolation(f"mode must be {MODE.value}")
    endpoint, models = _endpoint(value["endpoint"]), value["models"]
    if not isinstance(models, list) or not 1 <= len(models) <= MAX_MODELS:
        raise RuleViolation(f"models must be a list of 1 to {MAX_MODELS} models")
    named = [_model(m, provider) for m in models]
    if len({m["name"] for m in named}) != len(named):
        raise RuleViolation("each model may be given once")
    return {"provider": provider, "mode": MODE.value, "endpoint": endpoint,
            "models": sorted(named, key=lambda m: m["name"])}
