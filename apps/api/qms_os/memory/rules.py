"""The excluded classes of memory (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148): rules ``memory-rules/1``.

Specification section 6: retain selected verified preferences, lessons and references, "not raw all-mail, privileged
legal, candidate CV, credentials or uncertain voice transcripts". These rules read the text of an item about to be
written, as given (before its shape is checked), and give the first class it falls in, or ``None``. They are
deterministic word and pattern rules, not an understanding of the text: what they do not match is not caught (a limit
recorded in R-148), and they err towards refusing. An uncertain voice transcript is refused by its source
(``service.py``), not by its words; a mail original can never be a source.

The text is read after Unicode NFKC and case folding. Classes, in the order checked:
- ``raw_mail``: two or more RFC 5322 header lines (``From:``, ``To:``, ``Subject:``, ``Message-ID:`` and the like, at
  the start of a line), a quoted line (``>`` first, as ``quote/1``) or an ``-----Original Message-----`` line;
- ``credential``: a private key block, an ``otpauth://`` link, a word such as ``password``, ``passcode``, ``api key``,
  ``secret`` or ``token`` followed by ``:`` or ``=``, a bearer token, or a run of 32 or more letters and digits with no
  space (key-shaped; a SHA-256 belongs in a source, not in the text);
- ``privileged_legal``: fixed phrases such as "attorney-client", "legally privileged", "without prejudice";
- ``candidate_cv``: fixed phrases such as "curriculum vitae", "résumé", "job applicant".

This module imports nothing from QMS OS.
"""
from __future__ import annotations

import re
import unicodedata

RULES = "memory-rules/1"
CLASSES = ("raw_mail", "credential", "privileged_legal", "candidate_cv")

_HEADER = re.compile(r"^(from|to|cc|bcc|subject|date|message-id|in-reply-to|references|received|return-path|"
                     r"reply-to|mime-version|content-type|content-transfer-encoding)[ \t]*:", re.MULTILINE)
_QUOTED = re.compile(r"^[ \t]*>", re.MULTILINE)
_ORIGINAL = re.compile(r"^[ \t]*-{2,}[ \t]*original message[ \t]*-{2,}", re.MULTILINE)
_CREDENTIAL = (
    re.compile(r"-----begin [a-z0-9 ]*private key-----"),
    re.compile(r"otpauth://"),
    re.compile(r"\b(password|passwd|passcode|passphrase|pwd|pin|api[ _-]?key|secret|token|access[ _-]?key|"
               r"client[ _-]?secret|private[ _-]?key|credentials?)\b[ \t]*(?:is[ \t]*)?[:=]"),
    re.compile(r"\bbearer[ \t]+[a-z0-9._~+/=-]{16,}"),
    re.compile(r"[a-z0-9_+/=-]{32,}"),
)
_PHRASES = {
    "privileged_legal": ("attorney-client", "attorney client", "legally privileged", "legal privilege",
                         "privileged and confidential", "without prejudice", "litigation hold"),
    "candidate_cv": ("curriculum vitae", "résumé", "resume of", "candidate cv", "applicant cv", "job applicant",
                     "candidate's cv", "cover letter"),
}


def fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def excluded_class(text: str) -> str | None:
    """The first excluded class ``text`` falls in, or ``None``."""
    t = fold(text)
    if len({m.group(1) for m in _HEADER.finditer(t)}) >= 2 or _QUOTED.search(t) or _ORIGINAL.search(t):
        return "raw_mail"
    if any(p.search(t) for p in _CREDENTIAL):
        return "credential"
    for name in ("privileged_legal", "candidate_cv"):
        if any(phrase in t for phrase in _PHRASES[name]):
            return name
    return None
