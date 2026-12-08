"""Grants and the effective-access preview (MVP-1 slice 3; R-31, R-43, R-44).

One code path: ``effective_access`` builds what a person may read from their QMS role's grants, their project
memberships and the classification ceiling; ``decide`` is the only rule. Enforcement (``require_read``,
``readable``) and the preview (``preview``) both call these two functions, so they cannot disagree.

Classification values are R-24's candidate data classes (``providers.contract.DataClass``: public < internal <
confidential). Mailbox scope and delegation are declared in the model but always empty in MVP-1 and do not affect a
decision. A deactivated person reads nothing. The org admin permission does not widen these reads: org admins work
through ``/api/v1/org`` (R-41).

Agents (MVP-1 slice 4; R-48): ``agent_access`` is the assigned person's ``effective_access`` with every ceiling capped
at the agent's ``max_classification``, decided by the same ``decide``; an agent never reads more than its person. A
revoked agent, or one whose person is inactive, reads nothing. No agent can call the API in MVP-1 (agent principals
are refused on every human route); the preview and the super admin review use this path.

Evidence (MVP-1 slice 5; R-51): objects in the evidence store are resources of kind ``evidence``, classified by their
metadata row; a role's ceiling for them comes from ``evidence_grants`` (scope ``all``). The owner has no bypass.

Controlled documents (MVP-2; R-93; ADR 0009 (g)): resources of kind ``document``, classified by the document (or
the stricter revision read); a role's ceiling comes from ``document_grants`` (scope ``all``, no department scope),
decided by the same ``decide``; an agent's ceiling is capped as for every kind. Document rules beyond the grant are in
``qms_os/documents/service.py``.

Workflow records (R-74 to R-77; ADR 0008): resources of kind ``workflow``, one per guideline and classified by it;
its templates, versions and cases, and the proposals drafted into it, inherit that classification. A role's ceiling
comes from ``workflow_grants`` (scope ``all``), decided by the same ``decide``. Outside the grants
(``can_read_workflow``, R-76): the creator and contributors of a version read it while it is a draft or proposed
(a rejected or withdrawn version is a draft again; a baselined or superseded one needs a grant); the creator of a
proposal reads it, and nobody else reads a proposal before it is drafted into a guideline; a qualified approver of
the guideline (R-56) reads its ``proposed`` versions and the baselined version a proposed one would supersede.
Nothing else: no reads through case assignments (R-77). A denied single read is 404 like a missing record (R-44);
lists leave the record out.

Changes (R-79): every workflow change route first reads its target record through ``require_workflow_read`` (the
same 404 when denied), and its response goes through ``change_result``: a record the caller cannot read after the
change (an approver without a grant who has just baselined or rejected a version) comes back as its id and status
only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    AgentProfile,
    Delegation,
    Department,
    Document,
    DocumentGrant,
    DocumentRevision,
    EvidenceGrant,
    EvidenceObject,
    MailboxScope,
    Project,
    ProjectMember,
    RoleGrant,
    User,
    WorkflowCase,
    WorkflowGrant,
    WorkflowGuideline,
    WorkflowProposal,
    WorkflowTemplate,
    WorkflowTemplateVersion,
)
from ..providers.contract import DataClass
from ..workflow.service import contributors, is_qualified_approver
from .common import NotFound

LEVELS = [c.value for c in DataClass]               # ordered: public < internal < confidential
KINDS = ("department", "person", "project")                   # kinds governed by role_grants
PREVIEW_KINDS = (*KINDS, "evidence", "workflow")             # evidence_grants (R-51), workflow_grants (R-74)
SCOPES = ("all", "member")
MODELS: dict[str, type[Department] | type[User] | type[Project]] = {"department": Department, "person": User,
                                                                  "project": Project}


@dataclass(frozen=True)
class Resource:
    kind: str
    id: int | str                     # an evidence object is identified by its SHA-256
    classification: str


@dataclass
class AccessSet:
    user_id: int
    role: str
    active: bool
    ceilings: dict[str, tuple[str, str]] = field(default_factory=dict)    # kind -> (max classification, scope)
    member_projects: frozenset[int] = frozenset()
    mailbox_scopes: tuple = ()                                           # declared, empty in MVP-1 (R-31)
    delegations: tuple = ()                                              # declared, empty in MVP-1 (R-31)


def _level(classification: str) -> int:
    return LEVELS.index(classification)


def evidence_resource(o: EvidenceObject) -> Resource:
    return Resource("evidence", o.sha256, o.classification)


def workflow_resource(g: WorkflowGuideline) -> Resource:
    return Resource("workflow", g.id, g.classification)


def document_resource(d: Document, revision: DocumentRevision | None = None) -> Resource:
    """A controlled document (R-93), classified by the stricter of the document and the revision read."""
    cls = d.classification
    if revision is not None and _level(revision.classification) > _level(cls):
        cls = revision.classification
    return Resource("document", d.id, cls)


def resource_of(obj) -> Resource:
    kind = next(k for k, m in MODELS.items() if isinstance(obj, m))
    return Resource(kind, obj.id, obj.classification)


def effective_access(s: Session, user: User) -> AccessSet:
    if not user.active:
        return AccessSet(user.id, user.role, active=False)
    ceilings: dict[str, tuple[str, str]] = {}
    for g in s.scalars(select(RoleGrant).where(RoleGrant.role == user.role, RoleGrant.revoked_at.is_(None))):
        current = ceilings.get(g.resource_kind)
        # several grants for one kind: the widest ceiling and the widest scope win
        level = g.max_classification if current is None or _level(g.max_classification) > _level(current[0]) \
            else current[0]
        scope = "all" if g.scope == "all" or (current is not None and current[1] == "all") else "member"
        ceilings[g.resource_kind] = (level, scope)
    for eg in s.scalars(select(EvidenceGrant).where(EvidenceGrant.role == user.role,
                                                    EvidenceGrant.revoked_at.is_(None))):
        current = ceilings.get("evidence")
        if current is None or _level(eg.max_classification) > _level(current[0]):
            ceilings["evidence"] = (eg.max_classification, "all")
    for wg in s.scalars(select(WorkflowGrant).where(WorkflowGrant.role == user.role,
                                                    WorkflowGrant.revoked_at.is_(None))):
        current = ceilings.get("workflow")
        if current is None or _level(wg.max_classification) > _level(current[0]):
            ceilings["workflow"] = (wg.max_classification, "all")
    for dg in s.scalars(select(DocumentGrant).where(DocumentGrant.role == user.role,
                                                    DocumentGrant.revoked_at.is_(None))):
        current = ceilings.get("document")
        if current is None or _level(dg.max_classification) > _level(current[0]):
            ceilings["document"] = (dg.max_classification, "all")
    members = set(s.scalars(select(ProjectMember.project_id).where(
        ProjectMember.user_id == user.id, ProjectMember.removed_at.is_(None))))
    members |= set(s.scalars(select(Project.id).where(Project.manager_user_id == user.id)))
    # declared but empty in MVP-1: read so that a non-empty table would show up in the preview, never used to decide
    mailbox = tuple(s.scalars(select(MailboxScope.id).where(MailboxScope.user_id == user.id)))
    delegated = tuple(s.scalars(select(Delegation.id).where(Delegation.to_user_id == user.id)))
    return AccessSet(user.id, user.role, True, ceilings, frozenset(members), mailbox, delegated)


def agent_access(s: Session, agent: AgentProfile) -> AccessSet:
    person = s.get(User, agent.person_id)
    assert person is not None
    base = effective_access(s, person)
    if agent.revoked_at is not None or not base.active:
        return AccessSet(person.id, person.role, active=False)
    cap = _level(agent.max_classification)
    ceilings = {k: (LEVELS[min(_level(c), cap)], sc) for k, (c, sc) in base.ceilings.items()}
    # an agent holds no mailbox scope or delegation of its own (declared, empty in MVP-1; R-31)
    return AccessSet(person.id, person.role, True, ceilings, base.member_projects)


def active_agents(s: Session, person_id: int) -> list[AgentProfile]:
    return list(s.scalars(select(AgentProfile).where(AgentProfile.person_id == person_id,
                                                     AgentProfile.revoked_at.is_(None)).order_by(AgentProfile.id)))


def decide(access: AccessSet, resource: Resource) -> bool:
    """The only read rule for grant-governed resources."""
    if not access.active or resource.kind not in access.ceilings:
        return False
    ceiling, scope = access.ceilings[resource.kind]
    if _level(resource.classification) > _level(ceiling):
        return False
    if resource.kind == "project" and scope == "member":
        return resource.id in access.member_projects
    return True


# ---------- enforcement ----------

def readable(s: Session, user: User, kind: str, rows: list) -> list:
    access = effective_access(s, user)
    return [r for r in rows if decide(access, resource_of(r))]


def require_read(s: Session, user: User, kind: str, obj_id: int):
    """The record, or 404 whether it is missing or not readable (R-44: existence is not revealed)."""
    obj = s.get(MODELS[kind], obj_id)
    if obj is None or not decide(effective_access(s, user), resource_of(obj)):
        raise NotFound(f"{kind} {obj_id} not found")
    return obj


# ---------- workflow records (R-74 to R-77) ----------

WorkflowRecord = WorkflowGuideline | WorkflowTemplate | WorkflowTemplateVersion | WorkflowCase | WorkflowProposal
R = TypeVar("R", WorkflowGuideline, WorkflowTemplate, WorkflowTemplateVersion, WorkflowCase, WorkflowProposal)


def _guideline_of(s: Session, record: WorkflowRecord) -> WorkflowGuideline | None:
    """The guideline whose classification governs ``record``; None for a proposal not yet drafted into one."""
    obj: WorkflowRecord | None = record
    if isinstance(obj, WorkflowProposal):
        if obj.version_id is None:
            return None
        obj = s.get(WorkflowTemplateVersion, obj.version_id)
    if isinstance(obj, (WorkflowTemplateVersion, WorkflowCase)):
        obj = s.get(WorkflowTemplate, obj.template_id)
    if isinstance(obj, WorkflowTemplate):
        obj = s.get(WorkflowGuideline, obj.guideline_id)
    assert isinstance(obj, WorkflowGuideline)
    return obj


def _version_outside_grants(s: Session, user: User, v: WorkflowTemplateVersion, g: WorkflowGuideline) -> bool:
    if v.status in ("draft", "proposed") and user.id in contributors(s, v):
        return True                                               # own draft or proposed version (R-76)
    if not is_qualified_approver(s, user, g):
        return False
    if v.status == "proposed":
        return True                                               # to approve or reject it (R-76)
    return v.status == "baselined" and s.scalar(                  # the version a proposed one would supersede
        select(WorkflowTemplateVersion.id).where(WorkflowTemplateVersion.template_id == v.template_id,
                                                 WorkflowTemplateVersion.status == "proposed",
                                                 WorkflowTemplateVersion.version_no > v.version_no).limit(1)
    ) is not None


def can_read_workflow(s: Session, user: User, access: AccessSet, obj: WorkflowRecord) -> bool:
    """The only read rule for workflow records: the grants through ``decide``, then the R-76 exceptions."""
    if not access.active:
        return False
    if isinstance(obj, WorkflowProposal) and obj.created_by_id == user.id:
        return True                                               # own proposal (R-76)
    g = _guideline_of(s, obj)
    if g is None:
        return False                                              # before drafting: author-only (R-76)
    if decide(access, workflow_resource(g)):
        return True
    return isinstance(obj, WorkflowTemplateVersion) and _version_outside_grants(s, user, obj, g)


def require_workflow_read(s: Session, user: User, model: type[R], obj_id: int) -> R:
    """The record, or 404 whether it is missing or not readable, with the same message (R-44, R-75)."""
    obj = s.get(model, obj_id)
    if obj is None or not can_read_workflow(s, user, effective_access(s, user), obj):
        raise NotFound(f"{model.__name__} {obj_id} not found")
    return obj


def readable_workflow(s: Session, user: User, rows: list[R]) -> list[R]:
    access = effective_access(s, user)
    return [r for r in rows if can_read_workflow(s, user, access, r)]


def change_result(s: Session, user: User, obj: WorkflowRecord, row: dict) -> dict:
    """A change route's response (R-79): the record's row if the caller can read the record as it now is, otherwise
    its id and status only (what the caller has just set), never its content."""
    if can_read_workflow(s, user, effective_access(s, user), obj):
        return row
    return {"id": obj.id, "status": getattr(obj, "status", None)}


# ---------- preview ----------

def _matrix(s: Session, access: AccessSet) -> dict:
    readable_ids: dict[str, list] = {}
    denied_ids: dict[str, list] = {}
    for kind, model in MODELS.items():
        rows: list[Department | User | Project] = list(s.scalars(select(model).order_by(model.id)))
        readable_ids[kind] = [r.id for r in rows if decide(access, resource_of(r))]
        denied_ids[kind] = [r.id for r in rows if not decide(access, resource_of(r))]
    objects = list(s.scalars(select(EvidenceObject).order_by(EvidenceObject.sha256)))
    readable_ids["evidence"] = [o.sha256 for o in objects if decide(access, evidence_resource(o))]
    denied_ids["evidence"] = [o.sha256 for o in objects if not decide(access, evidence_resource(o))]
    # workflow: the guidelines readable through the grants; the personal R-76 exceptions are per record, not shown
    guidelines = list(s.scalars(select(WorkflowGuideline).order_by(WorkflowGuideline.id)))
    readable_ids["workflow"] = [g.id for g in guidelines if decide(access, workflow_resource(g))]
    denied_ids["workflow"] = [g.id for g in guidelines if not decide(access, workflow_resource(g))]
    return {"active": access.active,
            "grants": {k: {"max_classification": c, "scope": sc} for k, (c, sc) in sorted(access.ceilings.items())},
            "member_projects": sorted(access.member_projects),
            "mailbox_scopes": list(access.mailbox_scopes), "delegations": list(access.delegations),
            "readable": readable_ids, "denied": denied_ids}


def preview(s: Session, user: User) -> dict:
    """What ``user`` can and cannot read, computed by ``effective_access`` and ``decide`` (the enforcement path),
    and the person's active agents (each previewed by ``agent_preview``)."""
    return {"user_id": user.id, "role": user.role, **_matrix(s, effective_access(s, user)),
            "agents": [a.id for a in active_agents(s, user.id)]}


def agent_preview(s: Session, agent: AgentProfile) -> dict:
    """What the agent can and cannot read (D11): ``agent_access`` and ``decide``, as for people."""
    return {"agent_id": agent.id, "person_id": agent.person_id, "max_classification": agent.max_classification,
            **_matrix(s, agent_access(s, agent))}
