"""Org directory administration (MVP-1 slices 2 to 4): org admins with a fresh step-up only (R-30, R-41). Nothing
here deletes a record (D-14); every change writes an audit event (``services/org.py``). Agents are enrolled and
revoked here (R-48, R-49); agent principals themselves get 403 on every route (``deps.org_admin`` needs a human)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..models import AgentProfile, User
from ..services import access as ACC
from ..services import mailbox as MB
from ..services import org as O
from ..services.common import get_or_404
from .deps import DB_SESSION, org_admin

router = APIRouter(prefix="/api/v1/org")


class DepartmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(max_length=32)
    name: str = Field(max_length=120)
    head_user_id: int | None = None


class DepartmentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    head_user_id: int | None = None
    classification: str | None = Field(default=None, max_length=16)


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=120)
    email: str = Field(max_length=200)
    role: str = Field(max_length=16)
    department_id: int | None = None
    trained_auditor: bool = False


class PersonChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, max_length=16)
    department_id: int | None = None
    trained_auditor: bool | None = None
    classification: str | None = Field(default=None, max_length=16)


class RoleGrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(max_length=16)
    resource_kind: str = Field(max_length=16)
    max_classification: str = Field(max_length=16)
    scope: str = Field(default="all", max_length=8)


class WorkflowGrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(max_length=16)
    max_classification: str = Field(max_length=16)


class ClassificationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: str = Field(max_length=16)


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int


class AgentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person_id: int
    label: str = Field(max_length=120)
    max_classification: str = Field(max_length=16)


class AgentRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=200)


class MailboxScopeIn(BaseModel):
    """R-127 A, R-142: the owner, the owner's own mailbox, and the folders (null: the whole mailbox)."""
    model_config = ConfigDict(extra="forbid")
    owner_id: StrictInt                  # not a boolean or a numeric string
    mailbox_ref: str = Field(max_length=200)
    folders: list[str] | None = Field(default=None, max_length=MB.MAX_FOLDERS)


