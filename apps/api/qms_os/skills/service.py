"""The skill registry and Hermes role profiles as governed records (MVP-2 slice 7; ADR 0009 (f); R-92, R-101).
Synthetic fixtures only. Nothing here installs, loads or runs a skill, and nothing here is read by an access decision:
``services/access.py`` and ``retrieval/service.py`` never import this module or query its tables (tested by mutation
in ``tests/test_skills.py``). These records are separate from Claude Code project skills under ``.claude/skills/``.

**Skill versions** (R-92; the choices ADR 0009 (f) leaves open are R-101):

- *propose*: an author for the source document's department (R-57's author rule: ``MA`` or the department
  head; R-159) who can read the source revision. Every manifest field is required. The source revision must be
  ``approved`` (in effect or approved for a later date) and its document active; ``process_owner`` must be the
  source document's process owner (the owning department's active head until R-4 names owners). The digest is
  computed over the canonical manifest (``digest.py``).
- *review*: ``MA`` or the process owner, who is not the author, confirming the digest (fresh step-up at the route).
- *approve*: the manifest's process owner only, still the source document's process owner, not the author, with no
  delegation row and a fresh step-up, confirming the digest; it must equal the stored digest and a fresh
  recomputation from the stored manifest, and the source revision must still be ``approved``. Refusals roll back and
  record ``skill.version.approval_refused`` (``not_qualified``, ``self``, ``delegation``, ``digest_mismatch``,
  ``source_not_approved``). Approving retires the skill's earlier approved version (``superseded_by_version_id``).
- *flag*: when a source revision is superseded or made obsolete (``documents/service.py``), each proposed, reviewed or
  approved version citing it gets a ``skill_review_flags`` row and an audit event; the version is not changed.

**Role profiles** (R-101, R-159): proposed by ``MA`` or an active head of an active department, with a ceiling
and approved, unflagged skill versions whose ``allowed_data_class`` is at or below that ceiling; reviewed by ``MA``
or an org admin who is not the author;
approved by ``MA`` who is not the author, with no delegation row and a fresh step-up, confirming the digest (the listed
skill versions must still be approved and unflagged). **Attachment** (org admin, ``/api/v1/org``): an approved profile
to an active agent of another person, refused when the profile's ceiling is wider than the agent's (it can only
narrow; ``agent_access`` keeps using the agent's own ceiling). One active attachment per agent; detaching is final.

Reads: a skill version is read by whoever can read its source revision (``documents/service.py``); a role profile by
``MA``, org admins and department heads (R-159). Anything else is the same 404 as a missing record (R-44). The lists
(MVP-3 slice 7; R-112 A, R-122) apply each single read's own check to every row and leave the others out, with no count.
"""
from __future__ import annotations

import json
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth.permissions import holds_org_admin
from ..documents import service as D
from ..models import (
    AgentProfile,
    AgentProfileAttachment,
    AgentRoleProfile,
    AgentRoleProfileApproval,
    AgentRoleProfileSkill,
    Department,
    Document,
    DocumentRevision,
    Skill,
    SkillReviewFlag,
    SkillVersion,
    SkillVersionApproval,
    User,
)
from ..rules.findings import Role
from ..services import access as ACC
from ..services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation, ServiceError, log
from ..timeutil import utcnow
from .digest import manifest_text, profile_digest, skill_digest

SKILL_NOT_FOUND = "skill version not found"
PROFILE_NOT_FOUND = "role profile not found"
PROFILE_KEYS = ("quality", "project", "complaint_intake")           # complaint_intake: R-150
LIST_LIMIT = 20
ITEM_LIMIT = 200


class Conflict(ServiceError):
    status_code = 409


# ---------- validation ----------

def _text(value, name: str, limit: int) -> str:
    v = value.strip() if isinstance(value, str) else ""
    if not v or len(v) > limit:
        raise RuleViolation(f"{name} must be 1 to {limit} characters")
    return v


def _items(value, name: str) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= LIST_LIMIT:
        raise RuleViolation(f"{name} must be a list of 1 to {LIST_LIMIT} entries")
    return [_text(v, f"each entry of {name}", ITEM_LIMIT) for v in value]


