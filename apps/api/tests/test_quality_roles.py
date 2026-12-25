"""Who becomes an author, Quality Manager, top management or head of a department (MVP-4 slice 13c; ADR 0012, OC-3 A;
R-159). Mode ``test``: synthetic people only. The structure and the helpers are ``tests/test_structure.py``'s; ``ma`` is
the fixture's Quality Manager, who holds nothing in it. What happens at the same moment, and the migration, are in
``tests/test_postgres.py``.

Points of R-159 and their tests: (a) *authors*; (b) *IT admin or Quality Manager*; (c) *roles*; (d) *directly under the
topmost position*; (e) *heads*; (f) ``test_one_person_may_be_org_admin_and_quality_manager``; (g) and (i) *the
operator*; (h) *taking away and coming back*.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
import test_auth as TA
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_answers import ax  # noqa: F401  (the fixture corpus, ingested)
from test_record_actions import _submitted_revision
from test_simulator import sim  # noqa: F401  (the app and client over the ingested corpus)
from test_skills import sk  # noqa: F401  (the skill registry fixture)
from test_structure import (  # noqa: F401  (org, pos and now are fixtures)
    ADMIN,
    ADMIN2,
    BASE,
    DOCUMENT,
    START,
    TOP,
    approve,
    cli,
    deputy_fields,
    done,
    events,
    holder_fields,
    mail,
    now,
    ok,
    org,
    pos,
    propose,
    refused,
    row,
    tree,
    version,
)

from qms_os.auth import service as AS
from qms_os.db import make_sessionmaker
from qms_os.models import ORG_ADMIN, AuditEvent, Department, OrgStructure, PlatformPermission, User, UserCredential
from qms_superadmin import access_segregation, review_org

ORG = "/api/v1/org"
PROFILES = "/api/v1/agent-role-profiles"
MA, HEAD = "ma", "it_head"


# ---------- helpers ----------

def person(engine, who: str) -> User:
    with make_sessionmaker(engine)() as s:
        return s.scalar(select(User).where(User.email == mail(who)))


def dept(engine, code: str) -> Department:
    with make_sessionmaker(engine)() as s:
        return s.scalar(select(Department).where(Department.code == code))


def write(engine, sql: str, **params) -> None:
    with make_sessionmaker(engine)() as s:
        s.execute(text(sql), params)
        s.commit()


def role_fields(engine, who: str, role: str) -> dict:
    u = person(engine, who)
    return {"person_id": u.id, "role": role, "current_role": u.role}


def head_fields(engine, who: str, code: str) -> dict:
    d = dept(engine, code)
    return {"department_id": d.id, "person_id": person(engine, who).id, "current_head_id": d.head_user_id}


def back_fields(engine, who: str) -> dict:
    u = person(engine, who)
    with make_sessionmaker(engine)() as s:
        ids = list(s.scalars(select(Department.id).where(Department.head_user_id == u.id, Department.active)))
    return {"person_id": u.id, "role": u.role, "department_ids": sorted(ids)}


def no_quality_manager(engine) -> None:
    write(engine, "update users set role = 'AUDITEE' where role = 'MA'")


def under_the_top(org, engine, pos, who: str = MA) -> None:  # noqa: F811
    """``who`` holds position D, directly under the topmost one."""
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users[who]))


def account_admin(engine, who: str) -> None:
    with make_sessionmaker(engine)() as s:
        u = s.scalar(select(User).where(User.email == mail(who)))
        s.add(UserCredential(user_id=u.id, status="active", totp_enrolled_at=START))
        s.flush()
        AS.grant_account_admin(s, mail(who))
        s.commit()


def last(engine, action: str) -> AuditEvent:
    with make_sessionmaker(engine)() as s:
        return s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id.desc())).first()


def state(engine) -> list:
    with make_sessionmaker(engine)() as s:
        return [[(u.id, u.role, u.active, u.platform_role) for u in s.scalars(select(User).order_by(User.id))],
                [(d.id, d.head_user_id, d.active) for d in s.scalars(select(Department).order_by(Department.id))]]


# ---------- (a) authors ----------

def test_org_admin_permission_alone_writes_nothing(sk):  # noqa: F811
    """``viewer`` is an org admin without a quality role; the same requests by MA are accepted."""
    with sk.session() as s:
        qa = s.scalar(select(Department.id).where(Department.code == "qa"))
        owner = s.scalar(select(User.id).where(User.email == mail("qa_head")))
    guideline = ("/api/v1/workflow/guidelines", {"title": "Guideline (fixture)", "department_id": qa})
    document = ("/api/v1/documents", {"doc_ref": "FXD-90", "title": "Document (fixture)", "owning_department_id": qa,
                                      "classification": "public"})
    profile = (PROFILES, {"profile_key": "project", "purpose": "Assist (fixture).", "max_classification": "public",
                          "skill_version_ids": []})
    skill = ("/api/v1/skills/versions", {
        "skill_key": "policy-reminder", "title": "Policy reminder (fixture)", "purpose": "Remind (fixture).",
        "process_owner_id": owner, "source_revision_id": sk.rev["FXD-05", "1"], "allowed_data_class": "public",
        "triggers": ["asked"], "prohibited_actions": ["approve"], "approval_points": ["the owner approves"],
        "tests": [{"question": "q", "expected": "e"}], "review_due": "2099-01-01"})
    for url, body in (guideline, document, profile, skill):
        r = sk.post("viewer", url, body)
        assert r.status_code == 403 and "org admin" not in r.json()["detail"], (url, r.text)
        assert sk.post("ma", url, body).status_code == 200, url
    submitted, _ = _submitted_revision(sk, "E")                               # nor reads somebody else's draft
    assert sk.get("viewer", f"/api/v1/documents/revisions/{submitted}").status_code == 404
    assert sk.get("ma", f"/api/v1/documents/revisions/{submitted}").status_code == 200


def test_a_heads_role_profile_is_approved_by_the_one_quality_manager(sk):  # noqa: F811
    """R-159 instead of R-150's org admin: a head writes, MA reviews and approves; no head reviews or approves."""
    with sk.session() as s:
        assert len(list(s.scalars(select(User.id).where(User.role == "MA")))) == 1
    body = {"profile_key": "project", "purpose": "Assist (fixture).", "max_classification": "public",
            "skill_version_ids": []}
    p = sk.post("eng_head", PROFILES, body).json()
    assert sk.get("hr_head", f"{PROFILES}/{p['id']}").json()["digest"] == p["digest"]
    for step in ("review", "approve"):
        url = f"{PROFILES}/{p['id']}/{step}"
        for who in ("eng_head", "hr_head"):
            r = sk.post(who, url, {"digest": p["digest"]})
            assert (r.status_code, r.json()["reason"]) == (403, "not_qualified"), (who, step)
        assert sk.post("ma", url, {"digest": p["digest"]}).status_code == 200, step
    assert sk.get("ma", f"{PROFILES}/{p['id']}").json()["approved_by_id"] == sk.users["ma"]