@router.get("/departments")
def departments(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.list_departments(s)


@router.post("/departments")
def create_department(body: DepartmentIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.department_row(O.create_department(s, u, body.code, body.name, body.head_user_id))


@router.patch("/departments/{department_id}")
def update_department(department_id: int, body: DepartmentChange, u: User = Depends(org_admin),
                      s: Session = DB_SESSION):
    return O.department_row(O.update_department(s, u, department_id, body.model_dump(exclude_unset=True)))


@router.post("/departments/{department_id}/deactivate")
def deactivate_department(department_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.department_row(O.deactivate_department(s, u, department_id))


@router.post("/departments/{department_id}/reactivate")
def reactivate_department(department_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.department_row(O.reactivate_department(s, u, department_id))


@router.get("/people")
def people(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.list_people(s)


@router.post("/people")
def create_person(body: PersonIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.person_row(s, O.create_person(s, u, body.name, body.email, body.role, body.department_id,
                                        body.trained_auditor))


@router.patch("/people/{person_id}")
def update_person(person_id: int, body: PersonChange, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.person_row(s, O.update_person(s, u, person_id, body.model_dump(exclude_unset=True)))


@router.post("/people/{person_id}/deactivate")
def deactivate_person(person_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.person_row(s, O.deactivate_person(s, u, person_id))


@router.post("/people/{person_id}/reactivate")
def reactivate_person(person_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.person_row(s, O.reactivate_person(s, u, person_id))


# ---------- grants and the effective-access preview (MVP-1 slice 3) ----------

@router.get("/role-grants")
def role_grants(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.list_role_grants(s)


@router.post("/role-grants")
def add_role_grant(body: RoleGrantIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.role_grant_row(O.add_role_grant(s, u, body.role, body.resource_kind, body.max_classification, body.scope))


@router.post("/role-grants/{grant_id}/revoke")
def revoke_role_grant(grant_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.role_grant_row(O.revoke_role_grant(s, u, grant_id))


@router.get("/workflow-grants")
def workflow_grants(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.list_workflow_grants(s)


@router.post("/workflow-grants")
def add_workflow_grant(body: WorkflowGrantIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.workflow_grant_row(O.add_workflow_grant(s, u, body.role, body.max_classification))


@router.post("/workflow-grants/{grant_id}/revoke")
def revoke_workflow_grant(grant_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.workflow_grant_row(O.revoke_workflow_grant(s, u, grant_id))


@router.get("/workflow-guidelines")
def workflow_guidelines(u: User = Depends(org_admin), s: Session = DB_SESSION):
    """Every guideline's classification (R-80); the title only where the org admin's own grants read it."""
    return O.list_workflow_guidelines(s, u)


@router.post("/workflow-guidelines/{guideline_id}/classification")
def classify_workflow_guideline(guideline_id: int, body: ClassificationIn, u: User = Depends(org_admin),
                                s: Session = DB_SESSION):
    g = O.classify_workflow_guideline(s, u, guideline_id, body.classification)
    return next(row for row in O.list_workflow_guidelines(s, u) if row["id"] == g.id)


@router.get("/projects")
def projects(u: User = Depends(org_admin), s: Session = DB_SESSION):
    """The org-level project list with current members (MVP-1 slice 10d); org admin with a fresh step-up, as every
    route here."""
    return O.list_projects(s)


@router.post("/projects/{project_id}/members")
def add_project_member(project_id: int, body: MemberIn, u: User = Depends(org_admin),
                       s: Session = DB_SESSION):
    m = O.add_project_member(s, u, project_id, body.user_id)
    return {"project_id": m.project_id, "user_id": m.user_id, "active": True}


@router.post("/projects/{project_id}/members/{user_id}/remove")
def remove_project_member(project_id: int, user_id: int, u: User = Depends(org_admin),
                          s: Session = DB_SESSION):
    m = O.remove_project_member(s, u, project_id, user_id)
    return {"project_id": m.project_id, "user_id": m.user_id, "active": False}


@router.get("/access-preview/{user_id}")
def access_preview(user_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    """What the person can and cannot read, from the same functions that enforce the reads (R-31)."""
    return ACC.preview(s, get_or_404(s, User, user_id))


# ---------- agents (MVP-1 slice 4; R-48, R-49) ----------

@router.get("/agents")
def agents(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.list_agents(s)


@router.get("/agents/{agent_id}")
def agent(agent_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.agent_row(get_or_404(s, AgentProfile, agent_id))


@router.post("/agents")
def enrol_agent(body: AgentIn, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.agent_row(O.enrol_agent(s, u, body.person_id, body.label, body.max_classification))


@router.post("/agents/{agent_id}/revoke")
def revoke_agent(agent_id: int, body: AgentRevoke, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return O.agent_row(O.revoke_agent(s, u, agent_id, body.reason))


@router.get("/access-preview/agents/{agent_id}")
def agent_access_preview(agent_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    """What the agent can and cannot read, from the same functions that decide the reads (R-48, D11)."""
    return ACC.agent_preview(s, get_or_404(s, AgentProfile, agent_id))


# ---------- role profiles on agents (MVP-2 slice 7; R-92, R-101) ----------

class RoleProfileAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_profile_id: int


@router.post("/agents/{agent_id}/role-profile")
def attach_role_profile(agent_id: int, body: RoleProfileAttach, u: User = Depends(org_admin),
                        s: Session = DB_SESSION):
    """Attach an approved role profile; refused when its ceiling is wider than the agent's (it only narrows)."""
    from ..skills import service as SK

    return SK.attachment_row(SK.attach_profile(s, u, agent_id, body.role_profile_id))


@router.post("/agents/{agent_id}/role-profile/detach")
def detach_role_profile(agent_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    from ..skills import service as SK

    return SK.attachment_row(SK.detach_profile(s, u, agent_id))


# ---------- mailbox scopes (MVP-4 slice 2; R-127 A, R-142) ----------
# The org admin's half of a scope: grant (with the step-up every org route needs) and revoke. A grant reads nothing
# until the mailbox owner opts in (``api/mailbox_routes.py``). Nothing here returns any message.

@router.get("/mailbox-scopes")
def mailbox_scopes(u: User = Depends(org_admin), s: Session = DB_SESSION):
    return MB.list_scopes(s)


@router.post("/mailbox-scopes")
def grant_mailbox_scope(body: MailboxScopeIn, request: Request, u: User = Depends(org_admin),
                        s: Session = DB_SESSION):
    return MB.scope_row(MB.grant(s, u, body.owner_id, body.mailbox_ref, body.folders,
                                 live_mailbox=request.app.state.live_mailbox))


@router.post("/mailbox-scopes/{scope_id}/revoke")
def revoke_mailbox_scope(scope_id: int, u: User = Depends(org_admin), s: Session = DB_SESSION):
    return MB.scope_row(MB.revoke(s, u, scope_id))
