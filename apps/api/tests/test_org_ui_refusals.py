"""Every action the admin web screens offer, called directly (MVP-1 slice 10; R-41, R-68, R-72).

The screens only hide controls; the server decides. So each action a screen can send is called here straight at the
API, as a person without the org admin permission (403) and as an org admin without a fresh step-up (401
`step_up_required`), and nothing may change: no audit event is written.
"""
from __future__ import annotations

import pytest
import test_auth as TA
from sqlalchemy import func, select
from test_org_admin import ORG, _make_org_admin

from qms_os.db import make_sessionmaker
from qms_os.models import AuditEvent, Department

# (method, path with {department} / {person} placeholders, body): the 10c screens' actions
UI_ACTIONS_10C = [
    ("GET", "/departments", None),
    ("POST", "/departments", {"code": "ui", "name": "Refused (fixture)"}),
    ("PATCH", "/departments/{department}", {"name": "Refused (fixture)"}),
    ("POST", "/departments/{department}/deactivate", {}),
    ("POST", "/departments/{department}/reactivate", {}),
    ("GET", "/people", None),
    ("POST", "/people", {"name": "Refused Person", "email": "refused@fixture-org.example", "role": "VIEWER"}),
    ("PATCH", "/people/{person}", {"name": "Refused Person"}),
    ("POST", "/people/{person}/deactivate", {}),
    ("POST", "/people/{person}/reactivate", {}),
]


def _ids(api, engine) -> dict[str, int]:
    with make_sessionmaker(engine)() as s:
        qa = s.scalar(select(Department.id).where(Department.code == "qa"))
    return {"department": qa, "person": api.users["eng_pm"]}


def _audit_count(engine) -> int:
    with make_sessionmaker(engine)() as s:
        return s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action.like("org.%")))


def _send(client, headers, method, path, body):
    kw = {} if method == "GET" else {"json": body}
    return client.request(method, f"{ORG}{path}", headers=headers, **kw)


@pytest.mark.parametrize(("method", "path", "body"), UI_ACTIONS_10C, ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_10C])
def test_10c_actions_refused_without_the_permission_and_without_step_up(api, engine, method, path, body):
    url = path.format(**_ids(api, engine))
    before = _audit_count(engine)
    who = api.as_("eng_auditor")                                       # a QMS role, no org admin permission
    r = _send(who.c, who.h, method, url, body)
    assert r.status_code == 403
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    r = _send(oa.c, oa.h | {"X-Test-Step-Up": "stale"}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = _send(oa.c, {}, method, url, body)                             # nobody signed in
    assert r.status_code == 401 and r.json()["reason"] != "step_up_required"
    assert _audit_count(engine) == before


@pytest.mark.parametrize(("method", "path", "body"), [a for a in UI_ACTIONS_10C if a[0] != "GET"],
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_10C if m != "GET"])
def test_10c_unsafe_actions_refused_without_or_with_a_wrong_csrf_token(engine, method, path, body):
    """A real cookie session with a fresh step-up: the screens send `X-QMS-CSRF`; without it, or with a wrong one,
    the server refuses before the org service runs (R-67)."""
    h = TA.Harness(engine)
    admin = h.bootstrap()
    viewer = h.onboard(admin, "viewer")
    _make_org_admin(engine, h.uid("viewer"))
    viewer.login()
    with make_sessionmaker(engine)() as s:
        ids = {"department": s.scalar(select(Department.id).where(Department.code == "qa")), "person": h.uid("ma")}
    url = f"{ORG}{path.format(**ids)}"
    before = _audit_count(engine)
    for headers in ({}, {"X-QMS-CSRF": "not-the-session-token"}):
        r = viewer.c.request(method, url, json=body, headers=headers)
        assert r.status_code == 403
    assert _audit_count(engine) == before
    assert viewer.get(f"{ORG}/people").status_code == 200        # the session itself is fine


def test_10c_rule_refusals_the_screens_show(api, engine):
    """The refusals the screens display come from the server: one's own record (403), a record that does not exist
    (404, generic on screen), and a deactivation slice 2 forbids (422 with its detail)."""
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    me = api.users["viewer"]
    assert oa.patch(f"{ORG}/people/{me}", {"name": "Myself"}).status_code == 403
    assert oa.post(f"{ORG}/people/{me}/deactivate").status_code == 403
    assert oa.patch(f"{ORG}/people/999999", {"name": "Nobody"}).status_code == 404
    assert oa.post(f"{ORG}/departments/999999/deactivate").status_code == 404
    qa = _ids(api, engine)["department"]
    r = oa.post(f"{ORG}/departments/{qa}/deactivate")
    assert r.status_code == 422 and "active people" in r.json()["detail"]