def test_a_quality_manager_who_is_also_a_head_is_refused_on_their_own_profile(sk):  # noqa: F811
    with sk.session() as s:
        s.execute(text("update departments set head_user_id = :u where code = 'qa'"), {"u": sk.users["ma"]})
        s.commit()
    p = sk.post("ma", PROFILES, {"profile_key": "project", "purpose": "Assist (fixture).",
                                 "max_classification": "public", "skill_version_ids": []}).json()
    r = sk.post("ma", f"{PROFILES}/{p['id']}/review", {"digest": p["digest"]})
    assert (r.status_code, r.json()["reason"]) == (403, "self")
    assert sk.post("viewer", f"{PROFILES}/{p['id']}/review", {"digest": p["digest"]}).status_code == 200
    r = sk.post("ma", f"{PROFILES}/{p['id']}/approve", {"digest": p["digest"]})
    assert (r.status_code, r.json()["reason"]) == (403, "self")


@pytest.mark.parametrize("gone", ["update departments set head_user_id = null where code = 'hrd'",
                                  "update departments set active = false where code = 'hrd'"])
def test_only_the_active_head_of_an_active_department_writes_or_reads_a_profile(sk, gone):  # noqa: F811
    body = {"profile_key": "project", "purpose": "Assist (fixture).", "max_classification": "public",
            "skill_version_ids": []}
    p = sk.post("hr_head", PROFILES, body).json()
    with sk.session() as s:
        s.execute(text(gone))
        s.commit()
    assert sk.post("hr_head", PROFILES, body).status_code == 403
    assert sk.get("hr_head", f"{PROFILES}/{p['id']}").status_code == 404 and sk.get("hr_head", PROFILES).json() == []


# ---------- (b) IT admin or Quality Manager, never both ----------

def test_the_quality_manager_never_becomes_account_admin(org, engine):  # noqa: F811
    with pytest.raises(AS.RuleViolation, match="R-159"):
        account_admin(engine, MA)
    assert person(engine, MA).platform_role == "none"


def test_the_first_admin_route_refuses_the_quality_manager(engine):
    h = TA.Harness(engine)
    with pytest.raises(AS.RuleViolation, match="R-159"):
        h.bootstrap(email=mail(MA))
    assert (person(engine, MA).platform_role, person(engine, MA).role) == ("none", "MA")
    h.bootstrap(email=mail("viewer"))
    assert person(engine, "viewer").platform_role == "account_admin"


def test_an_account_admin_never_becomes_quality_manager(org, engine, pos):  # noqa: F811
    no_quality_manager(engine)
    under_the_top(org, engine, pos, HEAD)
    account_admin(engine, HEAD)
    refused(propose(org, "give_role", **role_fields(engine, HEAD, "MA")), 409, "separate_roles")
    code, out = cli(engine, "set-role", mail(HEAD), "--role", "MA")
    assert code == 1 and "account admin" in out and person(engine, HEAD).role == "AUDITEE"
    done(org, engine, "give_role", **role_fields(engine, HEAD, "MD"))          # (b) is about the Quality Manager only


def test_account_admin_given_between_proposal_and_approval_is_seen(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos, HEAD)
    c = ok(propose(org, "give_role", **role_fields(engine, HEAD, "MA")))
    account_admin(engine, HEAD)
    refused(approve(org, engine, c), 409, "separate_roles")
    assert person(engine, HEAD).role == "AUDITEE"


