"""``decide``: the policy gates, then the rules router (MVP-4 slice 5; ADR 0011 (i); R-134 A, R-145). Mode ``test``.

1. Each gate of ``gates.GATES`` runs in order. The first refusal ends the decision: ``refused`` with the gate and its
   reason, audited ``routing.refused``, and the router is never called (no route is computed for it).
2. Otherwise ``rules.route`` gives the typed route, audited ``routing.routed`` with the route's fields.

Both audit events carry the channel and the event id, never the request's text, a quote or a word of it. The decision
is computed afresh each time (the rules are deterministic, so the same event gets the same decision) and nothing but
the audit event is written: no route is stored, and a route assigns, creates, grants or sends nothing. No HTTP route,
CLI or channel path calls ``decide`` in this slice (R-145); the chat simulator, voice and Telegram paths are unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..channels.contract import InboundAgentEvent
from ..services.common import log
from . import gates as G
from . import rules as R

INTEGRATION_MODE = "test"
STATUSES = ("routed", "refused")


@dataclass(frozen=True)
class Decision:
    status: str                      # routed | refused
    gate: str | None                 # the refusing gate
    reason: str | None               # its reason code
    route: R.Route | None            # only when routed
    gates: str = G.GATES_VERSION
    integration_mode: str = INTEGRATION_MODE

    def __post_init__(self):
        assert self.status in STATUSES, self.status
        assert (self.status == "routed") == (self.route is not None) == (self.gate is None) == (self.reason is None)

    def body(self) -> dict:
        return {"status": self.status, "gate": self.gate, "reason": self.reason,
                "route": self.route.body() if self.route is not None else None, "gates": self.gates,
                "integration_mode": self.integration_mode}


def decide(s: Session, event: InboundAgentEvent) -> Decision:
    state = G.State()
    for name, gate in G.GATES:
        reason = gate(s, event, state)
        if reason is not None:
            log(s, state.person, "routing.refused", "agent_channel_event", None, gate=name, reason=reason,
                channel=event.channel, event_id=event.event_id, gates=G.GATES_VERSION)
            return Decision("refused", name, reason, None)
    route = R.route(event.text)
    log(s, state.person, "routing.routed", "agent_channel_event", None, channel=event.channel,
        event_id=event.event_id, gates=G.GATES_VERSION, **route.body())
    return Decision("routed", None, None, route)
