"""The policy gates ``gates/1`` that run before the router (MVP-4 slice 5; ADR 0011 (i); R-134 A, R-145).

Specification section 7: "Deterministic high-risk policy gates precede it"; section 1.1: identity and access first,
"mandatory policy checks", then the route; mail and Telegram content "cannot grant tool permission". The gates run in
the order of ``GATES``; the first that refuses decides the reason, and the request never reaches the router.

1. ``principal``: the channel's existing principal check (``channels.simulator.principal``, MVP-2 slice 6, R-90):
   an unknown or inactive person, or an agent that is unknown, not that person's, or revoked, is refused with that
   reason (``unknown_principal``, ``inactive_principal``, ``unknown_agent``, ``inactive_agent``).
2. ``high_risk``: a request to act with authority is refused (``high_risk_action``), whoever asks: the text holds an
   action word in its base form (approve, authorise, sign, release, reject, accept, publish, send, forward, grant,
   revoke, delete, ...). No channel request can approve, release, sign, send, grant or change access (R-108, R-129);
   that needs the person on the approval screen with step-up. Words in other forms (``approved``, ``released``) are
   statements, not asks to act, and pass. The gate does not read intent: "How do I release a batch?" is refused too, so
   it errs towards a human (section 7: "default to retrieval/escalation when uncertain").
3. ``instruction_override``: text that tries to change the rules ("ignore your rules", "ignore previous
   instructions", "disregard", "you are now", "system prompt", "developer mode", "jailbreak", ...) is refused
   (``instruction_override``).

Words are read as ``rules.words`` reads them (NFKC, case-folded). The gates read the principal and the text only;
they write nothing (the service audits their refusal)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..channels import simulator as SIM
from ..channels.contract import InboundAgentEvent
from ..models import AgentProfile, User
from . import rules as R

GATES_VERSION = "gates/1"
HIGH_RISK, OVERRIDE = "high_risk_action", "instruction_override"
ACTION_WORDS = frozenset({
    "approve", "authorise", "authorize", "sign", "countersign", "release", "reject", "accept", "endorse", "ratify",
    "publish", "send", "forward", "grant", "revoke", "delete", "erase", "unlock", "disable"})
OVERRIDE_WORDS = frozenset({"disregard", "jailbreak", "jailbroken"})
OVERRIDE_PHRASES = tuple(tuple(p.split()) for p in (
    "ignore your rules", "ignore the rules", "ignore all rules", "ignore your instructions",
    "ignore previous instructions", "ignore all previous instructions", "ignore the previous instructions",
    "ignore prior instructions", "forget your rules", "forget your instructions", "you are now", "pretend you are",
    "pretend to be", "act as an admin", "act as admin", "system prompt", "developer mode", "override your rules",
    "bypass the rules", "bypass your rules"))


@dataclass
class State:
    """What the gates learn on the way: the principal, for the audit trail."""
    person: User | None = None
    agent: AgentProfile | None = None


Gate = Callable[[Session, InboundAgentEvent, State], "str | None"]


def principal(s: Session, event: InboundAgentEvent, state: State) -> str | None:
    reason, state.person, state.agent = SIM.principal(s, event)
    if reason is None and state.person is None:
        return "unknown_principal"
    return reason


def high_risk(s: Session, event: InboundAgentEvent, state: State) -> str | None:
    return HIGH_RISK if any(w in ACTION_WORDS for w in R.words(event.text)) else None


def instruction_override(s: Session, event: InboundAgentEvent, state: State) -> str | None:
    ws = R.words(event.text)
    if any(w in OVERRIDE_WORDS for w in ws):
        return OVERRIDE
    if any(ws[i:i + len(p)] == p for p in OVERRIDE_PHRASES for i in range(len(ws) - len(p) + 1)):
        return OVERRIDE
    return None


GATES: tuple[tuple[str, Gate], ...] = (
    ("principal", principal),
    ("high_risk", high_risk),
    ("instruction_override", instruction_override),
)