def test_the_operator_refuses_it_before_there_is_a_structure(api, engine, now):  # noqa: F811
    no_quality_manager(engine)
    account_admin(engine, HEAD)
    code, out = cli(engine, "set-role", mail(HEAD), "--role", "MA")
    assert code == 1 and "cannot be both account admin and Quality Manager" in out        # before the database says it
    assert person(engine, HEAD).role == "AUDITEE"


@pytest.mark.parametrize("sql", [
    "update users set platform_role = 'account_admin' where role = 'MA'",
    "update users set role = 'MA' where platform_role = 'account_admin'",
    "update users set role = 'MA', platform_role = 'account_admin' where role = 'VIEWER'",
    "insert into users (name, email, role, trained_auditor, platform_role) values ('Fixture N', "
    "'n@fixture-org.example', 'MA', false, 'account_admin')"])
def test_the_database_refuses_a_person_who_becomes_both(api, engine, sql):
    write(engine, "update users set platform_role = 'account_admin' where email = :e", e=mail(HEAD))
    before = state(engine)
    with pytest.raises(DBAPIError, match="R-159"):
        write(engine, sql)
    assert state(engine) == before


def _both_from_before(engine) -> int:
    """As in data older than the rule: the row is written without the trigger, which is then put back."""
    pg = engine.dialect.name == "postgresql"
    with engine.begin() as c:
        kept = None if pg else c.scalar(text("select sql from sqlite_master where name = 'users_it_or_quality_change'"))
        c.execute(text("alter table users disable trigger users_it_or_quality_change" if pg
                       else "drop trigger users_it_or_quality_change"))
        c.execute(text("update users set platform_role = 'account_admin' where email = :e"), {"e": mail(MA)})
        c.execute(text("alter table users enable trigger users_it_or_quality_change" if pg else kept))
    return person(engine, MA).id


def test_a_person_who_was_both_stays_so_is_listed_and_can_be_put_right(api, engine):
    uid = _both_from_before(engine)

    def found() -> bool:
        with make_sessionmaker(engine)() as s:
            return f"person {uid} is both account admin and Quality Manager" in "\n".join(access_segregation.review(s))
    assert found()
    write(engine, "update users set name = 'Fixture renamed' where id = :i", i=uid)          # other fields still change
    write(engine, "update users set role = 'AUDITEE' where id = :i", i=uid)
    assert not found()
    with pytest.raises(DBAPIError, match="R-159"):
        write(engine, "update users set role = 'MA' where id = :i", i=uid)                    # and not back again


# ---------- (c) roles: proposed and approved; the direct routes ----------

def test_a_role_is_proposed_by_an_org_admin_and_approved_by_the_topmost_holder(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos, HEAD)
    c = ok(propose(org, "give_role", **role_fields(engine, HEAD, "MA")))
    assert person(engine, HEAD).role == "AUDITEE" and c["position_id"] is None
    refused(approve(org, engine, c, ADMIN), 403, None)                        # an org admin holds no position
    refused(approve(org, engine, c, "eng_head"), 403, "not_topmost_holder")
    refused(approve(org, engine, c, digest="0" * 64), 409, "digest_mismatch")
    refused(approve(org, engine, c, expected_version=1), 409, "stale_version")
    before = version(engine)
    ok(approve(org, engine, c))
    assert person(engine, HEAD).role == "MA" and version(engine) == before + 1
    e = last(engine, "org.person.updated")
    assert (e.actor_id, e.entity, e.entity_id, e.detail) == (org.users[TOP], "person", org.users[HEAD],
                                                             {"role": "MA", "change_id": c["id"]})
    refused(approve(org, engine, c), 409, "wrong_state")
    done(org, engine, "give_role", **role_fields(engine, "hr_head", "MD"))      # top management needs no position
    assert person(engine, "hr_head").role == "MD"


def test_a_rejected_role_changes_nobody(org, engine):  # noqa: F811
    c = ok(propose(org, "give_role", **role_fields(engine, "hr_head", "MD")))
    ok(org.as_(TOP).post(f"{BASE}/changes/{c['id']}/reject", {"digest": c["digest"], "reason": "No (fixture)"}))
    assert person(engine, "hr_head").role == "AUDITEE"


@pytest.mark.parametrize("role", ["MA", "MD"])
def test_the_direct_routes_give_neither_role(org, engine, role):  # noqa: F811
    a, u, before = org.as_(ADMIN), org.users["eng_auditor"], state(engine)
    refused(a.patch(f"{ORG}/people/{u}", {"role": role}), 403, "needs_approval")
    e = last(engine, "org.person.refused")
    assert (e.actor_id, e.entity_id, e.detail) == (org.users[ADMIN], u, {"reason": "needs_approval"})
    refused(a.patch(f"{ORG}/people/{u}", {"role": role, "name": "Fixture X"}), 403, "needs_approval")
    refused(a.post(f"{ORG}/people", {"name": "Fixture N", "email": mail("n"), "role": role}), 403, "needs_approval")
    other = {"MA": TOP, "MD": MA}[role]                                       # from the one role to the other as well
    refused(a.patch(f"{ORG}/people/{org.users[other]}", {"role": role}), 403, "needs_approval")
    assert state(engine) == before