def _tests(value) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= LIST_LIMIT:
        raise RuleViolation(f"tests must be a list of 1 to {LIST_LIMIT} entries")
    out = []
    for t in value:
        if not isinstance(t, dict) or set(t) != {"question", "expected"}:
            raise RuleViolation("each test must have exactly a question and an expected outcome")
        out.append({"question": _text(t["question"], "a test question", 500),
                    "expected": _text(t["expected"], "a test's expected outcome", 500)})
    return out


def _class(value, name: str) -> str:
    if value not in ACC.LEVELS:
        raise RuleViolation(f"{name} must be one of {', '.join(ACC.LEVELS)}")
    return value


def _level(c: str) -> int:
    return ACC.LEVELS.index(c)


def _no_delegation(s: Session, user: User) -> bool:
    return not D.has_delegation(s, user.id)


# ---------- skill versions: reads ----------

def _source(s: Session, v: SkillVersion) -> tuple[Document, DocumentRevision]:
    doc, r = s.get(Document, v.source_document_id), s.get(DocumentRevision, v.source_revision_id)
    assert doc is not None and r is not None
    return doc, r


def can_read_version(s: Session, user: User, v: SkillVersion) -> bool:
    doc, r = _source(s, v)
    return D.can_read_revision(s, user, ACC.effective_access(s, user), doc, r)


def require_version(s: Session, user: User, version_id: int) -> SkillVersion:
    v = s.get(SkillVersion, version_id)
    if v is None or not can_read_version(s, user, v):
        raise NotFound(SKILL_NOT_FOUND)
    return v


def readable_versions(s: Session, user: User) -> list[SkillVersion]:
    """The list read (MVP-3 slice 7; R-112 A, R-122): every skill version passing the single read's own check
    (``can_read_version``), by id; the others are left out, with no count (R-44)."""
    return [v for v in s.scalars(select(SkillVersion).order_by(SkillVersion.id)) if can_read_version(s, user, v)]


def flags_of(s: Session, v: SkillVersion) -> list[SkillReviewFlag]:
    return list(s.scalars(select(SkillReviewFlag).where(SkillReviewFlag.skill_version_id == v.id)
                          .order_by(SkillReviewFlag.id)))


def version_row(s: Session, v: SkillVersion) -> dict:
    skill = s.get(Skill, v.skill_id)
    assert skill is not None
    a = s.scalar(select(SkillVersionApproval).where(SkillVersionApproval.skill_version_id == v.id))
    return {"id": v.id, "skill_id": skill.id, "skill_key": skill.skill_key, "title": skill.title,
            "version_no": v.version_no, "status": v.status, "manifest": json.loads(v.manifest_json),
            "digest": v.digest, "created_by_id": v.created_by_id, "created_at": v.created_at,
            "reviewed_by_id": v.reviewed_by_id, "reviewed_at": v.reviewed_at,
            "approved_by_id": a.approver_id if a else None, "approved_at": a.approved_at if a else None,
            "retired_at": v.retired_at, "superseded_by_version_id": v.superseded_by_version_id,
            "review_flags": [{"reason": f.reason, "source_revision_id": f.source_revision_id,
                              "flagged_at": f.flagged_at} for f in flags_of(s, v)]}


# ---------- skill versions: propose, review, approve ----------

