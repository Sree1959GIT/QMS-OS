"""The evidence-store adapter interface (R-34) and the limits every adapter shares (R-50).

An adapter stores bytes under their SHA-256 and gives them back only after checking that hash again. The interface
has no delete, overwrite or update operation (R-52): an object, once stored, stays as it is. Which objects a person
may read is decided by ``services/access.py`` from the metadata in PostgreSQL, never by the adapter (R-51).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Protocol

HASH_RE = re.compile(r"[0-9a-f]{64}")
MAX_BYTES = 10 * 1024 * 1024                              # 10 MiB per object (R-50)
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OGG = "audio/ogg"
MAIL = "message/rfc822"
# R-50; DOCX added in MVP-2 slice 3 (R-94, a reviewed change to R-50), checked by qms_os.retrieval.parsers; OGG added
# in MVP-3 slice 1 for synthetic voice originals (R-107 A, R-115, a reviewed change to R-50): the bytes are stored
# opaque, only the container header is checked (no audio decoder), at most AUDIO_MAX_BYTES; MAIL added in MVP-4
# slice 1 for synthetic mail originals (R-126 A, R-141, a reviewed change to R-50): the whole message must pass
# qms_os.mail.parser and carry only .example addresses, at most MAIL_MAX_BYTES
MIME_TYPES = ("text/plain", "text/markdown", "application/json", "application/pdf", "image/png", DOCX, OGG, MAIL)
AUDIO_TYPES = (OGG,)
AUDIO_MAX_BYTES = 1024 * 1024                             # 1 MiB per voice original (R-115)
MAIL_MAX_BYTES = 1024 * 1024                              # 1 MiB per mail original, attachments included (R-141)


class StoreRefused(Exception):
    """The store cannot be used here: operational mode, a folder inside a Git work tree, a missing marker file, or
    content that is not declared synthetic (R-50, R-54)."""


class IntegrityFailure(Exception):
    """Stored bytes no longer match their SHA-256: the object is never served (R-53)."""


class ObjectMissing(Exception):
    """No stored bytes for this hash."""


class EvidenceStore(Protocol):
    integration_mode: str           # simulated | test | live (CLAUDE.md); the interim local store is ``test``

    def put(self, data: bytes) -> tuple[str, bool]:
        """Store ``data``; return (its SHA-256, whether it was newly written). Storing the same bytes again writes
        nothing. Never overwrites."""

    def read(self, sha256: str) -> bytes:
        """The bytes, after checking their SHA-256 (``IntegrityFailure`` if they differ, ``ObjectMissing`` if none)."""

    def verify(self, sha256: str) -> bool:
        """Whether stored bytes exist and match their SHA-256."""

    def iter_hashes(self) -> Iterator[str]:
        """Every stored object's hash, sorted (read-only)."""