# ---------- slice 10d: grants, project membership, the access previews, agents ----------

# placeholders: {grant} a role grant of another role than the org admin's, {project}, {person}, {agent}
UI_ACTIONS_10D = [
    ("GET", "/role-grants", None),
    ("POST", "/role-grants", {"role": "AUDITEE", "resource_kind": "project", "max_classification": "public"}),
    ("POST", "/role-grants/{grant}/revoke", {}),
    ("GET", "/projects", None),
    ("POST", "/projects/{project}/members", {"user_id": 0}),
    ("POST", "/projects/{project}/members/{person}/remove", {}),
    ("GET", "/access-preview/{person}", None),
    ("GET", "/agents", None),
    ("POST", "/agents", {"person_id": 0, "label": "Refused agent (fixture)", "max_classification": "internal"}),
    ("GET", "/agents/{agent}", None),
    ("POST", "/agents/{agent}/revoke", {"reason": "refused (fixture)"}),
    ("GET", "/access-preview/agents/{agent}", None),
]


def _ids_10d(api, engine) -> dict[str, int]:
    """A real grant, project, member and agent, so that each refusal is about the caller, not a missing record."""
    from qms_os.models import AgentProfile, Project, ProjectMember, RoleGrant
    person = api.users["eng_pm"]
    with make_sessionmaker(engine)() as s:
        grant = s.scalar(select(RoleGrant.id).where(RoleGrant.role == "AUDITEE").order_by(RoleGrant.id))
        project = s.scalar(select(Project.id).order_by(Project.id))
        if s.scalar(select(ProjectMember.id).where(ProjectMember.project_id == project,
                                                   ProjectMember.user_id == person,
                                                   ProjectMember.removed_at.is_(None))) is None:
            s.add(ProjectMember(project_id=project, user_id=person))
        agent = AgentProfile(label="Fixture agent", person_id=person, max_classification="internal",
                             enrolled_by_id=api.users["ma"])
        s.add(agent)
        s.commit()
        return {"grant": grant, "project": project, "person": person, "agent": agent.id}


def _body(body, ids):
    if body is None:
        return None
    return {k: (ids["person"] if v == 0 else v) for k, v in body.items()}


@pytest.mark.parametrize(("method", "path", "body"), UI_ACTIONS_10D, ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_10D])
def test_10d_actions_refused_without_the_permission_and_without_step_up(api, engine, method, path, body):
    ids = _ids_10d(api, engine)
    url, body = path.format(**ids), _body(body, ids)
    before = _audit_count(engine)
    who = api.as_("eng_auditor")
    assert _send(who.c, who.h, method, url, body).status_code == 403
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    r = _send(oa.c, oa.h | {"X-Test-Step-Up": "stale"}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = _send(oa.c, {}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] != "step_up_required"
    assert _send(oa.c, oa.h | {"X-Test-Principal-Kind": "agent"}, method, url, body).status_code == 403
    assert _audit_count(engine) == before


@pytest.mark.parametrize(("method", "path", "body"), [a for a in UI_ACTIONS_10D if a[0] != "GET"],
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_10D if m != "GET"])
def test_10d_unsafe_actions_refused_without_or_with_a_wrong_csrf_token(api, engine, method, path, body):
    h = TA.Harness(engine)
    admin = h.bootstrap()
    viewer = h.onboard(admin, "viewer")
    _make_org_admin(engine, h.uid("viewer"))
    viewer.login()
    ids = _ids_10d(api, engine)
    url, body = f"{ORG}{path.format(**ids)}", _body(body, ids)
    before = _audit_count(engine)
    for headers in ({}, {"X-QMS-CSRF": "not-the-session-token"}):
        assert viewer.c.request(method, url, json=body, headers=headers).status_code == 403
    assert _audit_count(engine) == before
    assert viewer.get(f"{ORG}/projects").status_code == 200


