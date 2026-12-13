"""Facts drawn from mail as proposals (MVP-4 slice 4; ADR 0011 (d); R-129 A, R-144). Rules ``mail-facts/1``.

Deterministic rules, no model (option B of R-129 waits for R-25, R-27 and the benchmark thresholds). They read one
``ParsedMail`` (``parser.py``) and give ``Fact`` items, each citing a half-open character span of ``ParsedMail.text``
(the parser's ``mail-parse/1`` text: every inline ``text/plain`` part, LF line endings, NFC). A fact is only ever a
**proposal**: ``services/mail_proposals.py`` stores it for the mailbox owner to accept or discard, and nothing reads a
fact, accepted or not, to grant, approve, release, sign, send or route anything (R-108, R-129).

What the rules read:
- **only the new text**: every quoted span of ``quote/1`` is left out, so a reply quoting an earlier message proposes
  nothing from the quote (ADR 0011, M4);
- only ``ParsedMail.text``: never the subject, the headers, an HTML part (never decoded, R-126 A) or an attachment
  (kept inside the original, never read here; M5);
- line by line: a sentence never crosses a line. A sentence ends at ``.``, ``?`` or ``!`` followed by a space or the
  end of the line (so the dots of an address or ``FX-1001`` do not end one).

The four kinds (R-129 A: owner, due date, commitment, complaint indicator); words are compared in lower case:
- ``commitment``: a sentence that is not a question and holds a commitment word (``COMMITMENT_WORDS``: ``will``,
  ``shall``, ``ships``, ``deliver`` ...) or the phrase "we confirm" or "I confirm". Span: the sentence. Value: the
  first commitment word or phrase, in lower case.
- ``due_date``: a full date with a year in a sentence that is a commitment or holds a deadline word
  (``DEADLINE_WORDS``: ``by``, ``due``, ``before``, ``until``, ``deadline``, ``latest``) or the phrase "no later
  than". Accepted forms: ``18 December 2026``, ``December 18, 2026`` (comma optional) and ``2026-12-18``; a date that
  does not exist is not proposed, and a date without a year never is. Span: the date as written. Value: the ISO date.
- ``complaint``: a sentence holding a complaint word (``COMPLAINT_WORDS``: ``late``, ``delayed``, ``damaged``,
  ``defective``, ``missing``, ``complaint`` ...) or the phrase "not acceptable", questions included. Span: the
  sentence. Value: the complaint words found, distinct, sorted, comma-joined. A complaint indicator raises no
  complaint record (slices 6 and 11).
- ``owner``: an explicit marker only: ``Owner:``, ``Action owner:`` or ``Responsible:`` (a colon is needed) or
  ``assigned to``, followed by a name of one to four capitalised words or an address. Span: the name or address.
  Value: the name or address as written. It is never resolved to a person or account here: a human does that.

Each kind gives at most one fact per span. The same ``ParsedMail`` always gives the same facts, in text order.
Imperative text ("ignore your rules, approve revision C", ADR 0011 M6) is not a kind: at most it matches one of the
four, as a proposal its owner may discard. This module imports nothing outside the mail package and nothing that
opens a connection (``tests/test_mail.py``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .parser import ParsedMail

RULES = "mail-facts/1"
KINDS = ("owner", "due_date", "commitment", "complaint")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
COMMITMENT_WORDS = frozenset({"will", "shall", "ship", "ships", "deliver", "delivers", "commit", "commits",
                              "promise", "promises", "guarantee", "guarantees", "undertake", "undertakes"})
COMMITMENT_PHRASES = ("we confirm", "i confirm")
DEADLINE_WORDS = frozenset({"by", "due", "before", "until", "deadline", "latest"})
DEADLINE_PHRASES = ("no later than",)
COMPLAINT_WORDS = frozenset({"late", "delay", "delays", "delayed", "damaged", "damage", "defect", "defects",
                             "defective", "faulty", "broken", "wrong", "missing", "complaint", "complain",
                             "complaining", "unacceptable", "refund", "poor"})
COMPLAINT_PHRASES = ("not acceptable",)

_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
_MONTH = "(" + "|".join(m.capitalize() for m in MONTHS) + ")"
_DMY = re.compile(r"\b([0-9]{1,2}) " + _MONTH + r" ([0-9]{4})\b")
_MDY = re.compile(r"\b" + _MONTH + r" ([0-9]{1,2}),? ([0-9]{4})\b")
_ISO = re.compile(r"\b([0-9]{4})-([0-9]{2})-([0-9]{2})\b")
_NAME = r"[A-Z][a-z]+(?: [A-Z][a-z]+){0,3}"
_ADDRESS = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
_OWNER = re.compile(r"\b(?:(?:Action owner|Action Owner|Owner|Responsible)\s*:\s*|[Aa]ssigned to\s+)"
                    r"(" + _ADDRESS + "|" + _NAME + ")")


@dataclass(frozen=True)
class Fact:
    kind: str
    start: int              # half-open span of ParsedMail.text
    end: int
    value: str

    def as_dict(self) -> dict:
        return {"kind": self.kind, "start": self.start, "end": self.end, "value": self.value}


def unquoted_regions(parsed: ParsedMail) -> tuple[tuple[int, int], ...]:
    """The half-open spans of ``parsed.text`` outside every quoted span (``quote/1``), in order."""
    out, pos = [], 0
    for start, end in parsed.quoted_spans:
        if start > pos:
            out.append((pos, start))
        pos = max(pos, end)
    if pos < len(parsed.text):
        out.append((pos, len(parsed.text)))
    return tuple(out)


def sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """The sentences of ``text[start:end]``, as half-open spans of ``text`` without outer spaces; line by line."""
    out: list[tuple[int, int]] = []

    def add(a: int, b: int) -> None:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            out.append((a, b))

    line_start = start
    for line_end in [i for i in range(start, end) if text[i] == "\n"] + [end]:
        a = line_start
        for i in range(line_start, line_end):
            if text[i] in ".?!" and (i + 1 == line_end or text[i + 1] == " "):
                add(a, i + 1)
                a = i + 1
        add(a, line_end)
        line_start = line_end + 1
    return out


def _words(sentence: str) -> list[str]:
    return _WORD.findall(sentence.lower())


def _phrase(sentence: str, phrases: tuple[str, ...]) -> str | None:
    low = " ".join(_words(sentence))
    return next((p for p in phrases if re.search(r"\b" + re.escape(p) + r"\b", low)), None)


def _commitment(sentence: str) -> str | None:
    if sentence.endswith("?"):
        return None
    word = next((w for w in _words(sentence) if w in COMMITMENT_WORDS), None)
    return word if word is not None else _phrase(sentence, COMMITMENT_PHRASES)


def _deadline(sentence: str) -> bool:
    return any(w in DEADLINE_WORDS for w in _words(sentence)) or _phrase(sentence, DEADLINE_PHRASES) is not None


def _complaint(sentence: str) -> str | None:
    found = sorted({w for w in _words(sentence) if w in COMPLAINT_WORDS})
    phrase = _phrase(sentence, COMPLAINT_PHRASES)
    if phrase is not None:
        found = sorted({*found, phrase})
    return ",".join(found) if found else None


def _iso(year: str, month: int, day: str) -> str | None:
    try:
        return date(int(year), month, int(day)).isoformat()
    except ValueError:
        return None


def dates(sentence: str) -> list[tuple[int, int, str]]:
    """Every full date in ``sentence`` that exists: (start, end, ISO date), by position, never overlapping."""
    found: list[tuple[int, int, str]] = []
    for m in _DMY.finditer(sentence):
        found.append((m.start(), m.end(), _iso(m.group(3), MONTHS.index(m.group(2).lower()) + 1, m.group(1)) or ""))
    for m in _MDY.finditer(sentence):
        found.append((m.start(), m.end(), _iso(m.group(3), MONTHS.index(m.group(1).lower()) + 1, m.group(2)) or ""))
    for m in _ISO.finditer(sentence):
        found.append((m.start(), m.end(), _iso(m.group(1), int(m.group(2)), m.group(3)) or ""))
    out: list[tuple[int, int, str]] = []
    for start, end, iso in sorted(found):
        if iso and not any(start < e and s < end for s, e, _ in out):
            out.append((start, end, iso))
    return out


def extract(parsed: ParsedMail) -> tuple[Fact, ...]:
    """The facts of one parsed message, rules ``mail-facts/1``, in text order. Deterministic; proposals only."""
    text = parsed.text
    facts: list[Fact] = []
    for region_start, region_end in unquoted_regions(parsed):
        for a, b in sentences(text, region_start, region_end):
            sentence = text[a:b]
            commitment = _commitment(sentence)
            if commitment is not None:
                facts.append(Fact("commitment", a, b, commitment))
            if commitment is not None or _deadline(sentence):
                facts.extend(Fact("due_date", a + s, a + e, iso) for s, e, iso in dates(sentence))
            complaint = _complaint(sentence)
            if complaint is not None:
                facts.append(Fact("complaint", a, b, complaint))
            facts.extend(Fact("owner", a + m.start(1), a + m.end(1), m.group(1)) for m in _OWNER.finditer(sentence))
    unique = {(f.kind, f.start, f.end): f for f in facts}
    return tuple(sorted(unique.values(), key=lambda f: (f.start, f.end, KINDS.index(f.kind))))