def _manifest(s: Session, actor: User, body: dict, today: date) -> tuple[dict, Document, DocumentRevision, User]:
    missing = [f for f in ("purpose", "triggers", "process_owner_id", "source_revision_id", "prohibited_actions",
                           "approval_points", "tests", "allowed_data_class", "review_due") if body.get(f) is None]
    if missing:
        raise RuleViolation(f"every manifest field is required; missing: {', '.join(missing)}")
    rid = body["source_revision_id"]
    r = s.get(DocumentRevision, rid) if isinstance(rid, int) else None
    doc = s.get(Document, r.document_id) if r is not None else None
    if r is None or doc is None or not D.can_read_revision(s, actor, ACC.effective_access(s, actor), doc, r):
        raise RuleViolation("source_revision_id must name a document revision you can read")
    if r.status != "approved" or doc.status != "active" or r.submitted_digest is None:
        raise RuleViolation("the source revision must be an approved revision of an active document")
    owner_id = body["process_owner_id"]
    owner = s.get(User, owner_id) if isinstance(owner_id, int) else None
    if owner is None or not D.is_process_owner(s, owner, doc):
        raise RuleViolation("process_owner_id must name the source document's process owner (the owning "
                            "department's active head)")
    due = body["review_due"]
    if not isinstance(due, date) or due <= today:
        raise RuleViolation("review_due must be a date after today")
    manifest = {
        "purpose": _text(body["purpose"], "purpose", 1000),
        "triggers": _items(body["triggers"], "triggers"),
        "process_owner": {"person_id": owner.id},
        "source_document": {"document_id": doc.id, "doc_ref": doc.doc_ref},
        "source_revision": {"revision_id": r.id, "revision_label": r.revision_label, "digest": r.submitted_digest},
        "prohibited_actions": _items(body["prohibited_actions"], "prohibited_actions"),
        "approval_points": _items(body["approval_points"], "approval_points"),
        "tests": _tests(body["tests"]),
        "allowed_data_class": _class(body["allowed_data_class"], "allowed_data_class"),
        "review_due": due.isoformat(),
    }
    return manifest, doc, r, owner


def propose_version(s: Session, actor: User, *, skill_key, title, today: date, **body) -> SkillVersion:
    key = _text(skill_key, "skill_key", 64)
    manifest, doc, r, owner = _manifest(s, actor, body, today)
    if not D.is_author(s, actor, doc):
        raise Forbidden("requires an author for the source document's department: the quality "
                        "representative (MA) or the head of the owning department")
    skill = s.scalar(select(Skill).where(Skill.skill_key == key).with_for_update())
    if skill is None:
        skill = Skill(skill_key=key, title=_text(title, "title", 200), created_by_id=actor.id)
        s.add(skill)
        s.flush()
        log(s, actor, "skill.created", "skill", skill.id)
    elif title is not None and _text(title, "title", 200) != skill.title:
        raise Conflict("the skill already exists with another title; a skill's title does not change")
    version_no = (s.scalar(select(func.max(SkillVersion.version_no)).where(SkillVersion.skill_id == skill.id))
                  or 0) + 1
    text = manifest_text(manifest)
    v = SkillVersion(skill_id=skill.id, version_no=version_no, status="proposed", manifest_json=text,
                     process_owner_id=owner.id, source_document_id=doc.id, source_revision_id=r.id,
                     allowed_data_class=manifest["allowed_data_class"], review_due=body["review_due"],
                     digest=skill_digest(skill_key=skill.skill_key, version_no=version_no, manifest_json=text),
                     created_by_id=actor.id)
    s.add(v)
    s.flush()
    log(s, actor, "skill.version.proposed", "skill_version", v.id, skill_id=skill.id, version_no=version_no,
        digest=v.digest, source_revision_id=r.id)
    return v


def _locked_version(s: Session, version_id: int) -> SkillVersion:
    v = s.get(SkillVersion, version_id, with_for_update=True, populate_existing=True)
    if v is None:
        raise NotFound(SKILL_NOT_FOUND)
    return v


def _digest_now(s: Session, v: SkillVersion) -> str:
    skill = s.get(Skill, v.skill_id)
    assert skill is not None
    manifest = json.loads(v.manifest_json)
    columns_agree = (manifest["process_owner"]["person_id"] == v.process_owner_id
                     and manifest["source_document"]["document_id"] == v.source_document_id
                     and manifest["source_revision"]["revision_id"] == v.source_revision_id
                     and manifest["allowed_data_class"] == v.allowed_data_class
                     and manifest["review_due"] == v.review_due.isoformat()
                     and manifest_text(manifest) == v.manifest_json)
    if not columns_agree:
        return ""                                               # never equal to a stored digest
    return skill_digest(skill_key=skill.skill_key, version_no=v.version_no, manifest_json=v.manifest_json)


def _refuse_skill(status: int, message: str, actor: User, v: SkillVersion, reason: str,
                  action: str = "skill.version.approval_refused") -> AuditedRefusal:
    return AuditedRefusal(status, message, actor=actor, action=action, entity="skill_version", entity_id=v.id,
                          reason=reason, public_reason=True)


