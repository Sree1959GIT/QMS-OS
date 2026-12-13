"""The rule set ``route/1`` (MVP-4 slice 5; ADR 0011 (i); R-134 A, R-145): deterministic, no model, imports nothing
from QMS OS. It reads only the request's text and gives a typed ``Route``: a target (a role code, a knowledge source,
or a human), retrieval or none, urgency and escalation (specification section 7).

The text is normalised (Unicode NFKC, then case-folded) and split into words of letters and digits, joined by ``-``
or ``'`` (``non-conformity`` is one word). A topic matches when the text holds one of its words, or one of its
phrases as consecutive words. The topics, each with its target and whether it retrieves:

- ``documents``: the source ``controlled_documents``, retrieval (procedure, SOP, instruction, form, revision, ...);
- ``complaint``: the role ``MA``, no retrieval (complaint, damaged, defective, delayed, late, ...);
- ``capa``: the role ``MA``, retrieval (CAPA, nonconformity, corrective action, root cause, ...);
- ``audit``: the role ``AUDITOR``, retrieval (audit, auditor, finding, ...);
- ``management``: the role ``MD``, retrieval (management review, quality objective).

Role codes are candidates until R-4 (as D-04 and D-15). How the matched topics combine, never a guess:

1. topics naming **more than one role** are a conflict: the route is a human, no retrieval, escalated (``conflict``);
2. topics naming **one role**: that role, with retrieval when any matched topic (``documents`` included) retrieves;
3. ``documents`` alone: the source ``controlled_documents`` with retrieval;
4. **nothing matched** (``unmatched``): retrieval over ``controlled_documents``, the cited-answer path, whose reply
   when no approved source answers names the document owner or the quality representative; a text with no word at
   all (``no_words``) goes to a human, escalated.

An urgent word or phrase (urgent, immediately, safety, injury, recall, "stop shipment", ...) makes the urgency
``urgent`` and the escalation ``human`` whatever the target. A negation is not read ("not urgent" is urgent): the
rules err towards a human, as section 7 asks ("default to retrieval/escalation when uncertain").
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

RULES = "route/1"
TARGET_KINDS = ("role", "source", "human")
ROLE_TARGETS = ("MA", "AUDITOR", "MD")
SOURCE_TARGETS = ("controlled_documents",)
HUMAN = "human"
RETRIEVAL = ("retrieval", "none")
URGENCY = ("routine", "urgent")
ESCALATION = ("none", "human")
CONFLICT, UNMATCHED, NO_WORDS, URGENT = "conflict", "unmatched", "no_words", "urgent"
WORD = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")


@dataclass(frozen=True)
class Topic:
    name: str
    target_kind: str                 # role | source
    target: str
    retrieval: bool
    words: frozenset[str]
    phrases: tuple[tuple[str, ...], ...] = ()


def _phrases(*texts: str) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(t.split()) for t in texts)


TOPICS = (
    Topic("documents", "source", "controlled_documents", True, frozenset({
        "procedure", "procedures", "sop", "sops", "instruction", "instructions", "document", "documents",
        "revision", "revisions", "form", "forms", "template", "templates", "specification", "specifications",
        "manual", "manuals", "checklist", "checklists"}),
        _phrases("how do i", "how do we", "where can i find", "where is the", "what does the")),
    Topic("complaint", "role", "MA", False, frozenset({
        "complaint", "complaints", "complain", "complained", "complaining", "damaged", "defective", "faulty",
        "broken", "delayed", "late", "dissatisfied", "unhappy"}),
        _phrases("not acceptable", "not satisfied")),
    Topic("capa", "role", "MA", True, frozenset({
        "capa", "capas", "nonconformity", "nonconformities", "nonconformance", "nonconformances", "non-conformity",
        "non-conformities", "non-conformance", "ncr", "ncrs"}),
        _phrases("corrective action", "corrective actions", "preventive action", "preventive actions", "root cause")),
    Topic("audit", "role", "AUDITOR", True, frozenset({
        "audit", "audits", "audited", "auditing", "auditor", "auditors", "finding", "findings"})),
    Topic("management", "role", "MD", True, frozenset(),
          _phrases("management review", "management reviews", "quality objective", "quality objectives")),
)
URGENT_WORDS = frozenset({"urgent", "urgently", "immediately", "emergency", "asap", "safety", "unsafe", "injury",
                          "injured", "recall", "hazard", "hazardous", "fire"})
URGENT_PHRASES = _phrases("right now", "stop shipment", "stop the line")


@dataclass(frozen=True)
class Route:
    target_kind: str                 # role | source | human
    target: str                      # a role code, a source, or "human"
    retrieval: str                   # retrieval | none
    urgency: str                     # routine | urgent
    escalation: str                  # none | human
    matched: tuple[str, ...]         # the topics matched, or ("unmatched",), ("no_words",); plus "urgent"
    rules: str = RULES

    def __post_init__(self):
        assert self.target_kind in TARGET_KINDS, self.target_kind
        assert self.target in {"role": ROLE_TARGETS, "source": SOURCE_TARGETS, "human": (HUMAN,)}[self.target_kind]
        assert self.retrieval in RETRIEVAL and self.urgency in URGENCY and self.escalation in ESCALATION
        assert self.target_kind != HUMAN or (self.retrieval, self.escalation) == ("none", "human")
        assert self.urgency == "routine" or self.escalation == "human"

    def body(self) -> dict:
        return {"target_kind": self.target_kind, "target": self.target, "retrieval": self.retrieval,
                "urgency": self.urgency, "escalation": self.escalation, "matched": list(self.matched),
                "rules": self.rules}


def words(text: str) -> tuple[str, ...]:
    return tuple(WORD.findall(unicodedata.normalize("NFKC", text).casefold()))


def _has_phrase(ws: tuple[str, ...], phrases: tuple[tuple[str, ...], ...]) -> bool:
    return any(ws[i:i + len(p)] == p for p in phrases for i in range(len(ws) - len(p) + 1))


def matches(topic: Topic, ws: tuple[str, ...]) -> bool:
    return any(w in topic.words for w in ws) or _has_phrase(ws, topic.phrases)


def urgent(ws: tuple[str, ...]) -> bool:
    return any(w in URGENT_WORDS for w in ws) or _has_phrase(ws, URGENT_PHRASES)


def route(text: str) -> Route:
    """The typed route of ``text`` under ``route/1``."""
    ws = words(text)
    hit = [t for t in TOPICS if matches(t, ws)]
    is_urgent = urgent(ws)
    urgency, escalation = ("urgent", "human") if is_urgent else ("routine", "none")
    tail = (URGENT,) if is_urgent else ()
    roles = sorted({t.target for t in hit if t.target_kind == "role"}, key=ROLE_TARGETS.index)
    names = tuple(t.name for t in hit)
    if not ws:
        return Route("human", HUMAN, "none", urgency, "human", (NO_WORDS,) + tail)
    if len(roles) > 1:
        return Route("human", HUMAN, "none", urgency, "human", (CONFLICT,) + names + tail)
    retrieval = "retrieval" if any(t.retrieval for t in hit) else "none"
    if roles:
        return Route("role", roles[0], retrieval, urgency, escalation, names + tail)
    if hit:
        return Route("source", "controlled_documents", retrieval, urgency, escalation, names + tail)
    return Route("source", "controlled_documents", "retrieval", urgency, escalation, (UNMATCHED,) + tail)
