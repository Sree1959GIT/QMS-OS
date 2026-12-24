"""Whether a provider may be used now, for whoever uses one (MVP-4 slice 14b; ADR 0012 (3); R-155, R-157, R-161).

One question and no action: what an approval is and how it comes about is ``service.py`` and ``authority.py``. An
answer holds for the moment it is given, so it is asked before every page of a sync and again when the page commits."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from ..providers.contract import ProviderSpec
from .service import MAIL, usable

NOT_IN_USE = "connection_not_in_use"
DIFFERS = "connection_differs"


def refusal(s: Session, spec: ProviderSpec, mailbox: str | None, *, hold: bool = False) -> str | None:
    """Why this provider may not be used for this mailbox now, or None when it may. The approval in use must name
    exactly this provider, mode, scope and mailbox (``None``: no mailbox in particular). With ``hold`` the approval
    stays as it is until the caller's transaction ends (``service.Busy`` when somebody is changing it)."""
    v = usable(s, MAIL, hold=hold)
    if v is None:
        return NOT_IN_USE
    c = json.loads(v.config_json)
    same = (c["provider"], c["mode"], c["scopes"]) == (spec.provider_id, spec.integration_mode.value, [spec.family])
    return None if same and mailbox in (None, c["mailbox"]) else DIFFERS