def test_10d_rule_refusals_the_screens_show(api, engine):
    """An org admin cannot change the grants of their own QMS role, join a project, or enrol an agent for themselves
    (403); unknown records are 404."""
    from qms_os.models import Project, RoleGrant
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    me = api.users["viewer"]
    with make_sessionmaker(engine)() as s:
        own = s.scalar(select(RoleGrant.id).where(RoleGrant.role == "VIEWER", RoleGrant.revoked_at.is_(None)))
        project = s.scalar(select(Project.id).order_by(Project.id))
    assert oa.post(f"{ORG}/role-grants", {"role": "VIEWER", "resource_kind": "project",
                                          "max_classification": "confidential"}).status_code == 403
    assert oa.post(f"{ORG}/role-grants/{own}/revoke").status_code == 403
    assert oa.post(f"{ORG}/projects/{project}/members", {"user_id": me}).status_code == 403
    assert oa.post(f"{ORG}/agents", {"person_id": me, "label": "Mine", "max_classification": "internal"}
                   ).status_code == 403
    assert oa.get(f"{ORG}/agents/999999").status_code == 404
    assert oa.get(f"{ORG}/access-preview/999999").status_code == 404
    assert oa.get(f"{ORG}/access-preview/agents/999999").status_code == 404


def test_the_org_project_list_shows_every_project_and_its_current_members(api, engine):
    """GET /api/v1/org/projects lists all projects, whatever the org admin's own read grants (it is administration,
    like the department and people lists), with members following add and remove; reading writes no audit event."""
    from qms_os.models import Project, RoleGrant
    from qms_os.timeutil import utcnow
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    with make_sessionmaker(engine)() as s:
        for g in s.scalars(select(RoleGrant).where(RoleGrant.role == "VIEWER")):
            g.revoked_at = utcnow()                                    # the org admin itself reads no project
        s.commit()
        projects = list(s.scalars(select(Project).order_by(Project.id)))
    before = _audit_count(engine)
    rows = oa.get(f"{ORG}/projects").json()
    assert [r["id"] for r in rows] == [p.id for p in projects]
    assert set(rows[0]) == {"id", "code", "name", "department_id", "manager_user_id", "classification", "members"}
    assert _audit_count(engine) == before
    pid, md = projects[0].id, api.users["md"]
    assert md not in rows[0]["members"]
    assert oa.post(f"{ORG}/projects/{pid}/members", {"user_id": md}).status_code == 200
    assert md in oa.get(f"{ORG}/projects").json()[0]["members"]
    assert oa.post(f"{ORG}/projects/{pid}/members/{md}/remove").status_code == 200
    assert md not in oa.get(f"{ORG}/projects").json()[0]["members"]


# ---------- the workflow grants screen (ADR 0008; R-74, R-75) ----------

UI_ACTIONS_WORKFLOW_GRANTS = [
    ("GET", "/workflow-grants", None),
    ("POST", "/workflow-grants", {"role": "AUDITEE", "max_classification": "public"}),
    ("POST", "/workflow-grants/{grant}/revoke", {}),
]


def _workflow_grant(engine, role: str = "AUDITEE") -> int:
    from qms_os.models import WorkflowGrant
    with make_sessionmaker(engine)() as s:
        return s.scalar(select(WorkflowGrant.id).where(WorkflowGrant.role == role, WorkflowGrant.revoked_at.is_(None)))


@pytest.mark.parametrize(("method", "path", "body"), UI_ACTIONS_WORKFLOW_GRANTS,
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_WORKFLOW_GRANTS])
def test_workflow_grant_actions_refused_without_the_permission_and_without_step_up(api, engine, method, path, body):
    url = path.format(grant=_workflow_grant(engine))
    before = _audit_count(engine)
    who = api.as_("eng_auditor")
    assert _send(who.c, who.h, method, url, body).status_code == 403
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    r = _send(oa.c, oa.h | {"X-Test-Step-Up": "stale"}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = _send(oa.c, {}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] != "step_up_required"
    for kind in ("agent", "telegram"):
        assert _send(oa.c, oa.h | {"X-Test-Principal-Kind": kind}, method, url, body).status_code == 403
    assert _audit_count(engine) == before


@pytest.mark.parametrize(("method", "path", "body"), [a for a in UI_ACTIONS_WORKFLOW_GRANTS if a[0] != "GET"],
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_WORKFLOW_GRANTS if m != "GET"])
def test_workflow_grant_unsafe_actions_refused_without_or_with_a_wrong_csrf_token(engine, method, path, body):
    h = TA.Harness(engine)
    admin = h.bootstrap()
    viewer = h.onboard(admin, "viewer")
    _make_org_admin(engine, h.uid("viewer"))
    viewer.login()
    url = f"{ORG}{path.format(grant=_workflow_grant(engine))}"
    before = _audit_count(engine)
    for headers in ({}, {"X-QMS-CSRF": "not-the-session-token"}):
        assert viewer.c.request(method, url, json=body, headers=headers).status_code == 403
    assert _audit_count(engine) == before
    assert viewer.get(f"{ORG}/workflow-grants").status_code == 200


