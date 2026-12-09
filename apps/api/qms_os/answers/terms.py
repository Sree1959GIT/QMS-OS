"""Question terms and sentence units for the extractive answer service (ADR 0009 (d); R-89; tuned in MVP-2 slice 4,
R-99).

- **Tokens** are the ``simple`` normalisation the retrieval adapters use: lower-cased word tokens, no stemming
  (``retrieval/adapters.terms``).
- **Content terms** are the question's tokens without the stop words below (a fixed list held in the repository),
  in order, without repeats.
- **Folding** (slice 4 tuning, R-99) is used for *scoring* only, never for retrieval: a short fixed list of English
  inflection endings is removed from both question and sentence tokens, so "reviewed" scores against "review" and
  "commits" against "commit". It is deterministic and not a stemmer for any other purpose.
- **Sentence units** follow ADR 0009 (d): a boundary is a ``.``, ``?``, ``!`` or line break *followed by
  whitespace*. A DOCX paragraph or table cell is one line with no blank line after it, so the cells of one table stay
  in one unit (G10, G17). The heading line that opens a chunk is never a sentence.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..retrieval.adapters import terms

STOP_WORDS = frozenset("""
a an the and or but if not no nor so than then
is are was were be been being am do does did done has have had having
how what which who whom whose when where why
may must can could should shall will would might
i you he she it we they me him her us them my your his its our their
this that these those there here
of to in on at by for with within from into onto after before about over under between per via as
any some all each every many much more most few
""".split())    # "own" stays a content term ("audit their own department")

ENDINGS = ("ies", "ing", "ed", "es", "s")


def fold(token: str) -> str:
    """Remove one inflection ending (scoring only; R-99): ``ies``->``y``; ``ing`` and ``ed`` when at least four
    characters stay; ``es`` after s, x, z, ch or sh; a final ``s`` (not ``ss``) when at least three characters stay."""
    t = token
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("ing") and len(t) - 3 >= 4:
        return t[:-3]
    if t.endswith("ed") and len(t) - 2 >= 4:
        return t[:-2]
    if t.endswith("es") and len(t) > 4 and t[:-2].endswith(("s", "x", "z", "ch", "sh")):
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss") and len(t) - 1 >= 3:
        return t[:-1]
    return t


def _unique(items) -> list[str]:
    seen: dict[str, None] = {}
    for i in items:
        seen.setdefault(i, None)
    return list(seen)


def content_tokens(question: str) -> list[str]:
    """The question's tokens without stop words, in order, without repeats (unfolded)."""
    return _unique(t for t in terms(question) if t not in STOP_WORDS)


def content_terms(question: str) -> list[str]:
    """The folded content terms the selection scores against."""
    return _unique(fold(t) for t in content_tokens(question))


def folded(text: str) -> set[str]:
    return {fold(t) for t in terms(text)}


def retrieval_query(question: str) -> str:
    """The text sent to the adapter: the content tokens and their folded forms joined by ``or``, which
    ``websearch_to_tsquery`` reads as alternatives (the ``reference`` adapter reads it the same way). Only ``\\w+``
    tokens are sent, so no other ``websearch_to_tsquery`` operator can occur."""
    tokens = content_tokens(question)
    return " or ".join(_unique([*tokens, *(fold(t) for t in tokens)]))


@dataclass(frozen=True)
class Sentence:
    start: int          # offsets in the chunk text, half-open
    end: int
    text: str


def heading_line_end(chunk_text: str, section: str | None) -> int:
    """The offset just after the heading line that opens the chunk, or 0 when the chunk does not open with its
    section's heading (a continuation chunk)."""
    if not section:
        return 0
    first, _, _ = chunk_text.partition("\n")
    return len(first) if first.lstrip("#").strip() == section.strip() else 0


def sentences(chunk_text: str, section: str | None) -> list[Sentence]:
    """Sentence units of a chunk, heading line excluded, each trimmed of surrounding whitespace."""
    begin = heading_line_end(chunk_text, section)
    out: list[Sentence] = []
    start = begin
    n = len(chunk_text)
    for i in range(begin, n):
        if chunk_text[i] in ".?!\n" and i + 1 < n and chunk_text[i + 1].isspace():
            out.append(_trimmed(chunk_text, start, i + 1))
            start = i + 1
    out.append(_trimmed(chunk_text, start, n))
    return [x for x in out if x.text]


def _trimmed(text: str, start: int, end: int) -> Sentence:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return Sentence(start, end, text[start:end])
