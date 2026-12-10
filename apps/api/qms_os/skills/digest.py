"""Canonical manifests and digests of skill versions and role profiles (ADR 0009 (f); R-92, R-101; reusing R-59).

The digest is the SHA-256 (lower-case hex) of the canonical JSON used for workflow versions
(``qms_os.workflow.digest``): sorted keys, no spaces, UTF-8, NFC-normalised strings, integers only. A skill version's
``manifest_json`` is exactly ``dumps`` of its normalised manifest, so the stored text can be re-digested at any time.
"""
from __future__ import annotations

import hashlib
import json

from ..workflow.digest import _normalise, dumps

SKILL_SCHEMA = "skill_version/1"
PROFILE_SCHEMA = "agent_role_profile/1"
MANIFEST_FIELDS = ("purpose", "triggers", "process_owner", "source_document", "source_revision",
                   "prohibited_actions", "approval_points", "tests", "allowed_data_class", "review_due")


def manifest_text(manifest: dict) -> str:
    assert tuple(sorted(manifest)) == tuple(sorted(MANIFEST_FIELDS)), sorted(manifest)
    return dumps(_normalise(manifest))


def skill_digest(*, skill_key: str, version_no: int, manifest_json: str) -> str:
    content = {"schema": SKILL_SCHEMA, "skill_key": skill_key, "version_no": version_no,
               "manifest": json.loads(manifest_json)}
    return hashlib.sha256(dumps(_normalise(content)).encode("utf-8")).hexdigest()


def profile_digest(*, profile_key: str, version_no: int, purpose: str, max_classification: str,
                   skill_versions: list[dict]) -> str:
    skills = sorted(skill_versions, key=lambda v: (v["skill_key"], v["version_no"]))
    content = {"schema": PROFILE_SCHEMA, "profile_key": profile_key, "version_no": version_no, "purpose": purpose,
               "max_classification": max_classification, "skill_versions": skills}
    return hashlib.sha256(dumps(_normalise(content)).encode("utf-8")).hexdigest()