def review_version(s: Session, actor: User, version_id: int, *, digest: str) -> SkillVersion:
    v = _locked_version(s, version_id)
    if v.status != "proposed":
        raise Conflict("only a proposed skill version can be reviewed")
    doc, _ = _source(s, v)
    if not D.is_qualified_approver(s, actor, doc):
        raise _refuse_skill(403, "only the quality representative (MA) or the process owner may review a skill "
                                 "version", actor, v, "not_qualified", "skill.version.review_refused")
    if actor.id == v.created_by_id:
        raise _refuse_skill(403, "the author of a skill version cannot review it", actor, v, "self",
                            "skill.version.review_refused")
    if digest != v.digest or _digest_now(s, v) != v.digest:
        raise _refuse_skill(409, "the digest does not match the proposed skill version", actor, v,
                            "digest_mismatch", "skill.version.review_refused")
    v.status, v.reviewed_by_id, v.reviewed_at = "reviewed", actor.id, utcnow()
    log(s, actor, "skill.version.reviewed", "skill_version", v.id, digest=v.digest)
    return v


def approve_version(s: Session, actor: User, version_id: int, *, digest: str) -> SkillVersion:
    v = _locked_version(s, version_id)
    if v.status != "reviewed":
        raise Conflict("only a reviewed skill version can be approved")
    doc, r = _source(s, v)
    if actor.id != v.process_owner_id or not D.is_process_owner(s, actor, doc):
        raise _refuse_skill(403, "only the skill's process owner may approve it", actor, v, "not_qualified")
    if actor.id == v.created_by_id:
        raise _refuse_skill(403, "self-approval is refused: you proposed this skill version", actor, v, "self")
    if not _no_delegation(s, actor):
        raise _refuse_skill(403, "a person with a delegation cannot approve in MVP-2", actor, v, "delegation")
    if digest != v.digest or _digest_now(s, v) != v.digest:
        raise _refuse_skill(409, "the digest does not match the reviewed skill version; review it and confirm its "
                                 "digest", actor, v, "digest_mismatch")
    if r.status != "approved" or doc.status != "active":
        raise _refuse_skill(409, "the source revision is no longer approved; propose a new version from the "
                                 "current revision", actor, v, "source_not_approved")
    previous = s.scalar(select(SkillVersion).where(SkillVersion.skill_id == v.skill_id,
                                                   SkillVersion.status == "approved").with_for_update())
    s.add(SkillVersionApproval(skill_version_id=v.id, digest=v.digest, approver_id=actor.id))
    v.status = "approved"
    s.flush()                                                   # the new version is approved before the old retires
    if previous is not None:
        previous.status, previous.retired_at, previous.superseded_by_version_id = "retired", utcnow(), v.id
        log(s, actor, "skill.version.retired", "skill_version", previous.id, superseded_by_version_id=v.id)
    log(s, actor, "skill.version.approved", "skill_version", v.id, digest=v.digest)
    return v


def flag_source_revision(s: Session, actor: User | None, revision_id: int, reason: str) -> list[int]:
    """Flag every proposed, reviewed or approved skill version whose source is ``revision_id`` (now superseded or
    obsolete). The versions are not changed. Called by ``documents/service.py`` in the same transaction."""
    assert reason in ("source_superseded", "source_obsolete")
    flagged = []
    for v in s.scalars(select(SkillVersion).where(SkillVersion.source_revision_id == revision_id,
                                                  SkillVersion.status.in_(("proposed", "reviewed", "approved")))
                       .order_by(SkillVersion.id)):
        if s.scalar(select(SkillReviewFlag.id).where(SkillReviewFlag.skill_version_id == v.id,
                                                     SkillReviewFlag.source_revision_id == revision_id,
                                                     SkillReviewFlag.reason == reason)) is not None:
            continue
        s.add(SkillReviewFlag(skill_version_id=v.id, source_revision_id=revision_id, reason=reason))
        log(s, actor, "skill.version.review_flagged", "skill_version", v.id, source_revision_id=revision_id,
            reason=reason)
        flagged.append(v.id)
    s.flush()
    return flagged