def test_workflow_grant_rule_refusals_the_screen_shows(api, engine):
    """An org admin cannot add or revoke a workflow grant of their own QMS role (403); an unknown grant is 404; a
    revoked grant cannot be revoked again (422); bad values are 422."""
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    assert oa.post(f"{ORG}/workflow-grants", {"role": "VIEWER", "max_classification": "confidential"}
                   ).status_code == 403
    assert oa.post(f"{ORG}/workflow-grants/{_workflow_grant(engine, 'VIEWER')}/revoke").status_code == 403
    assert oa.post(f"{ORG}/workflow-grants/999999/revoke").status_code == 404
    assert oa.post(f"{ORG}/workflow-grants", {"role": "AUDITEE", "max_classification": "secret"}).status_code == 422
    assert oa.post(f"{ORG}/workflow-grants", {"role": "NOBODY", "max_classification": "public"}).status_code == 422
    grant = _workflow_grant(engine)
    assert oa.post(f"{ORG}/workflow-grants/{grant}/revoke").status_code == 200
    r = oa.post(f"{ORG}/workflow-grants/{grant}/revoke")
    assert r.status_code == 422 and r.json()["detail"] == "the grant is already revoked"


def test_workflow_grants_change_what_people_read_and_are_audited(api, engine):
    """Adding and revoking a workflow grant changes the reads at once (the same decide rule, R-75) and writes an audit
    event without request contents."""
    from workflow_support import WF, new_template
    t = new_template(api, engine)
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    auditee = _workflow_grant(engine)
    assert api.as_("qa_head").get(f"{WF}/templates/{t}").status_code == 200
    assert oa.post(f"{ORG}/workflow-grants/{auditee}/revoke").status_code == 200
    assert api.as_("qa_head").get(f"{WF}/templates/{t}").status_code == 404
    added = oa.post(f"{ORG}/workflow-grants", {"role": "AUDITEE", "max_classification": "public"}).json()
    assert added == {"id": added["id"], "role": "AUDITEE", "max_classification": "public", "active": True}
    assert api.as_("qa_head").get(f"{WF}/templates/{t}").status_code == 404      # internal guideline, public grant
    oa.post(f"{ORG}/workflow-grants", {"role": "AUDITEE", "max_classification": "internal"})
    assert api.as_("qa_head").get(f"{WF}/templates/{t}").status_code == 200
    with make_sessionmaker(engine)() as s:
        events = list(s.scalars(select(AuditEvent).where(AuditEvent.action.like("org.workflow_grant.%"))
                                .order_by(AuditEvent.id)))
    assert [e.action for e in events] == ["org.workflow_grant.revoked", "org.workflow_grant.added",
                                          "org.workflow_grant.added"]
    assert events[1].detail == {"role": "AUDITEE", "max_classification": "public"}


# ---------- the mailbox scopes screen (MVP-4 slice 12; R-138, R-142) ----------

UI_ACTIONS_MAILBOX_SCOPES = [
    ("GET", "/mailbox-scopes", None),
    ("POST", "/mailbox-scopes", {"owner_id": 0, "mailbox_ref": "eng_pm@fixture-org.example", "folders": ["Inbox"]}),
    ("POST", "/mailbox-scopes/{scope}/revoke", {}),
]


def _mailbox_scope(engine, users) -> int:
    """A scope over another person's mailbox that waits for its owner, granted by someone else."""
    from qms_os.models import MailboxScope
    with make_sessionmaker(engine)() as s:
        scope = MailboxScope(user_id=users["qa_head"], mailbox_ref="qa_head@fixture-org.example",
                             granted_by_id=users["ma"])
        s.add(scope)
        s.commit()
        return scope.id


def _scopes(engine) -> list[tuple[str, bool]]:
    """Every scope with whether it has been revoked."""
    from qms_os.models import MailboxScope
    with make_sessionmaker(engine)() as s:
        return [(x.mailbox_ref, x.revoked_at is not None)
                for x in s.scalars(select(MailboxScope).order_by(MailboxScope.id))]