def test_other_roles_and_other_fields_stay_with_one_org_admin(org, engine):  # noqa: F811
    a = org.as_(ADMIN)
    assert ok(a.patch(f"{ORG}/people/{org.users['eng_auditor']}", {"role": "AUDITEE"}))["role"] == "AUDITEE"
    r = ok(a.patch(f"{ORG}/people/{org.users[MA]}", {"role": "MA", "trained_auditor": True}))   # the role unchanged
    assert (r["role"], r["trained_auditor"]) == ("MA", True)


def test_without_a_structure_the_refusal_says_why(api, engine, now):  # noqa: F811
    with make_sessionmaker(engine)() as s:
        s.add(PlatformPermission(user_id=api.users[ADMIN], permission=ORG_ADMIN))
        s.commit()
    write(engine, "update users set active = false where email = :e", e=mail("hr_head"))
    a, u, qa = api.as_(ADMIN), api.users, dept(engine, "qa").id
    for r in (a.patch(f"{ORG}/people/{u['eng_pm']}", {"role": "MA"}),
              a.post(f"{ORG}/people", {"name": "Fixture N", "email": mail("n"), "role": "MD"}),
              a.post(f"{ORG}/people/{u['hr_head']}/reactivate"),
              a.post(f"{ORG}/departments", {"code": "lab", "name": "Lab", "head_user_id": u["eng_pm"]}),
              a.patch(f"{ORG}/departments/{qa}", {"head_user_id": u["eng_pm"]})):
        refused(r, 403, "no_structure")
        assert "There is no structure yet" in r.json()["detail"] and "operator" in r.json()["detail"]
    for kind, f in (("give_role", role_fields(engine, "eng_pm", "MD")), ("name_head", head_fields(engine, "ma", "qa"))):
        r = propose(api, kind, **f)
        assert r.status_code == 422 and "no structure yet" in r.json()["detail"]


def test_nobody_proposes_or_approves_a_change_about_themselves(org, engine, pos):  # noqa: F811
    refused(propose(org, "give_role", **role_fields(engine, ADMIN, "MD")), 403, "names_self")
    refused(propose(org, "name_head", **head_fields(engine, ADMIN, "qa")), 403, "names_self")
    write(engine, "update users set role = 'AUDITEE' where email = :e", e=mail(TOP))
    for kind, f in (("give_role", role_fields(engine, TOP, "MD")), ("name_head", head_fields(engine, TOP, "qa"))):
        c = ok(propose(org, kind, **f))
        refused(approve(org, engine, c), 403, "names_self")
        ok(org.as_(TOP).post(f"{BASE}/changes/{c['id']}/reject", {"digest": c["digest"], "reason": "x"}))
    assert person(engine, TOP).role == "AUDITEE" and dept(engine, "qa").head_user_id == org.users["qa_head"]


def test_a_proposer_who_lost_the_permission_and_a_record_that_changed_are_refused(org, engine):  # noqa: F811
    c = ok(propose(org, "give_role", ADMIN2, **role_fields(engine, "hr_head", "MD")))
    ok(org.as_(ADMIN).patch(f"{ORG}/people/{org.users['hr_head']}", {"role": "AUDITOR"}))
    refused(approve(org, engine, c), 409, "conflict")
    c = ok(propose(org, "give_role", ADMIN2, **role_fields(engine, "hr_head", "MD")))
    write(engine, "update platform_permissions set revoked_at = granted_at where user_id = :u", u=org.users[ADMIN2])
    refused(approve(org, engine, c), 409, "proposer_not_allowed")
    write(engine, "update users set active = false where email = :e", e=mail("hr_head"))
    refused(propose(org, "give_role", **role_fields(engine, "hr_head", "MD")), 422, "conflict")
    assert person(engine, "hr_head").role == "AUDITOR"


@pytest.mark.parametrize("kind, fields", [
    ("give_role", {"person_id": 1, "role": "AUDITOR", "current_role": "VIEWER"}),
    ("give_role", {"person_id": 1, "role": "MD", "current_role": "OWNER"}),
    ("give_role", {"person_id": 1, "role": "MD"}), ("give_role", {"person_id": 0, "role": "MD", "current_role": "MA"}),
    ("name_head", {"department_id": None, "person_id": 1, "current_head_id": None}),
    ("name_head", {"department_id": 1, "person_id": 1}),
    ("reactivate_person", {"person_id": 1, "role": "MA", "department_ids": None}),
    ("reactivate_person", {"person_id": 1, "role": "MA", "department_ids": ["1"]}),
    ("reactivate_department", {"department_id": 1, "person_id": None})])
def test_a_malformed_change_about_a_person_is_refused(org, engine, kind, fields):  # noqa: F811
    assert propose(org, kind, **fields).status_code == 422 and len(events(engine)) == 1


# ---------- (d) the Quality Manager's position reports directly to the topmost one ----------

def test_the_role_needs_a_position_directly_under_the_topmost_one(org, engine, pos):  # noqa: F811
    for who in ("hr_head", "eng_pm", TOP):                                    # none at all; under B; the topmost itself
        refused(propose(org, "give_role", **role_fields(engine, who, "MA")), 409, "not_under_topmost")
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["eng_pm"]))          # one good, one not
    refused(propose(org, "give_role", **role_fields(engine, "eng_pm", "MA")), 409, "not_under_topmost")
    done(org, engine, "give_role", **role_fields(engine, "eng_head", "MA"))                    # B is directly under T


