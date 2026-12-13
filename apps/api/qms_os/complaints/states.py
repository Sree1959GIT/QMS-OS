"""The work-item states of complaints and CAPAs (MVP-4 slice 6; ADR 0011 (j); R-135 A, R-146): the specification's
section 9 states ``detected -> triaged -> proposed -> evidence_checked -> human_review -> approved/rejected -> executed
-> independently_verified -> closed``, with ``rework`` and ``blocked`` as states. ``overdue`` is not a state: it is
read from the due date and the application clock, because entering a state needs a human's transition and nobody
acts when a date passes (R-146).

Pure data and functions: this module imports nothing from QMS OS. Who may take an action is decided in
``service.py``; this module says only from which states an action may start and where it leads.
"""
from __future__ import annotations

MACHINE = "work-item/1"

DETECTED, TRIAGED, PROPOSED, EVIDENCE_CHECKED = "detected", "triaged", "proposed", "evidence_checked"
HUMAN_REVIEW, APPROVED, REJECTED, EXECUTED = "human_review", "approved", "rejected", "executed"
VERIFIED, CLOSED, REWORK, BLOCKED = "independently_verified", "closed", "rework", "blocked"

STATES = (DETECTED, TRIAGED, PROPOSED, EVIDENCE_CHECKED, HUMAN_REVIEW, APPROVED, REJECTED, EXECUTED, VERIFIED,
          CLOSED, REWORK, BLOCKED)
# a blocked item may be unblocked; a closed one is final; every other state may be blocked
BLOCKABLE = tuple(st for st in STATES if st not in (CLOSED, BLOCKED))

# action -> (the states it may start from, the state it leads to); ``None`` as the target: back to ``blocked_from``
# (unblock) or unchanged (raise_capa, recorded on the complaint as a transition that keeps its state)
ACTIONS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "triage": ((DETECTED,), TRIAGED),
    "propose": ((TRIAGED, REWORK), PROPOSED),
    "check_evidence": ((PROPOSED,), EVIDENCE_CHECKED),
    "submit": ((EVIDENCE_CHECKED,), HUMAN_REVIEW),
    "approve": ((HUMAN_REVIEW,), APPROVED),
    "reject": ((HUMAN_REVIEW,), REJECTED),
    "rework": ((REJECTED, EXECUTED), REWORK),
    "execute": ((APPROVED,), EXECUTED),
    "verify": ((EXECUTED,), VERIFIED),
    "close": ((VERIFIED,), CLOSED),
    "block": (BLOCKABLE, BLOCKED),
    "unblock": ((BLOCKED,), None),
    "raise_capa": ((TRIAGED, PROPOSED, EVIDENCE_CHECKED, HUMAN_REVIEW, APPROVED, EXECUTED, REWORK), None),
}
COMPLAINT_ACTIONS = tuple(ACTIONS)
CAPA_ACTIONS = tuple(a for a in ACTIONS if a != "raise_capa")


def may_start(action: str, status: str) -> bool:
    return status in ACTIONS[action][0]


def target(action: str, status: str, blocked_from: str | None) -> str:
    """The state ``action`` leads to from ``status`` (which ``may_start`` has allowed)."""
    to = ACTIONS[action][1]
    if to is not None:
        return to
    if action == "unblock":
        assert blocked_from in BLOCKABLE, blocked_from
        return blocked_from
    return status


def is_overdue(status: str, due_date, today) -> bool:
    """Read, never stored: a due date has passed and the item is not closed."""
    return due_date is not None and status != CLOSED and due_date < today