@pytest.mark.parametrize(("method", "path", "body"), UI_ACTIONS_MAILBOX_SCOPES,
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_MAILBOX_SCOPES])
def test_mailbox_scope_actions_refused_without_the_permission_and_without_step_up(api, engine, method, path, body):
    url = path.format(scope=_mailbox_scope(engine, api.users))
    body = _body(body, {"person": api.users["eng_pm"]})
    before = _audit_count(engine)
    who = api.as_("eng_auditor")
    assert _send(who.c, who.h, method, url, body).status_code == 403
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    r = _send(oa.c, oa.h | {"X-Test-Step-Up": "stale"}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = _send(oa.c, {}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] != "step_up_required"
    for kind in ("agent", "telegram"):
        assert _send(oa.c, oa.h | {"X-Test-Principal-Kind": kind}, method, url, body).status_code == 403
    assert _audit_count(engine) == before and _scopes(engine) == [("qa_head@fixture-org.example", False)]
    assert _send(oa.c, oa.h, method, url, body).status_code == 200      # the same request, by who may send it


@pytest.mark.parametrize(("method", "path", "body"), [a for a in UI_ACTIONS_MAILBOX_SCOPES if a[0] != "GET"],
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_MAILBOX_SCOPES if m != "GET"])
def test_mailbox_scope_unsafe_actions_refused_without_or_with_a_wrong_csrf_token(engine, method, path, body):
    h = TA.Harness(engine)
    admin = h.bootstrap()
    viewer = h.onboard(admin, "viewer")
    _make_org_admin(engine, h.uid("viewer"))
    viewer.login()
    users = {name: h.uid(name) for name in ("qa_head", "ma", "eng_pm")}
    url = f"{ORG}{path.format(scope=_mailbox_scope(engine, users))}"
    body = _body(body, {"person": users["eng_pm"]})
    before = _audit_count(engine)
    for headers in ({}, {"X-QMS-CSRF": "not-the-session-token"}):
        assert viewer.c.request(method, url, json=body, headers=headers).status_code == 403
    assert _audit_count(engine) == before and _scopes(engine) == [("qa_head@fixture-org.example", False)]
    assert viewer.get(f"{ORG}/mailbox-scopes").status_code == 200


# ---------- guideline classification (R-80) ----------

UI_ACTIONS_CLASSIFICATION = [
    ("GET", "/workflow-guidelines", None),
    ("POST", "/workflow-guidelines/{guideline}/classification", {"classification": "confidential"}),
]


def _guideline(api, engine) -> int:
    from workflow_support import new_template

    from qms_os.models import WorkflowTemplate
    t = new_template(api, engine)
    with make_sessionmaker(engine)() as s:
        return s.get(WorkflowTemplate, t).guideline_id


def _classification(engine, guideline_id: int) -> str:
    from qms_os.models import WorkflowGuideline
    with make_sessionmaker(engine)() as s:
        return s.get(WorkflowGuideline, guideline_id).classification


@pytest.mark.parametrize(("method", "path", "body"), UI_ACTIONS_CLASSIFICATION,
                         ids=[f"{m} {p}" for m, p, _ in UI_ACTIONS_CLASSIFICATION])