# ---------- role profiles ----------

def _heads_a_department(s: Session, user: User) -> bool:
    return s.scalar(select(Department.id).where(Department.head_user_id == user.id, Department.active.is_(True))
                    .limit(1)) is not None


def _profile_writer(s: Session, user: User) -> bool:
    """R-159: org admin permission alone writes no profile. A head writes and reads one; only ``MA`` approves."""
    return user.active and (user.role == Role.MA.value or _heads_a_department(s, user))


def _profile_reviewer(s: Session, user: User) -> bool:
    return user.active and (user.role == Role.MA.value or holds_org_admin(s, user.id))


def can_read_profile(s: Session, user: User, p: AgentRoleProfile) -> bool:
    return _profile_reviewer(s, user) or _profile_writer(s, user)


def require_profile(s: Session, user: User, profile_id: int) -> AgentRoleProfile:
    p = s.get(AgentRoleProfile, profile_id)
    if p is None or not can_read_profile(s, user, p):
        raise NotFound(PROFILE_NOT_FOUND)
    return p


def readable_profiles(s: Session, user: User) -> list[AgentRoleProfile]:
    """The list read (MVP-3 slice 7; R-112 A, R-122): every role profile passing the single read's own check
    (``can_read_profile``), by id; for anyone but ``MA``, org admins and department heads an empty list,
    not a refusal (R-44)."""
    return [p for p in s.scalars(select(AgentRoleProfile).order_by(AgentRoleProfile.id))
            if can_read_profile(s, user, p)]


def profile_skill_versions(s: Session, p: AgentRoleProfile) -> list[SkillVersion]:
    return list(s.scalars(select(SkillVersion).join(AgentRoleProfileSkill,
                                                    AgentRoleProfileSkill.skill_version_id == SkillVersion.id)
                          .where(AgentRoleProfileSkill.role_profile_id == p.id).order_by(SkillVersion.id)))


def _skill_refs(s: Session, versions: list[SkillVersion]) -> list[dict]:
    out = []
    for v in versions:
        skill = s.get(Skill, v.skill_id)
        assert skill is not None
        out.append({"skill_key": skill.skill_key, "version_no": v.version_no, "digest": v.digest})
    return out


def _profile_digest_now(s: Session, p: AgentRoleProfile) -> str:
    return profile_digest(profile_key=p.profile_key, version_no=p.version_no, purpose=p.purpose,
                          max_classification=p.max_classification,
                          skill_versions=_skill_refs(s, profile_skill_versions(s, p)))


def profile_row(s: Session, p: AgentRoleProfile) -> dict:
    a = s.scalar(select(AgentRoleProfileApproval).where(AgentRoleProfileApproval.role_profile_id == p.id))
    return {"id": p.id, "profile_key": p.profile_key, "version_no": p.version_no, "status": p.status,
            "purpose": p.purpose, "max_classification": p.max_classification,
            "skill_version_ids": [v.id for v in profile_skill_versions(s, p)], "digest": p.digest,
            "created_by_id": p.created_by_id, "created_at": p.created_at, "reviewed_by_id": p.reviewed_by_id,
            "reviewed_at": p.reviewed_at, "approved_by_id": a.approver_id if a else None,
            "approved_at": a.approved_at if a else None, "retired_at": p.retired_at,
            "superseded_by_profile_id": p.superseded_by_profile_id}


def _usable_skill(s: Session, v: SkillVersion) -> bool:
    return v.status == "approved" and not flags_of(s, v)


