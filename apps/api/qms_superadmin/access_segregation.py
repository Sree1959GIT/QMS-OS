"""access-segregation (journey 1; R-31, R-40, R-48): what each person and each enrolled agent can read, from the same
functions that decide the reads (``qms_os.services.access``), and the separations that must hold. With a structure
(MVP-4 slices 13b and 13c; ADR 0012, R-158, R-159) also its vacant positions, where the Quality Manager
stands, the people who hold several, and what must never happen.

Findings only. Deterministic: sorted by id, no timestamps. A person without an enrolled agent has no agent access.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from qms_os.auth.permissions import org_admin_ids
from qms_os.auth.service import ACCOUNT_ADMIN
from qms_os.models import AgentProfile, OrgPosition, ProjectMember, User
from qms_os.rules.findings import Role
from qms_os.services import access as ACC
from qms_os.structure import rules as SR
from qms_os.timeutil import utcnow


def _structure(s: Session, org_admins: set[int]) -> tuple[list[str], list[str]]:
    """The structure's own lines and findings, by position and person id; nothing if there is no structure."""
    positions = list(s.scalars(select(OrgPosition).where(OrgPosition.closed_at.is_(None)).order_by(OrgPosition.id)))
    if not positions:
        return [], []
    at, findings = utcnow(), []
    held = {p.id: h.person_id for p in positions if (h := SR.holder(s, p.id, at)) is not None}
    vacant = [p.id for p in positions if p.id not in held]
    out = [f"organisation structure: {len(positions)} positions, {len(vacant)} vacant (they give no read access)"]
    findings += [f"position {i} is vacant -> propose a holder (POST /api/v1/org/structure/changes; the operator for "
                 "the topmost position)" for i in vacant]
    for person_id in sorted(set(held.values())):
        several = [i for i, who in held.items() if who == person_id]
        if len(several) > 1:
            findings.append(f"person {person_id} holds {len(several)} positions: {', '.join(map(str, several))} -> "
                            "confirm that this is intended")
    top = next((p for p in positions if p.topmost), None)
    if top is None:
        return out, [*findings, "the structure has no topmost position; this must never happen (R-154)"]
    if SR.has_power(s, top.id, SR.PROPOSE, SR.TECHNICAL_CONNECTION, at):
        findings.append(f"the topmost position {top.id} may propose technical connections; this must never happen "
                        "(R-155)")
    for u in s.scalars(select(User).where(User.role == Role.MA.value, User.active.is_(True)).order_by(User.id)):
        directly, elsewhere = SR.placements(s, u.id, at)
        findings += [f"person {u.id} is Quality Manager (MA) but holds position {i}, which is not directly under the "
                     f"topmost position {top.id} (R-159) -> move the position, end the holding, or take the role away"
                     for i in sorted(elsewhere)]
        if not directly and not elsewhere:
            findings.append(f"person {u.id} is Quality Manager (MA) and holds no position directly under the topmost "
                            f"position {top.id} (R-159) -> propose them as holder of one (POST "
                            "/api/v1/org/structure/changes)")
    boss = s.get(User, held[top.id]) if top.id in held else None
    if boss is not None and boss.platform_role == ACCOUNT_ADMIN:
        findings.append(f"person {boss.id} holds the topmost position and account admin, so nobody can approve a "
                        "change of the structure (R-158) -> another holder, set by the operator")
    if boss is not None and org_admins <= {boss.id}:
        findings.append("nobody but the holder of the topmost position could propose a change of the structure "
                        "(R-158) -> grant org admin to another person")
    return out, findings


def review(s: Session) -> list[str]:
    people = list(s.scalars(select(User).order_by(User.id)))
    org_admins = org_admin_ids(s)
    out = ["effective access (readable ids per kind; from services/access.py, the enforcement path):"]
    findings = []
    for u in people:
        p = ACC.preview(s, u)
        counts = ", ".join(f"{k} {len(p['readable'][k])}/{len(p['readable'][k]) + len(p['denied'][k])}"
                           for k in ACC.PREVIEW_KINDS)
        out.append(f"- person {u.id} role {u.role}{'' if u.active else ' (inactive)'}: {counts}")
        if u.active and not p["grants"]:
            findings.append(f"person {u.id} (role {u.role}) has no role grant and reads nothing -> propose a role "
                            "grant (POST /api/v1/org/role-grants) if that is not intended")
        if p["mailbox_scopes"] or p["delegations"]:
            findings.append(f"person {u.id} has a mailbox scope or delegation row; these are declared but must stay "
                            "empty in MVP-1 (R-31)")
        if u.platform_role == ACCOUNT_ADMIN and u.id in org_admins:
            findings.append(f"person {u.id} holds both account admin and org admin; this must never happen (R-40)")
        if u.platform_role == ACCOUNT_ADMIN and u.role == Role.MA.value:
            findings.append(f"person {u.id} is both account admin and Quality Manager (MA) from before the rule "
                            "(R-159) -> the operator revokes account admin, or an org admin gives them another role")
    for m in s.scalars(select(ProjectMember).where(ProjectMember.removed_at.is_(None)).order_by(ProjectMember.id)):
        member = s.get(User, m.user_id)
        if member is not None and not member.active:
            findings.append(f"inactive person {m.user_id} is still a member of project {m.project_id} -> propose "
                            f"POST /api/v1/org/projects/{m.project_id}/members/{m.user_id}/remove")
    agents = list(s.scalars(select(AgentProfile).where(AgentProfile.revoked_at.is_(None)).order_by(AgentProfile.id)))
    with_agent = {a.person_id for a in agents}
    out.append(f"agents (active {len(agents)}; each reads at most what its person reads, capped at its ceiling; "
               f"{sum(u.id not in with_agent for u in people)} people have no agent and so no agent access):")
    for a in agents:
        p = ACC.agent_preview(s, a)
        person = s.get(User, a.person_id)
        counts = ", ".join(f"{k} {len(p['readable'][k])}/{len(p['readable'][k]) + len(p['denied'][k])}"
                           for k in ACC.PREVIEW_KINDS)
        out.append(f"- agent {a.id} for person {a.person_id}, ceiling {a.max_classification}: {counts}")
        if person is not None and not person.active:
            findings.append(f"agent {a.id} is enrolled for inactive person {a.person_id} and reads nothing -> "
                            f"propose POST /api/v1/org/agents/{a.id}/revoke")
        elif not any(p["readable"].values()):
            findings.append(f"agent {a.id} reads nothing at ceiling {a.max_classification} -> confirm the ceiling "
                            f"or propose POST /api/v1/org/agents/{a.id}/revoke")
        person_reads = ACC.preview(s, person)["readable"] if person is not None else {}
        if any(set(p["readable"][k]) - set(person_reads.get(k, [])) for k in ACC.PREVIEW_KINDS):
            findings.append(f"agent {a.id} reads more than person {a.person_id}; this must never happen (R-48)")
    lines, more = _structure(s, org_admins)
    out += lines
    findings += more
    out.append(f"findings: {len(findings)}")
    out += [f"- {f}" for f in findings]
    return out
