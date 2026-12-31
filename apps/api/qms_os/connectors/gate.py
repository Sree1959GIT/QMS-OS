"""Whether a provider may be used now, for whoever uses one (MVP-4 slice 14b; ADR 0012 (3); R-155, R-157, R-161, R-170;
for local models R-168).

Questions and no action: what an approval is and how it comes about is ``service.py`` and ``authority.py``. An
answer holds for the moment it is given, so it is asked before every page of a sync and again when the page commits,
and before every call of a model. An approval of one connector says nothing about another: ``refusal`` reads that of
``mail`` only, and ``approved_model`` that of ``model`` only."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from ..providers.contract import ApprovedModel, DataClass, EgressClass, IntegrationMode, ProviderSpec
from ..providers.egress import effective_egress
from .service import LIVE, MAIL, MODEL, approved, usable, versions

NOT_IN_USE = "connection_not_in_use"
DIFFERS = "connection_differs"


@dataclass(frozen=True)
class Version:
    """What the commands around a mailbox's key may know of a version of its connection (R-171)."""
    id: int
    number: int
    digest: str
    key_name: str


def refusal(s: Session, spec: ProviderSpec, mailbox: str | None, *, hold: bool = False) -> str | None:
    """Why this provider may not be used for this mailbox now, or None when it may. The approval in use must name
    exactly this provider, mode, scope, hosts and mailbox (``None``: no mailbox in particular). With ``hold`` the
    approval stays as it is until the caller's transaction ends (``service.Busy`` when somebody is changing it)."""
    v = usable(s, MAIL, hold=hold)
    if v is None:
        return NOT_IN_USE
    return None if _names(json.loads(v.config_json), spec, mailbox) else DIFFERS


def _names(c: dict[str, Any], spec: ProviderSpec, mailbox: str | None) -> bool:
    same = (c["provider"], c["mode"], c["scopes"]) == (spec.provider_id, spec.integration_mode.value, [spec.family])
    return same and _hosts_named(spec, c["egress_hosts"]) and mailbox in (None, c["mailbox"])


def key_name(s: Session, spec: ProviderSpec, mailbox: str | None) -> str | None:
    """The name of the secret in the approval in use, for a provider it allows; the name only, never a value (R-171)."""
    v = usable(s, MAIL)
    c = json.loads(v.config_json) if v is not None else None
    return c["secret_ref"] if c is not None and _names(c, spec, mailbox) else None


def approved_for(s: Session, spec: ProviderSpec, mailbox: str) -> Version | None:
    """The approved version, if it names exactly this provider and mailbox. For the sign-in only, which comes before the
    approval is put into use (R-171); it says nothing about fetching."""
    v = approved(s, MAIL)
    c = json.loads(v.config_json) if v is not None else None
    return Version(v.id, v.version, v.digest, c["secret_ref"]) if v and c and _names(c, spec, mailbox) else None


def live_versions(s: Session, mailbox: str) -> list[Version]:
    """Every version for this live mailbox, ended ones too, the newest first: a connection is usually revoked before its
    key is withdrawn (R-171)."""
    found = [(v, json.loads(v.config_json)) for v in reversed(versions(s, MAIL))]
    return [Version(v.id, v.version, v.digest, c["secret_ref"]) for v, c in found
            if (c["mode"], c["mailbox"]) == (LIVE, mailbox)]


def _hosts_named(spec: ProviderSpec, named: list[str]) -> bool:
    """Exactly the hosts the adapter says it needs, no more and no fewer (R-170). An adapter in mode ``test`` says none:
    it reaches this computer only, which no approval can name (``mail/gmail.py``, ``check_peer``). A live one that says
    none is refused."""
    if spec.hosts is None:
        return spec.integration_mode is IntegrationMode.TEST
    return named == sorted(spec.hosts)


def approved_model(s: Session, spec: ProviderSpec, model: str) -> ApprovedModel | str:
    """What the approval in use allows for this model, or the reason why it does not allow it. It must name exactly
    this provider, mode, endpoint and model. The digest and the data class are the caller's to compare
    (``providers/gateway.py``)."""
    v = usable(s, MODEL)
    if v is None:
        return NOT_IN_USE
    c = json.loads(v.config_json)
    same = (c["provider"], c["mode"], c["endpoint"]) == (spec.provider_id, spec.integration_mode.value, spec.endpoint)
    named = next((m for m in c["models"] if m["name"] == model), None)
    if not same or named is None or effective_egress(spec, model) is not EgressClass.LOCAL:
        return DIFFERS
    return ApprovedModel(named["digest"], DataClass(named["max_data_class"]))