def propose_profile(s: Session, actor: User, *, profile_key, purpose, max_classification,
                    skill_version_ids) -> AgentRoleProfile:
    if not _profile_writer(s, actor):
        raise Forbidden("requires the quality representative (MA) or a department head")
    if profile_key not in PROFILE_KEYS:
        raise RuleViolation(f"profile_key must be one of {', '.join(PROFILE_KEYS)}")
    ceiling = _class(max_classification, "max_classification")
    text = _text(purpose, "purpose", 1000)
    if not isinstance(skill_version_ids, list) or len(skill_version_ids) > LIST_LIMIT \
            or len(set(skill_version_ids)) != len(skill_version_ids) \
            or not all(isinstance(i, int) for i in skill_version_ids):
        raise RuleViolation(f"skill_version_ids must be a list of at most {LIST_LIMIT} distinct ids")
    versions = []
    for i in skill_version_ids:
        v = s.get(SkillVersion, i)
        if v is None or not _usable_skill(s, v):
            raise RuleViolation("every skill version must exist, be approved and not be flagged for review")
        if _level(v.allowed_data_class) > _level(ceiling):
            raise RuleViolation(f"skill version {v.id} allows {v.allowed_data_class} data, wider than the "
                                f"profile's ceiling {ceiling}; a skill can only narrow what a profile allows")
        versions.append(v)
    latest = s.scalar(select(func.max(AgentRoleProfile.version_no))
                      .where(AgentRoleProfile.profile_key == profile_key)) or 0
    p = AgentRoleProfile(profile_key=profile_key, version_no=latest + 1, status="proposed", purpose=text,
                         max_classification=ceiling, created_by_id=actor.id,
                         digest=profile_digest(profile_key=profile_key, version_no=latest + 1, purpose=text,
                                               max_classification=ceiling, skill_versions=_skill_refs(s, versions)))
    s.add(p)
    s.flush()
    for v in versions:
        s.add(AgentRoleProfileSkill(role_profile_id=p.id, skill_version_id=v.id))
    s.flush()
    log(s, actor, "agent_role_profile.proposed", "agent_role_profile", p.id, profile_key=profile_key,
        version_no=p.version_no, digest=p.digest)
    return p


def _locked_profile(s: Session, profile_id: int) -> AgentRoleProfile:
    p = s.get(AgentRoleProfile, profile_id, with_for_update=True, populate_existing=True)
    if p is None:
        raise NotFound(PROFILE_NOT_FOUND)
    return p


def _refuse_profile(status: int, message: str, actor: User, p: AgentRoleProfile, reason: str,
                    action: str = "agent_role_profile.approval_refused") -> AuditedRefusal:
    return AuditedRefusal(status, message, actor=actor, action=action, entity="agent_role_profile",
                          entity_id=p.id, reason=reason, public_reason=True)


def review_profile(s: Session, actor: User, profile_id: int, *, digest: str) -> AgentRoleProfile:
    p = _locked_profile(s, profile_id)
    if p.status != "proposed":
        raise Conflict("only a proposed role profile can be reviewed")
    action = "agent_role_profile.review_refused"
    if not _profile_reviewer(s, actor):
        raise _refuse_profile(403, "only the quality representative (MA) or an org admin may review a role profile",
                              actor, p, "not_qualified", action)
    if actor.id == p.created_by_id:
        raise _refuse_profile(403, "the author of a role profile cannot review it", actor, p, "self", action)
    if digest != p.digest or _profile_digest_now(s, p) != p.digest:
        raise _refuse_profile(409, "the digest does not match the proposed role profile", actor, p,
                              "digest_mismatch", action)
    p.status, p.reviewed_by_id, p.reviewed_at = "reviewed", actor.id, utcnow()
    log(s, actor, "agent_role_profile.reviewed", "agent_role_profile", p.id, digest=p.digest)
    return p


def approve_profile(s: Session, actor: User, profile_id: int, *, digest: str) -> AgentRoleProfile:
    p = _locked_profile(s, profile_id)
    if p.status != "reviewed":
        raise Conflict("only a reviewed role profile can be approved")
    if not (actor.active and actor.role == Role.MA.value):
        raise _refuse_profile(403, "only the quality representative (MA) may approve a role profile", actor, p,
                              "not_qualified")
    if actor.id == p.created_by_id:
        raise _refuse_profile(403, "self-approval is refused: you proposed this role profile", actor, p, "self")
    if not _no_delegation(s, actor):
        raise _refuse_profile(403, "a person with a delegation cannot approve in MVP-2", actor, p, "delegation")
    if digest != p.digest or _profile_digest_now(s, p) != p.digest:
        raise _refuse_profile(409, "the digest does not match the reviewed role profile", actor, p,
                              "digest_mismatch")
    if not all(_usable_skill(s, v) for v in profile_skill_versions(s, p)):
        raise _refuse_profile(409, "a listed skill version is no longer approved or is flagged for review", actor,
                              p, "skill_not_approved")
    previous = s.scalar(select(AgentRoleProfile).where(AgentRoleProfile.profile_key == p.profile_key,
                                                       AgentRoleProfile.status == "approved").with_for_update())
    s.add(AgentRoleProfileApproval(role_profile_id=p.id, digest=p.digest, approver_id=actor.id))
    p.status = "approved"
    s.flush()
    if previous is not None:
        previous.status, previous.retired_at, previous.superseded_by_profile_id = "retired", utcnow(), p.id
        log(s, actor, "agent_role_profile.retired", "agent_role_profile", previous.id, superseded_by_profile_id=p.id)
    log(s, actor, "agent_role_profile.approved", "agent_role_profile", p.id, digest=p.digest)
    return p