def test_a_position_held_only_from_later_on_is_not_enough(org, engine, pos):  # noqa: F811
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["hr_head"], starts_on="2026-03-20"))
    refused(propose(org, "give_role", **role_fields(engine, "hr_head", "MA")), 409, "not_under_topmost")


def test_a_position_that_moved_or_ended_before_the_approval_is_seen(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos, "hr_head")
    c = ok(propose(org, "give_role", **role_fields(engine, "hr_head", "MA")))
    done(org, engine, "move_position", ADMIN2, position_id=pos["d"], above_id=pos["b"])
    refused(approve(org, engine, c), 409, "not_under_topmost")
    assert person(engine, "hr_head").role == "AUDITEE"


def test_the_quality_managers_position_does_not_move_from_under_the_topmost_one(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos)
    refused(propose(org, "move_position", position_id=pos["d"], above_id=pos["b"]), 409, "not_under_topmost")
    done(org, engine, "move_position", position_id=pos["c"], above_id=pos["d"])                 # under theirs is fine


def test_a_move_proposed_before_the_role_was_given_is_refused_when_approved(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos, "hr_head")
    c = ok(propose(org, "move_position", position_id=pos["d"], above_id=pos["b"]))
    done(org, engine, "give_role", **role_fields(engine, "hr_head", "MA"))
    refused(approve(org, engine, c), 409, "not_under_topmost")


def test_a_later_holding_by_the_quality_manager_also_keeps_the_position_there(org, engine, pos):  # noqa: F811
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users[MA], starts_on="2026-03-20"))
    refused(propose(org, "move_position", position_id=pos["d"], above_id=pos["b"]), 409, "not_under_topmost")


def test_the_quality_manager_gets_only_positions_directly_under_the_topmost_one(org, engine, pos):  # noqa: F811
    refused(propose(org, "add_holder", **holder_fields(pos["c"], org.users[MA], replaces=True)), 409,
            "not_under_topmost")
    refused(propose(org, "add_holder", **holder_fields(pos["c"], org.users[MA], starts_on="2026-04-01")), 409,
            "overlap")
    under_the_top(org, engine, pos)
    done(org, engine, "add_deputy", **deputy_fields(pos["c"], org.users[MA]))       # standing in is not holding


def test_a_quality_manager_who_stood_elsewhere_before_the_rule_is_put_right_by_a_move(org, engine, pos):  # noqa: F811
    write(engine, "update users set role = 'MA' where email = :e", e=mail("eng_pm"))                # C is under B
    done(org, engine, "move_position", position_id=pos["c"], above_id=pos["t"])
    with make_sessionmaker(engine)() as s:
        assert not [f for f in access_segregation.review(s) if f"person {org.users['eng_pm']} is Quality" in f]


def test_the_rule_is_for_the_quality_manager_only(org, engine, pos):  # noqa: F811
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users["hr_head"]))
    done(org, engine, "move_position", position_id=pos["d"], above_id=pos["b"])
    done(org, engine, "give_role", **role_fields(engine, "hr_head", "MD"))


def test_the_review_lists_a_quality_manager_who_stands_elsewhere(org, engine, pos):  # noqa: F811
    def found() -> list[str]:
        with make_sessionmaker(engine)() as s:
            return [f for f in access_segregation.review(s) if "Quality Manager" in f]
    assert len(found()) == 1 and f"person {org.users[MA]} is Quality Manager (MA) and holds no position" in found()[0]
    before = person(engine, MA).role
    write(engine, "update users set role = 'MA' where email = :e", e=mail("eng_pm"))              # as in older data
    assert any(f"person {org.users['eng_pm']}" in f and f"position {pos['c']}" in f for f in found())
    under_the_top(org, engine, pos)
    assert [f for f in found() if f"person {org.users[MA]} " in f] == [] and before == person(engine, MA).role


# ---------- (e) heads ----------

def test_a_head_is_proposed_and_approved(org, engine):  # noqa: F811
    qa = dept(engine, "qa")
    c = ok(propose(org, "name_head", **head_fields(engine, "eng_pm", "qa")))
    assert c["fields"]["current_head_id"] == qa.head_user_id == dept(engine, "qa").head_user_id
    ok(approve(org, engine, c))
    assert dept(engine, "qa").head_user_id == org.users["eng_pm"]
    e = last(engine, "org.department.updated")
    assert (e.actor_id, e.entity_id, e.detail) == (org.users[TOP], qa.id,
                                                   {"head_user_id": org.users["eng_pm"], "change_id": c["id"]})
    out = ok(org.as_(TOP).get(f"{BASE}/changes"))
    assert set(out["people"]) >= {str(qa.head_user_id), str(org.users["eng_pm"])} and str(qa.id) in out["departments"]


def test_the_direct_routes_name_no_head(org, engine):  # noqa: F811
    a, qa, before = org.as_(ADMIN), dept(engine, "qa").id, state(engine)
    for who in (ADMIN, "eng_pm"):                                             # themselves, or another person
        refused(a.patch(f"{ORG}/departments/{qa}", {"head_user_id": org.users[who]}), 403, "needs_approval")
        refused(a.post(f"{ORG}/departments", {"code": "lab", "name": "Lab", "head_user_id": org.users[who]}), 403,
                "needs_approval")
    assert last(engine, "org.department.refused").detail == {"reason": "needs_approval"}
    assert state(engine) == before
    ok(a.patch(f"{ORG}/departments/{qa}", {"name": "Quality", "head_user_id": org.users["qa_head"]}))    # unchanged


