"""The text of a vault note and the delta of a hand-edited one (MVP-4 slice 9; R-133 A, R-149). Pure functions: no
database, file, clock or access decision here.

A note is a function of the QMS records alone and holds no time of export, so rendering it again gives identical
bytes (UTF-8, LF). Its front matter carries the ``derived`` label, the revision id, the SHA-256 of the original and of
the revision text, the classification, the status and the validity dates; every value is a JSON string, number or null
(valid YAML), so a title cannot break out of it.
"""
from __future__ import annotations

import difflib
import json
import unicodedata
from dataclasses import dataclass
from datetime import date

SCHEMA = "vault-note/1"
NOTICE = "Derived working note, not a QMS record: the approved original named by sha256 governs."
EDIT_MAX_BYTES = 1024 * 1024
DELTA_LIMIT = 20_000                                  # characters of one delta
BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


@dataclass(frozen=True)
class Delta:
    """A hand edit a human has approved."""
    proposal_id: int
    reviewer_id: int
    reviewed_on: date
    digest: str
    text: str


@dataclass(frozen=True)
class Note:
    revision_id: int
    doc_ref: str
    title: str
    revision_label: str
    status: str                                       # approved | superseded | obsolete
    effective_date: date | None
    expiry_date: date | None
    classification: str
    sha256: str                                       # of the original in the evidence store
    text_sha256: str
    text: str
    successor: tuple[int, date | None] | None = None  # (revision id, effective date), only if the agent may read it
    deltas: tuple[Delta, ...] = ()


class EditRefused(Exception):
    """A hand-edited file that cannot become a proposal; ``reason`` is a short code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _day(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _banner(n: Note) -> list[str]:
    if n.status == "approved":
        return []
    line = f"**{n.status.upper()}**: this revision is {n.status}"
    if n.successor is not None:
        rid, day = n.successor
        line += f" by revision id {rid}" + (f", effective {_day(day)}" if day is not None else "")
    return [f"> {line}.", ""]


def render(n: Note) -> bytes:
    front = {"schema": SCHEMA, "label": "derived", "notice": NOTICE, "integration_mode": "test", "synthetic": True,
             "revision_id": n.revision_id, "doc_ref": n.doc_ref, "title": n.title, "revision_label": n.revision_label,
             "status": n.status, "effective_date": _day(n.effective_date), "expiry_date": _day(n.expiry_date),
             "superseded_by_revision_id": n.successor[0] if n.successor is not None else None,
             "classification": n.classification, "sha256": n.sha256, "text_sha256": n.text_sha256}
    lines = ["---", *(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()), "---", "", *_banner(n),
             n.text.rstrip("\n"), ""]
    if n.deltas:
        lines += ["## Reviewed working notes (not part of the revision)", ""]
        for d in n.deltas:
            lines += [f"Proposal {d.proposal_id}, approved by person {d.reviewer_id} on {_day(d.reviewed_on)}, "
                      f"digest {d.digest}:", "", *(f"    {line}" for line in d.text.split("\n")), ""]
    return "\n".join(lines).encode("utf-8")


def delta(base: bytes, edited: bytes) -> str:
    """What the hand edit changed, as a unified diff without context or file names; empty when only line endings or a
    byte order mark differ."""
    if len(edited) > EDIT_MAX_BYTES:
        raise EditRefused("too_large")
    try:
        text = unicodedata.normalize("NFC", edited.decode("utf-8-sig")).replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise EditRefused("not_text") from None
    before = unicodedata.normalize("NFC", base.decode("utf-8")).split("\n")
    out = list(difflib.unified_diff(before, text.split("\n"), n=0, lineterm=""))[2:]
    result = "\n".join(out)
    if len(result) > DELTA_LIMIT:
        raise EditRefused("too_large")
    if any((unicodedata.category(ch) == "Cc" and ch not in "\n\t") or ch in BIDI_CONTROLS for ch in result):
        raise EditRefused("unsafe_text")              # the reviewer must see exactly what the digest covers
    return result


def added(delta_text: str) -> str:
    """The lines a delta adds, as written (what the excluded-class rules read)."""
    return "\n".join(line[1:] for line in delta_text.split("\n") if line.startswith("+"))