# ---------- attachment to an enrolled agent (org admin) ----------

def attachment_row(a: AgentProfileAttachment) -> dict:
    return {"id": a.id, "agent_id": a.agent_profile_id, "role_profile_id": a.role_profile_id,
            "attached_by_id": a.attached_by_id, "attached_at": a.attached_at, "detached_at": a.detached_at,
            "detached_by_id": a.detached_by_id, "active": a.detached_at is None}


def active_attachment(s: Session, agent_id: int) -> AgentProfileAttachment | None:
    return s.scalar(select(AgentProfileAttachment).where(AgentProfileAttachment.agent_profile_id == agent_id,
                                                         AgentProfileAttachment.detached_at.is_(None)))


def _refuse_attach(status: int, message: str, actor: User, agent_id: int, reason: str) -> AuditedRefusal:
    return AuditedRefusal(status, message, actor=actor, action="org.agent.role_profile.refused", entity="agent",
                          entity_id=agent_id, reason=reason)


def attach_profile(s: Session, actor: User, agent_id: int, role_profile_id) -> AgentProfileAttachment:
    agent = s.get(AgentProfile, agent_id, with_for_update=True, populate_existing=True)
    if agent is None:
        raise NotFound(f"agent {agent_id} not found")
    p = s.get(AgentRoleProfile, role_profile_id) if isinstance(role_profile_id, int) else None
    if p is None:
        raise RuleViolation("role_profile_id must name a role profile")
    person = s.get(User, agent.person_id)
    assert person is not None
    if agent.person_id == actor.id:
        raise _refuse_attach(403, "an org admin cannot attach a profile to their own agent", actor, agent.id, "self")
    if agent.revoked_at is not None or not person.active:
        raise _refuse_attach(422, "the agent is revoked or its person is inactive", actor, agent.id,
                             "agent_inactive")
    if p.status != "approved":
        raise _refuse_attach(422, "only an approved role profile can be attached", actor, agent.id,
                             "profile_not_approved")
    if _level(p.max_classification) > _level(agent.max_classification):
        raise _refuse_attach(422, f"the profile's ceiling {p.max_classification} is wider than the agent's "
                                  f"{agent.max_classification}; a profile can only narrow an agent's ceiling",
                             actor, agent.id, "widens")
    if active_attachment(s, agent.id) is not None:
        raise Conflict("the agent already has a role profile attached; detach it first")
    a = AgentProfileAttachment(agent_profile_id=agent.id, role_profile_id=p.id, attached_by_id=actor.id)
    s.add(a)
    s.flush()
    log(s, actor, "org.agent.role_profile.attached", "agent", agent.id, role_profile_id=p.id,
        max_classification=p.max_classification)
    return a


def detach_profile(s: Session, actor: User, agent_id: int) -> AgentProfileAttachment:
    agent = s.get(AgentProfile, agent_id, with_for_update=True, populate_existing=True)
    if agent is None:
        raise NotFound(f"agent {agent_id} not found")
    a = active_attachment(s, agent.id)
    if a is None:
        raise Conflict("the agent has no role profile attached")
    a.detached_at, a.detached_by_id = utcnow(), actor.id
    log(s, actor, "org.agent.role_profile.detached", "agent", agent.id, role_profile_id=a.role_profile_id)
    return a
