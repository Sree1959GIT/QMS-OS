"""Clarification of a voice transcript before the speaker confirms it (MVP-3 slice 2; ADR 0010 (d); R-108 A, R-116).

Specification section 8: ambiguous names, dates, amounts and approval words in a transcript trigger a clarification
request. Rules ``clarify/1`` (deterministic; no model), word by word over the transcript as recognised:

- **number**: digits (``15``, ``1,200``), number words (``fifteen``, ``twenty-four``, as ``consistency.py`` reads
  them) and ordinal words (``first`` to ``twelfth``);
- **date**: an ISO date, a month or weekday name, or ``today``, ``tomorrow``, ``yesterday``;
- **amount**: a currency sign or word, ``percent`` or ``%``;
- **name**: a capitalised word that does not begin a sentence (consecutive ones are one name, ``Project Alder``),
  and a single capital letter such as a revision label (``C``);
- **approval**: a word of approval, release, signature, authorisation or rejection (``approve``, ``sign``,
  ``release``, ...): a voice message can never approve, release or sign anything (R-108), so the question says so;
- **low_confidence**: a word the recogniser gave a confidence below 0.80 (provisional, R-116).

Each word or name gives at most one item, with every kind that applies. The rules err towards asking: a word they
cannot classify is not an item, but anything that looks like one of the kinds is asked about. Confirming a transcript
needs the speaker to acknowledge every item by id (``transcripts.confirm``); correcting it needs none, because the
corrected text is the speaker's own."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .consistency import ISO_DATE, MONTHS, NUMBER, NUMBER_WORD

RULES = "clarify/1"
APPROVAL_NOTICE = ("A voice message cannot approve, release or sign anything, confirmed or not. An approval needs "
                   "the approval screen with step-up.")
LOW_CONFIDENCE = 0.80                          # provisional (R-116); the simulated recogniser's are fixture values
KINDS = ("approval", "number", "date", "amount", "name", "low_confidence")
ORDINALS = frozenset({"first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
                      "eleventh", "twelfth"})
WEEKDAYS = frozenset({"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})
RELATIVE_DAYS = frozenset({"today", "tomorrow", "yesterday", "tonight"})
CURRENCY_WORDS = frozenset({"dollar", "dollars", "euro", "euros", "pound", "pounds", "rupee", "rupees", "yen",
                            "franc", "francs", "cent", "cents", "percent", "pence"})
CURRENCY_SIGNS = frozenset("$€£¥₹%")
APPROVAL_WORDS = frozenset({
    "approve", "approves", "approved", "approving", "approval", "approvals",
    "authorise", "authorises", "authorised", "authorising", "authorisation",
    "authorize", "authorizes", "authorized", "authorizing", "authorization",
    "sign", "signs", "signed", "signing", "signoff", "sign-off", "countersign", "countersigned",
    "release", "releases", "released", "releasing",
    "reject", "rejects", "rejected", "rejecting",
    "accept", "accepts", "accepted", "accepting",
    "endorse", "endorses", "endorsed", "ratify", "ratifies", "ratified", "baseline", "baselined", "publish",
    "published"})
SENTENCE_END = re.compile(r"[.?!]$")
EDGE_PUNCT = "\"'()[]{}.,;:?!"
QUESTIONS = {
    "approval": 'You said "{w}". A voice message cannot approve, release or sign anything; an approval needs the '
                "approval screen with step-up. Is \"{w}\" what you said?",
    "number": 'Did you say the number "{w}"?',
    "date": 'Did you say the date "{w}"?',
    "amount": 'Did you say the amount "{w}"?',
    "name": 'Did you say the name "{w}"?',
    "low_confidence": 'The word "{w}" was not heard clearly. Did you say "{w}"?',
}


@dataclass(frozen=True)
class Item:
    item_id: str
    kinds: tuple[str, ...]
    text: str
    word_index: int

    def question(self) -> str:
        return QUESTIONS[self.kinds[0]].format(w=self.text)

    def body(self) -> dict:
        return {"id": self.item_id, "kinds": list(self.kinds), "text": self.text, "word_index": self.word_index,
                "question": self.question()}


def _kinds(word: str, bare: str, confidence: float | None, sentence_start: bool) -> list[str]:
    low = bare.lower()
    kinds: list[str] = []
    if low in APPROVAL_WORDS:
        kinds.append("approval")
    if (NUMBER.search(bare) or (NUMBER_WORD.fullmatch(bare) is not None) or low in ORDINALS) \
            and not ISO_DATE.fullmatch(bare):
        kinds.append("number")
    if ISO_DATE.fullmatch(bare) or low in MONTHS or low in WEEKDAYS or low in RELATIVE_DAYS:
        kinds.append("date")
    if low in CURRENCY_WORDS or any(c in CURRENCY_SIGNS for c in word):
        kinds.append("amount")
    if confidence is not None and confidence < LOW_CONFIDENCE:
        kinds.append("low_confidence")
    if not sentence_start and bare[:1].isupper() and bare != "I" and "date" not in kinds:
        kinds.append("name")
    return [k for k in KINDS if k in kinds]


def items(text: str, confidences: Sequence[dict] | None = None) -> list[Item]:
    """The clarification items of ``text``; ``confidences`` as the transcript stores them (``word``,
    ``confidence``), aligned word by word with ``text.split()`` (ignored when they do not align)."""
    words = text.split()
    conf: list[float | None] = [None] * len(words)
    if confidences and len(confidences) == len(words) and all(
            c.get("word") == w for c, w in zip(confidences, words, strict=True)):
        conf = [float(c["confidence"]) for c in confidences]
    found: list[tuple[list[str], str, int]] = []
    sentence_start = True
    for i, word in enumerate(words):
        bare = word.strip(EDGE_PUNCT)
        kinds = _kinds(word, bare, conf[i], sentence_start) if bare else []
        prev = found[-1] if found else None
        if (kinds == ["name"] and prev is not None and prev[0] == ["name"] and prev[2] + len(prev[1].split()) == i
                and not SENTENCE_END.search(words[i - 1])):
            found[-1] = (prev[0], f"{prev[1]} {bare}", prev[2])        # "Project Alder" is one name
        elif kinds:
            found.append((kinds, bare, i))
        sentence_start = bool(SENTENCE_END.search(word))
    return [Item(f"c{n}", tuple(k), t, i) for n, (k, t, i) in enumerate(found, start=1)]


def request(text: str, confidences: Sequence[dict] | None = None) -> dict:
    """The clarification request shown with an unverified transcript."""
    found = items(text, confidences)
    return {"rules": RULES, "required": bool(found), "items": [it.body() for it in found]}


def has_approval_words(text: str) -> bool:
    return any(w.strip(EDGE_PUNCT).lower() in APPROVAL_WORDS for w in text.split())
