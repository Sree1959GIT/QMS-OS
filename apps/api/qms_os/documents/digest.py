"""Digests of a document revision and of an obsoletion proposal (ADR 0009 (b); R-86, reusing R-59).

The digest is the SHA-256 (lower-case hex) of the canonical JSON used for workflow versions
(``qms_os.workflow.digest``): sorted keys, no spaces, UTF-8, NFC-normalised strings. Dates are ISO strings; a missing
expiry date is ``null``. The same content always gives the same digest; any change to a covered field gives another.
"""
from __future__ import annotations

import hashlib
from datetime import date

from ..workflow.digest import _normalise, dumps

REVISION_SCHEMA = "document_revision/1"
OBSOLETION_SCHEMA = "document_obsoletion/1"


def _sha(content: dict) -> str:
    return hashlib.sha256(dumps(_normalise(content)).encode("utf-8")).hexdigest()


def revision_digest(*, doc_ref: str, title: str, revision_label: str, effective_date: date,
                    expiry_date: date | None, classification: str, evidence_sha256: str) -> str:
    return _sha({"schema": REVISION_SCHEMA, "doc_ref": doc_ref, "title": title, "revision_label": revision_label,
                 "effective_date": effective_date.isoformat(),
                 "expiry_date": expiry_date.isoformat() if expiry_date else None,
                 "classification": classification, "evidence_sha256": evidence_sha256})


def obsoletion_digest(*, doc_ref: str, revision_label: str, revision_digest: str, reason: str) -> str:
    return _sha({"schema": OBSOLETION_SCHEMA, "doc_ref": doc_ref, "revision_label": revision_label,
                 "revision_digest": revision_digest, "reason": reason})