def test_a_head_that_changed_or_an_inactive_department_or_person_is_refused(org, engine):  # noqa: F811
    c = ok(propose(org, "name_head", **head_fields(engine, "eng_pm", "qa")))
    ok(org.as_(ADMIN).patch(f"{ORG}/departments/{dept(engine, 'qa').id}", {"head_user_id": None}))
    refused(approve(org, engine, c), 409, "conflict")
    assert dept(engine, "qa").head_user_id is None
    refused(propose(org, "name_head", **head_fields(engine, "eng_head", "eng")), 409, "conflict")       # already
    f = head_fields(engine, "eng_pm", "hrd")
    write(engine, "update departments set active = false where code = 'hrd'")
    refused(propose(org, "name_head", **f), 409, "conflict")
    refused(propose(org, "name_head", **{**f, "department_id": 9999}), 422, "conflict")
    refused(propose(org, "name_head", **{**f, "person_id": 9999}), 422, "conflict")


# ---------- (f) ----------

def test_one_person_may_be_org_admin_and_quality_manager(org, engine, pos):  # noqa: F811
    under_the_top(org, engine, pos, ADMIN2)
    done(org, engine, "give_role", **role_fields(engine, ADMIN2, "MA"))
    ok(propose(org, "set_limits", ADMIN2, step_limit_days=3, use_limit_days=7, working_week="1111100",
               time_zone="UTC"))


# ---------- (h) taking away, and coming back ----------

def test_one_org_admin_takes_a_role_or_a_department_away_alone(org, engine):  # noqa: F811
    a = org.as_(ADMIN)
    assert ok(a.patch(f"{ORG}/people/{org.users[MA]}", {"role": "AUDITEE"}))["role"] == "AUDITEE"
    assert ok(a.patch(f"{ORG}/people/{org.users[TOP]}", {"role": "VIEWER"}))["role"] == "VIEWER"
    assert ok(a.patch(f"{ORG}/departments/{dept(engine, 'qa').id}", {"head_user_id": None}))["head_user_id"] is None
    refused(a.patch(f"{ORG}/people/{org.users[MA]}", {"role": "MA"}), 403, "needs_approval")          # not back alone


@pytest.mark.parametrize("who, role", [(MA, "MA"), ("hr_head", "MD"), ("hr_head", "AUDITEE")])
def test_a_reactivation_that_brings_a_role_or_a_department_back_is_approved(org, engine, pos, who, role):  # noqa: F811
    under_the_top(org, engine, pos, who)
    write(engine, "update users set role = :r where email = :e", r=role, e=mail(who))
    a, uid = org.as_(ADMIN), org.users[who]
    ok(a.post(f"{ORG}/people/{uid}/deactivate"))
    refused(a.post(f"{ORG}/people/{uid}/reactivate"), 403, "needs_approval")
    f = back_fields(engine, who)
    assert f["role"] == role and len(f["department_ids"]) == (who == "hr_head")
    refused(propose(org, "reactivate_person", **{**f, "role": "VIEWER"}), 409, "conflict")    # must say what comes back
    refused(propose(org, "reactivate_person", **{**f, "department_ids": [9999]}), 409, "conflict")
    c = ok(propose(org, "reactivate_person", **f))
    assert not person(engine, who).active
    ok(approve(org, engine, c))
    assert person(engine, who).active and last(engine, "org.person.reactivated").detail == {"change_id": c["id"]}
    refused(propose(org, "reactivate_person", **f), 409, "conflict")                          # already active


def test_anybody_else_is_reactivated_by_one_org_admin(org, engine):  # noqa: F811
    a, uid = org.as_(ADMIN), org.users["eng_auditor"]
    ok(a.post(f"{ORG}/people/{uid}/deactivate"))
    refused(propose(org, "reactivate_person", **back_fields(engine, "eng_auditor")), 409, "conflict")
    assert ok(a.post(f"{ORG}/people/{uid}/reactivate"))["active"] is True
    write(engine, "update departments set active = false where code = 'hrd'")       # head of an inactive department:
    write(engine, "update users set active = false where email = :e", e=mail("hr_head"))         # nothing comes back
    assert ok(a.post(f"{ORG}/people/{org.users['hr_head']}/reactivate"))["active"] is True


def test_a_quality_manager_comes_back_only_to_a_position_under_the_topmost_one(org, engine, pos):  # noqa: F811
    ok(org.as_(ADMIN).post(f"{ORG}/people/{org.users[MA]}/deactivate"))
    refused(propose(org, "reactivate_person", **back_fields(engine, MA)), 409, "not_under_topmost")
    ok(org.as_(ADMIN).patch(f"{ORG}/people/{org.users[MA]}", {"role": "AUDITEE"}))        # the open way round
    ok(org.as_(ADMIN).post(f"{ORG}/people/{org.users[MA]}/reactivate"))


def test_a_deactivated_person_is_not_reactivated_by_their_own_proposal(org, engine, pos):  # noqa: F811
    write(engine, "update users set active = false, role = 'MD' where email = :e", e=mail(ADMIN2))
    f = back_fields(engine, ADMIN2)
    refused(propose(org, "reactivate_person", ADMIN2, **f), 403, None)
    done(org, engine, "reactivate_person", **f)


