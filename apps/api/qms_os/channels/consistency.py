"""The spoken-summary consistency check (MVP-2 slice 6; ADR 0009 (e); R-91, R-100).

Run on every response before it is returned. It fails (and the response is ``held``) when the spoken summary:

- holds a number absent from the written response: digits (``45``, ``6.3``, ``1,200``) and number words (``two``,
  ``twenty-four``) are compared by value with the numbers of the written response, written either way;
- holds an ISO date (``2026-03-01``), or a month name next to a number (``1 March``, ``March 2026``), absent from
  the written response;
- names a revision (``revision B``, ``rev 2``) that the written response does not name as ``rev`` or ``revision``;
- calls a source ``approved`` or ``current`` when a cited revision is historical, superseded or obsolete.

The one count the spoken templates state, "<N> documents answer this:", is checked against the number of cited
documents instead of the written text (ADR 0009 (d) step 5's two-source template).

Specification section 12, release blocker "voice contradicts text". The check errs towards ``held``: a number word it
cannot read (``a dozen``) is not a number to it, but a compound it misreads is held, never released.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

ISO_DATE = re.compile(r"(?<![\w-])\d{4}-\d{2}-\d{2}(?![\w-])")
NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?![\w])")
REVISION = re.compile(r"\b(?:rev|revision)\.?\s+([^\s,.;:()\]]+)", re.I)
COUNT_PHRASE = re.compile(r"^\s*(\w+) documents answer this:", re.I)
NOT_CURRENT_WORDS = re.compile(r"\b(approved|current|currently)\b", re.I)
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
_MONTH = "(" + "|".join(m.capitalize() for m in MONTHS) + ")"
MONTH = re.compile(r"\b\d{1,2}\s+" + _MONTH + r"\b|\b" + _MONTH + r"\s+\d{1,4}\b")     # "1 March", "March 2026"
UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
         "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
        "ninety": 90}
SCALES = {"hundred": 100, "thousand": 1000}
NUMBER_WORD = re.compile(r"\b(" + "|".join([*TENS, *UNITS, *SCALES]) + r")(?:-(" + "|".join(UNITS) + r"))?\b", re.I)
NOT_CURRENT_STATUSES = ("superseded", "obsolete")
PROBLEMS = ("number", "date", "month", "revision_label", "count", "not_current")


def _value(token: str) -> str:
    """A digit token's value as text: thousands separators dropped (``1,200`` -> ``1200``), a decimal comma read as a
    point (``8,5`` -> ``8.5``)."""
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", token):
        return token.replace(",", "")
    token = token.replace(",", ".")
    return token if "." in token else (token.lstrip("0") or "0")


def _word_value(m: re.Match) -> str:
    head = m.group(1).lower()
    base = UNITS.get(head, TENS.get(head, SCALES.get(head, 0)))
    tail = m.group(2)
    return str(base + (UNITS[tail.lower()] if tail and head in TENS else 0))


def numbers(text: str) -> set[str]:
    """Every number in ``text`` by value (digits outside ISO dates, and number words)."""
    bare = ISO_DATE.sub(" ", text)
    return {_value(t) for t in NUMBER.findall(bare)} | {_word_value(m) for m in NUMBER_WORD.finditer(bare)}


def _written_numbers(text: str) -> set[str]:
    """The written side also counts the parts of its dates (``2026-03-01`` holds 2026, 3 and 1)."""
    parts = {_value(p) for d in ISO_DATE.findall(text) for p in d.split("-")}
    return numbers(text) | parts


def _months(text: str) -> set[str]:
    return {a or b for a, b in MONTH.findall(text)}


def _labels(text: str) -> set[str]:
    return {m.group(1) for m in REVISION.finditer(text)}


def problems(spoken: str, written: str, citations: Iterable[dict]) -> list[str]:
    """The failed rules (codes in ``PROBLEMS``), in order; empty when the spoken summary is consistent."""
    cites = list(citations)
    out: list[str] = []
    m = COUNT_PHRASE.match(spoken)
    if m:
        n_docs = len({c["document_id"] for c in cites})
        words = {k: str(v) for k, v in UNITS.items()}
        if words.get(m.group(1).lower(), m.group(1)) != str(n_docs):
            out.append("count")
        spoken = spoken[m.end():]
    if not set(ISO_DATE.findall(spoken)) <= set(ISO_DATE.findall(written)):
        out.append("date")
    if not _months(spoken) <= _months(written):
        out.append("month")
    if not _labels(spoken) <= _labels(written):
        out.append("revision_label")
    if not numbers(REVISION.sub(" ", spoken)) <= _written_numbers(written):
        out.append("number")
    if any(c.get("historical") or c.get("revision_status") in NOT_CURRENT_STATUSES for c in cites) \
            and NOT_CURRENT_WORDS.search(spoken):
        out.append("not_current")
    return out