def test_classification_actions_refused_without_the_permission_and_without_step_up(api, engine, method, path, body):
    g = _guideline(api, engine)
    url = path.format(guideline=g)
    before = _audit_count(engine)
    for who in ("eng_auditor", "ma", "qa_head"):                          # QMS roles and authors, no org admin
        c = api.as_(who)
        assert _send(c.c, c.h, method, url, body).status_code == 403, who
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    r = _send(oa.c, oa.h | {"X-Test-Step-Up": "stale"}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = _send(oa.c, {}, method, url, body)
    assert r.status_code == 401 and r.json()["reason"] != "step_up_required"
    for kind in ("agent", "telegram"):
        assert _send(oa.c, oa.h | {"X-Test-Principal-Kind": kind}, method, url, body).status_code == 403
    assert _audit_count(engine) == before
    assert _classification(engine, g) == "internal"


def test_classification_refused_without_or_with_a_wrong_csrf_token(api, engine):
    g = _guideline(api, engine)
    h = TA.Harness(engine)
    admin = h.bootstrap()
    viewer = h.onboard(admin, "viewer")
    _make_org_admin(engine, h.uid("viewer"))
    viewer.login()
    before = _audit_count(engine)
    for headers in ({}, {"X-QMS-CSRF": "not-the-session-token"}):
        r = viewer.c.request("POST", f"{ORG}/workflow-guidelines/{g}/classification",
                             json={"classification": "confidential"}, headers=headers)
        assert r.status_code == 403
    assert _audit_count(engine) == before and _classification(engine, g) == "internal"


def test_classification_rule_refusals_the_screen_shows(api, engine):
    """An unknown guideline is 404; an unknown value, an extra field or the value it already has is 422."""
    g = _guideline(api, engine)
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    url = f"{ORG}/workflow-guidelines/{g}/classification"
    before = _audit_count(engine)
    assert oa.post(f"{ORG}/workflow-guidelines/999999/classification", {"classification": "public"}
                   ).status_code == 404
    assert oa.post(url, {"classification": "secret"}).status_code == 422
    assert oa.post(url, {"classification": "public", "title": "x"}).status_code == 422
    assert oa.post(url, {}).status_code == 422
    r = oa.post(url, {"classification": "internal"})
    assert r.status_code == 422 and r.json()["detail"] == "the guideline is already internal"
    assert _audit_count(engine) == before and _classification(engine, g) == "internal"


def test_a_raised_classification_denies_reads_shows_on_the_preview_and_changes_no_digest(api, engine):
    """R-80: the org admin raises a guideline to confidential; every role whose workflow grant stops at internal then
    gets 404 (the same decide rule, R-75), the preview shows it denied, a baselined digest is unchanged and a proposed
    version is still approved with the digest its approver read. Audited with the values before and after."""
    from workflow_support import WF, approve, new_template, submitted

    from qms_os.models import WorkflowTemplate
    t = new_template(api, engine)
    v1 = submitted(api, t)
    assert approve(api, "ma", v1).status_code == 200
    v2 = submitted(api, t)
    with make_sessionmaker(engine)() as s:
        g = s.get(WorkflowTemplate, t).guideline_id
    _make_org_admin(engine, api.users["viewer"])
    oa = api.as_("viewer")
    readers = ("viewer", "md", "eng_auditor", "pur_head")
    for who in readers:
        assert api.as_(who).get(f"{WF}/versions/{v1['id']}").status_code == 200, who
    listed = {row["id"]: row for row in oa.get(f"{ORG}/workflow-guidelines").json()}
    assert listed[g]["classification"] == "internal" and listed[g]["title"] == "Synthetic process (fixture)"

    r = oa.post(f"{ORG}/workflow-guidelines/{g}/classification", {"classification": "confidential"})
    assert r.status_code == 200
    assert r.json() == {"id": g, "title": None, "department_id": listed[g]["department_id"],
                        "classification": "confidential", "active": True}      # the org admin no longer reads it
    for who in readers:
        c = api.as_(who)
        for url in (f"{WF}/guidelines/{g}", f"{WF}/templates/{t}", f"{WF}/versions/{v1['id']}"):
            assert c.get(url).status_code == 404, (who, url)
        assert g not in [row["id"] for row in c.get(f"{WF}/guidelines").json()]
        p = oa.get(f"{ORG}/access-preview/{api.users[who]}").json()
        assert g in p["denied"]["workflow"] and g not in p["readable"]["workflow"], who
    assert oa.post(f"{ORG}/workflow-grants", {"role": "MD", "max_classification": "confidential"}).status_code == 200
    assert api.as_("md").get(f"{WF}/versions/{v1['id']}").status_code == 200
    assert g in oa.get(f"{ORG}/access-preview/{api.users['md']}").json()["readable"]["workflow"]

    # no digest changes: the baselined digest is the same, and the approver's read digest still approves
    assert api.as_("md").get(f"{WF}/versions/{v1['id']}").json()["digest"] == v1["digest"]
    shown = api.as_("qa_head").get(f"{WF}/versions/{v2['id']}").json()   # proposed: the approver exception
    assert shown["digest"] == v2["digest"]
    r = approve(api, "qa_head", shown)
    assert r.status_code == 200 and r.json() == {"id": v2["id"], "status": "baselined"}
    with make_sessionmaker(engine)() as s:
        events = list(s.scalars(select(AuditEvent).where(AuditEvent.action == "org.workflow_guideline.classified")))
    assert [(e.entity_id, e.detail) for e in events] == [(g, {"before": "internal", "after": "confidential"})]

    # lowered again: the readers are back
    assert oa.post(f"{ORG}/workflow-guidelines/{g}/classification", {"classification": "internal"}).status_code == 200
    assert api.as_("viewer").get(f"{WF}/versions/{v1['id']}").status_code == 200