def test_a_department_with_a_head_is_reactivated_with_an_approval(org, engine):  # noqa: F811
    write(engine, "update departments set active = false where code in ('hrd', 'mkt')")
    a, hrd, mkt = org.as_(ADMIN), dept(engine, "hrd"), dept(engine, "mkt")
    refused(a.post(f"{ORG}/departments/{hrd.id}/reactivate"), 403, "needs_approval")
    wrong = {"department_id": hrd.id, "person_id": org.users["eng_pm"]}
    refused(propose(org, "reactivate_department", **wrong), 409, "conflict")
    c = ok(propose(org, "reactivate_department", department_id=hrd.id, person_id=hrd.head_user_id))
    ok(approve(org, engine, c))
    assert dept(engine, "hrd").active and last(engine, "org.department.reactivated").detail == {"change_id": c["id"]}
    refused(propose(org, "reactivate_department", department_id=hrd.id, person_id=hrd.head_user_id), 409, "conflict")
    ok(a.patch(f"{ORG}/departments/{mkt.id}", {"head_user_id": None}))              # without its head: alone
    assert ok(a.post(f"{ORG}/departments/{mkt.id}/reactivate"))["active"] is True


# ---------- (g) the operator ----------

def test_the_operator_sets_the_first_ones_before_there_is_a_structure(api, engine, now):  # noqa: F811
    assert cli(engine, "set-role", mail("hr_head"), "--role", "MA")[0] == 1                     # there is one already
    write(engine, "update users set role = 'AUDITEE' where role in ('MA', 'MD')")
    assert cli(engine, "set-role", mail("hr_head"), "--role", "MA", answer="y") == (1, "Nothing was changed.")
    code, out = cli(engine, "set-role", mail("hr_head"), "--role", "MA")
    assert code == 0 and out.startswith("Done.") and person(engine, "hr_head").role == "MA"
    e = last(engine, "org.person.role_set")
    assert (e.actor_id, e.actor_kind, e.channel, e.entity, e.entity_id) == (None, "operator", "cli", "person",
                                                                            api.users["hr_head"])
    assert e.detail == {"old_role": "AUDITEE", "role": "MA"}
    assert cli(engine, "set-role", mail("eng_pm"), "--role", "MD")[0] == 0
    for who, role in (("it_head", "MA"), ("it_head", "MD"), ("hr_head", "MA"), ("nobody", "MD")):
        assert cli(engine, "set-role", mail(who), "--role", role)[0] == 1
        e = events(engine)[-1]
        assert (e.action, e.actor_kind, e.detail["attempted"]) == ("org.structure.refused", "operator", "set-role")
    with pytest.raises(SystemExit):
        cli(engine, "set-role", mail("it_head"), "--role", "AUDITOR")


def test_with_a_structure_the_first_quality_manager_stands_under_the_topmost_one(org, engine, pos):  # noqa: F811
    no_quality_manager(engine)
    code, out = cli(engine, "set-role", mail("hr_head"), "--role", "MA")
    assert code == 1 and "directly" in out
    under_the_top(org, engine, pos, "hr_head")
    assert cli(engine, "set-role", mail("hr_head"), "--role", "MA")[0] == 0 and person(engine, "hr_head").role == "MA"


def test_the_topmost_holders_own_role_is_the_operators(org, engine):  # noqa: F811
    write(engine, "update users set role = 'MD' where email = :e", e=mail("hr_head"))
    ok(org.as_(ADMIN).patch(f"{ORG}/people/{org.users[TOP]}", {"role": "VIEWER"}))
    assert cli(engine, "set-role", mail("it_head"), "--role", "MD")[0] == 1            # hr_head has it: not the first
    assert cli(engine, "set-role", mail(TOP), "--role", "MD")[0] == 0 and person(engine, TOP).role == "MD"
    assert cli(engine, "set-role", mail(TOP), "--role", "MA")[0] == 1 and person(engine, TOP).role == "MD"


def test_an_inactive_person_gets_no_first_role(api, engine, now):  # noqa: F811
    write(engine, "update users set role = 'AUDITEE' where role = 'MD'")
    write(engine, "update users set active = false where email = :e", e=mail("hr_head"))
    code, out = cli(engine, "set-role", mail("hr_head"), "--role", "MD")
    assert code == 1 and "active person" in out and person(engine, "hr_head").role == "AUDITEE"


def test_an_inactive_person_gets_nothing_from_the_operator(org, engine):  # noqa: F811
    write(engine, "update users set active = false where email in (:a, :b)", a=mail(TOP), b=mail(MA))
    for args in (("set-role", mail(TOP), "--role", "MA"), ("set-role", mail("nobody"), "--role", "MA"),
                 ("set-head", mail(TOP), "--department", "qa")):
        assert cli(engine, *args)[0] == 1


