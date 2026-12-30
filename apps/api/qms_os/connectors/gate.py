"""Whether a provider may be used now, for whoever uses one (MVP-4 slice 14b; ADR 0012 (3); R-155, R-157, R-161, R-170;
for local models R-168).

One question and no action: what an approval is and how it comes about is ``service.py`` and ``authority.py``. An
answer holds for the moment it is given, so it is asked before every page of a sync and again when the page commits,
and before every call of a model. An approval of one connector says nothing about another: ``refusal`` reads that of
``mail`` only, and ``approved_model`` that of ``model`` only."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from ..providers.contract import ApprovedModel, DataClass, EgressClass, IntegrationMode, ProviderSpec
from ..providers.egress import effective_egress
from .service import MAIL, MODEL, usable

NOT_IN_USE = "connection_not_in_use"
DIFFERS = "connection_differs"


def refusal(s: Session, spec: ProviderSpec, mailbox: str | None, *, hold: bool = False) -> str | None:
    """Why this provider may not be used for this mailbox now, or None when it may. The approval in use must name
    exactly this provider, mode, scope, hosts and mailbox (``None``: no mailbox in particular). With ``hold`` the
    approval stays as it is until the caller's transaction ends (``service.Busy`` when somebody is changing it)."""
    v = usable(s, MAIL, hold=hold)
    if v is None:
        return NOT_IN_USE
    c = json.loads(v.config_json)
    same = (c["provider"], c["mode"], c["scopes"]) == (spec.provider_id, spec.integration_mode.value, [spec.family])
    return None if same and _hosts_named(spec, c["egress_hosts"]) and mailbox in (None, c["mailbox"]) else DIFFERS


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
