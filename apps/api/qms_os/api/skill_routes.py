"""The skill registry and Hermes role profiles as governed records (MVP-2 slice 7; ADR 0009 (f); R-92, R-101).
Signed-in humans only (``current_user``; agents and Telegram principals are refused). Reviewing and approving need a
fresh step-up and confirm the digest. A skill version the caller may not read (they cannot read its source revision)
and a role profile read by anyone but ``MA`` or an org admin give the same 404 as a missing record (R-44). The two
list routes (MVP-3 slice 7; R-112 A, R-122) return the rows whose single read the caller may make, by id, as a bare
list with no count; the others are left out. There is no delete route and no route that installs, loads or runs a
skill; attaching a profile to an agent is an org route (``/api/v1/org/agents/{agent_id}/role-profile``)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..models import User
from ..skills import service as SK
from .deps import DB_SESSION, current_user, step_up_user, today

router = APIRouter(prefix="/api/v1")


class SkillTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=500)
    expected: str = Field(max_length=500)


class SkillVersionIn(BaseModel):
    """Every manifest field is required (ADR 0009 (f)); the service checks values and their relations."""
    model_config = ConfigDict(extra="forbid")
    skill_key: str = Field(max_length=64)
    title: str | None = Field(default=None, max_length=200)
    purpose: str = Field(max_length=1000)
    triggers: list[str] = Field(max_length=20)
    process_owner_id: int
    source_revision_id: int
    prohibited_actions: list[str] = Field(max_length=20)
    approval_points: list[str] = Field(max_length=20)
    tests: list[SkillTest] = Field(max_length=20)
    allowed_data_class: str = Field(max_length=16)
    review_due: date


class RoleProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_key: str = Field(max_length=16)
    purpose: str = Field(max_length=1000)
    max_classification: str = Field(max_length=16)
    skill_version_ids: list[int] = Field(max_length=20)


class DigestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(min_length=64, max_length=64)


def _version_result(s: Session, u: User, v) -> dict:
    return SK.version_row(s, v) if SK.can_read_version(s, u, v) else {"id": v.id, "status": v.status}


# ---------- skill versions ----------

@router.post("/skills/versions")
def propose_skill_version(body: SkillVersionIn, u: User = Depends(current_user), s: Session = DB_SESSION,
                          d: date = Depends(today)):
    data = body.model_dump()
    data["tests"] = [t.model_dump() for t in body.tests]
    v = SK.propose_version(s, u, today=d, **data)
    return _version_result(s, u, v)


@router.get("/skills/versions")
def skill_versions(u: User = Depends(current_user), s: Session = DB_SESSION):
    """The skill versions the caller may read (R-112 A): the rows ``GET /skills/versions/{id}`` would give them."""
    return [SK.version_row(s, v) for v in SK.readable_versions(s, u)]


@router.get("/skills/versions/{version_id}")
def skill_version(version_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return SK.version_row(s, SK.require_version(s, u, version_id))


@router.post("/skills/versions/{version_id}/review")
def review_skill_version(version_id: int, body: DigestIn, u: User = Depends(step_up_user),
                         s: Session = DB_SESSION):
    SK.require_version(s, u, version_id)
    return _version_result(s, u, SK.review_version(s, u, version_id, digest=body.digest))


@router.post("/skills/versions/{version_id}/approve")
def approve_skill_version(version_id: int, body: DigestIn, u: User = Depends(step_up_user),
                          s: Session = DB_SESSION):
    SK.require_version(s, u, version_id)
    return _version_result(s, u, SK.approve_version(s, u, version_id, digest=body.digest))


# ---------- role profiles ----------

@router.post("/agent-role-profiles")
def propose_role_profile(body: RoleProfileIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    p = SK.propose_profile(s, u, profile_key=body.profile_key, purpose=body.purpose,
                           max_classification=body.max_classification, skill_version_ids=body.skill_version_ids)
    return SK.profile_row(s, p)


@router.get("/agent-role-profiles")
def role_profiles(u: User = Depends(current_user), s: Session = DB_SESSION):
    """The role profiles the caller may read (R-112 A): the rows ``GET /agent-role-profiles/{id}`` would give them."""
    return [SK.profile_row(s, p) for p in SK.readable_profiles(s, u)]


@router.get("/agent-role-profiles/{profile_id}")
def role_profile(profile_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return SK.profile_row(s, SK.require_profile(s, u, profile_id))


@router.post("/agent-role-profiles/{profile_id}/review")
def review_role_profile(profile_id: int, body: DigestIn, u: User = Depends(step_up_user),
                        s: Session = DB_SESSION):
    SK.require_profile(s, u, profile_id)
    return SK.profile_row(s, SK.review_profile(s, u, profile_id, digest=body.digest))


@router.post("/agent-role-profiles/{profile_id}/approve")
def approve_role_profile(profile_id: int, body: DigestIn, u: User = Depends(step_up_user),
                         s: Session = DB_SESSION):
    SK.require_profile(s, u, profile_id)
    return SK.profile_row(s, SK.approve_profile(s, u, profile_id, digest=body.digest))