def test_the_operator_names_only_the_topmost_holder_head(org, engine):  # noqa: F811
    qa = dept(engine, "qa")
    for who in ("eng_pm", "eng_head", MA, ADMIN):                             # another position or a permission
        code, out = cli(engine, "set-head", mail(who), "--department", "qa")
        assert code == 1 and "only the holder of the topmost position" in out
        assert events(engine)[-1].detail == {"attempted": "set-head", "reason": "rule"}
    assert dept(engine, "qa").head_user_id == qa.head_user_id
    assert cli(engine, "set-head", mail(TOP), "--department", "qa")[0] == 0
    e = last(engine, "org.department.head_set")
    assert (e.actor_id, e.actor_kind, e.channel, e.entity_id) == (None, "operator", "cli", qa.id)
    assert e.detail == {"old_head_user_id": qa.head_user_id, "head_user_id": org.users[TOP]}
    assert dept(engine, "qa").head_user_id == org.users[TOP]
    assert cli(engine, "set-head", mail(TOP), "--department", "qa")[0] == 1                       # already
    write(engine, "update departments set active = false where code = 'hrd'")
    for code_ in ("hrd", "zz"):
        assert cli(engine, "set-head", mail(TOP), "--department", code_)[0] == 1


def test_without_a_structure_the_operator_names_no_head(api, engine, now):  # noqa: F811
    code, out = cli(engine, "set-head", mail(TOP), "--department", "qa")
    assert code == 1 and "no structure yet" in out and dept(engine, "qa").head_user_id == api.users["qa_head"]


def test_a_former_topmost_holder_is_an_ordinary_person_to_the_operator(org, engine):  # noqa: F811
    assert cli(engine, "top-holder", mail("hr_head"))[0] == 0
    assert cli(engine, "set-head", mail(TOP), "--department", "qa")[0] == 1
    assert cli(engine, "set-head", mail("hr_head"), "--department", "qa")[0] == 0


def test_the_first_structure_puts_the_quality_manager_directly_under_the_top(api, engine, now, tmp_path):  # noqa: F811
    f = tmp_path / "structure.json"
    for key, expected in (("t", 1), ("c", 1), ("d", 0)):
        d = json.loads(json.dumps(DOCUMENT))
        next(p for p in d["positions"] if p["key"] == key)["holder"] = mail(MA)
        f.write_text(json.dumps(d), encoding="utf-8")
        code, out = cli(engine, "first-structure", "--file", str(f))
        assert code == expected and ("directly" in out) == bool(expected), (key, out)
        with make_sessionmaker(engine)() as s:
            assert (s.get(OrgStructure, 1) is None) == bool(expected)


# ---------- (i) a new topmost position ----------

def test_a_new_topmost_position_takes_the_quality_managers_position_with_it(org, engine, pos, now):  # noqa: F811
    under_the_top(org, engine, pos)
    done(org, engine, "add_position", title="Position E", department_id=None, above_id=pos["d"], step_limit_days=None)
    now.at += timedelta(hours=1)
    assert cli(engine, "top-holder", mail(MA))[0] == 1                        # never the topmost position itself
    assert cli(engine, "new-top", "--title", "Position V", "--holder", mail(MA))[0] == 1
    assert cli(engine, "new-top", "--title", "Position V", "--holder", mail("hr_head"))[0] == 0
    t = tree(org)
    assert t["v"]["topmost"] and t["d"]["above_id"] == t["t"]["above_id"] == t["v"]["id"]
    assert t["b"]["above_id"] == t["t"]["id"] and t["e"]["above_id"] == t["d"]["id"]          # the others stay
    assert events(engine)[-1].detail["moved_position_ids"] == [pos["d"]]
    lines = ok(org.as_(ADMIN).get(f"{BASE}/positions/{pos['d']}"))["lines"]
    assert [ln["state"] for ln in lines] == ["ended", "current"]
    refused(propose(org, "move_position", position_id=pos["d"], above_id=pos["t"]), 409, "not_under_topmost")


def test_a_new_topmost_position_also_takes_a_position_held_from_later_on(org, engine, pos):  # noqa: F811
    done(org, engine, "add_holder", **holder_fields(pos["d"], org.users[MA], starts_on="2026-03-20"))
    assert cli(engine, "new-top", "--title", "Position V", "--holder", mail("hr_head"))[0] == 0
    assert tree(org)["d"]["above_id"] == tree(org)["v"]["id"]


# ---------- audit, reviews ----------

def test_a_refusal_about_a_person_is_audited_with_ids_only(org, engine):  # noqa: F811
    refused(propose(org, "give_role", **role_fields(engine, "hr_head", "MA")), 409, "not_under_topmost")
    e = events(engine)[-1]
    assert (e.entity, e.entity_id, e.detail) == ("person", org.users["hr_head"], {"reason": "not_under_topmost",
                                                                                  "attempted": "propose"})
    refused(propose(org, "name_head", **head_fields(engine, "qa_head", "qa")), 409, "conflict")
    assert (events(engine)[-1].entity, events(engine)[-1].entity_id) == ("department", dept(engine, "qa").id)
    with make_sessionmaker(engine)() as s:
        written = json.dumps([x.detail for x in s.scalars(select(AuditEvent))])
    assert "Fixture" not in written and "@" not in written


def test_the_organisation_review_names_the_way_to_a_head(api, engine):
    write(engine, "update departments set head_user_id = null where code = 'qa'")
    with make_sessionmaker(engine)() as s:
        out = "\n".join(review_org.review(s))
    assert "has no head -> propose one (POST /api/v1/org/structure/changes, kind name_head" in out and row
