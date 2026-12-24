"""Review and approve actions on the admin web's record screens (MVP-3 slice 8; ADR 0010 (h); R-112 B, R-123).
Synthetic fixtures only (FXD-01 to FXD-07, ``fixture-org.example``); application clock 2026-12-01.

Exit criterion (ADR 0010, *Slices*, row 8), backend part: "The actions call the existing routes with a fresh step-up;
... the author's own action is refused by the server (`self`) and shown as refused". The screens send six requests,
each to a route that already existed (MVP-2, R-86, R-101): approve a submitted revision, approve a proposed
obsoletion, review and approve a skill version, review and approve a role profile. Nothing about who may act changed;
these tests pin down, for exactly those six routes:

- each one depends on ``step_up_user``: without a fresh step-up it is 401 ``step_up_required`` and nothing changes;
  with one, the qualified person's request with the digest shown succeeds;
- every refusal the server decides (``self``, ``not_qualified``, ``delegation``, ``digest_mismatch``) is audited as
  before and, new in R-123, carries its reason code in the response body as well as the message, so that the screen
  can show which refusal it was; nothing changes;
- a record the caller may not read is still the 404 of a missing record, with no reason and no refusal event;
- no other audited refusal makes its reason public (an org admin enrolling an agent for themselves, also ``self``).

The screens' own checks are in ``apps/admin-web/src/records.test.tsx`` and ``apps/admin-web/e2e/recordActions.spec.ts``.
Also run on PostgreSQL from ``tests/test_postgres.py``."""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select, update
from test_answers import ax  # noqa: F401  (the fixture corpus, ingested; see test_answers.py)
from test_org_admin import _make_org_admin
from test_simulator import sim  # noqa: F401  (the app and client over the ingested corpus)
from test_skills import propose, sk  # noqa: F401  (sk: the skill registry fixture)
from test_test_bootstrap import _walk

from qms_os.api.deps import step_up_user
from qms_os.evidence import service as EV
from qms_os.models import (
    AgentRoleProfile,
    AuditEvent,
    Delegation,
    Department,
    DocumentObsoletion,
    DocumentRevision,
    SkillVersion,
    User,
)
from qms_os.services.common import AuditedRefusal
from qms_os.skills import service as SK
from qms_os.timeutil import utcnow

DOCS = "/api/v1/documents"
SKILLS = "/api/v1/skills/versions"
PROFILES = "/api/v1/agent-role-profiles"
MISSING = 999_999

# the six requests the record screens send (apps/admin-web/src/Records.tsx, ACTION_ROUTES), as route templates
ACTION_ROUTES = {
    "revision_approve": f"{DOCS}/revisions/{{revision_id}}/approve",
    "obsoletion_approve": f"{DOCS}/{{document_id}}/obsoletion/approve",
    "skill_review": f"{SKILLS}/{{version_id}}/review",
    "skill_approve": f"{SKILLS}/{{version_id}}/approve",
    "profile_review": f"{PROFILES}/{{profile_id}}/review",
    "profile_approve": f"{PROFILES}/{{profile_id}}/approve",
}
# the audit action of each route's refusals and of its success
REFUSED = {"revision_approve": "document.revision.approval_refused",
           "obsoletion_approve": "document.obsoletion.approval_refused",
           "skill_review": "skill.version.review_refused", "skill_approve": "skill.version.approval_refused",
           "profile_review": "agent_role_profile.review_refused",
           "profile_approve": "agent_role_profile.approval_refused"}
DONE = {"revision_approve": "document.revision.approved", "obsoletion_approve": "document.obsoletion.approved",
        "skill_review": "skill.version.reviewed", "skill_approve": "skill.version.approved",
        "profile_review": "agent_role_profile.reviewed", "profile_approve": "agent_role_profile.approved"}


class Target:
    """One record the screen offers an action on: the action, the record's id, the URL the screen posts to and the
    digest it shows, and who acts."""

    def __init__(self, action: str, rid: int, url: str, digest: str, who: str):
        self.action, self.rid, self.url, self.digest, self.who = action, rid, url, digest, who


def _store(reg, data: bytes) -> str:
    with reg.session() as s:
        row, _ = EV.store_object(s, reg.store, data=data, mime="text/markdown", owner_id=reg.users["qa_head"],
                                 classification="internal", synthetic=True)
        s.commit()
        return row.sha256


def _ok(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


def _submitted_revision(reg, label: str) -> tuple[int, str]:
    """A new FXD-01 revision written and submitted by its process owner, the quality head; not yet approved."""
    sha = _store(reg, f"# Document control procedure (fixture)\n\nRevision {label}.\n".encode())
    rid = _ok(reg.post("qa_head", f"{DOCS}/{reg.doc['FXD-01']}/revisions", {
        "revision_label": label, "evidence_sha256": sha, "classification": "internal",
        "effective_date": "2027-02-01"}))["id"]
    return rid, _ok(reg.post("qa_head", f"{DOCS}/revisions/{rid}/submit"))["digest"]


def _profile(reg, who: str, key: str, ceiling: str) -> dict:
    return _ok(reg.post(who, PROFILES, {"profile_key": key, "purpose": f"Assist the {key} role (fixture).",
                                       "max_classification": ceiling, "skill_version_ids": []}))


@pytest.fixture
def ra(sk, engine):  # noqa: F811
    """For each action, a record in the state the screen offers it in, with the qualified person who succeeds
    (``targets``), and a record whose author tries the action (``own``):

    - approve a revision: FXD-01 rev E, written and submitted by the quality head; MA approves; the quality head is
      refused ``self``;
    - approve an obsoletion: FXD-05's, proposed by the quality head; MA approves; the quality head is refused;
    - review a skill version: proposed by MA; the quality head (process owner) reviews; MA is refused;
    - approve a skill version: proposed by MA, reviewed by the quality head, who approves; ``own``: one proposed by
      the quality head and reviewed by MA, which the quality head may not approve;
    - review a role profile: proposed by a department head (R-159); MA reviews; ``own``: one proposed by MA;
    - approve a role profile: proposed by a department head, reviewed by MA, who approves; ``own``: one proposed by
      MA and reviewed by VIEWER (an org admin), which MA may not approve.

    The quality auditor is made an org admin too: a reader of role profiles, but not a qualified approver."""
    _make_org_admin(engine, sk.users["qa_auditor"])
    rev_id, rev_digest = _submitted_revision(sk, "E")
    obs = _ok(sk.post("qa_head", f"{DOCS}/{sk.doc['FXD-05']}/obsoletion", {"reason": "Withdrawn (fixture)"}))
    to_review = propose(sk)                                                    # MA is the author
    to_approve = propose(sk, skill_key="approval-pending")                    # MA is the author
    _ok(sk.post("qa_head", f"{SKILLS}/{to_approve['id']}/review", {"digest": to_approve["digest"]}))
    own_skill = propose(sk, who="qa_head", skill_key="owner-authored")       # the process owner is the author
    _ok(sk.post("ma", f"{SKILLS}/{own_skill['id']}/review", {"digest": own_skill["digest"]}))
    profile_to_review = _profile(sk, "hr_head", "project", "public")
    profile_to_approve = _profile(sk, "hr_head", "quality", "internal")
    _ok(sk.post("ma", f"{PROFILES}/{profile_to_approve['id']}/review", {"digest": profile_to_approve["digest"]}))
    own_to_review = _profile(sk, "ma", "project", "public")
    own_profile = _profile(sk, "ma", "quality", "internal")
    _ok(sk.post("viewer", f"{PROFILES}/{own_profile['id']}/review", {"digest": own_profile["digest"]}))

    def skill(action, v, who, verb):
        return Target(action, v["id"], f"{SKILLS}/{v['id']}/{verb}", v["digest"], who)

    def profile(action, p, who, verb):
        return Target(action, p["id"], f"{PROFILES}/{p['id']}/{verb}", p["digest"], who)

    revision = Target("revision_approve", rev_id, f"{DOCS}/revisions/{rev_id}/approve", rev_digest, "ma")
    obsoletion = Target("obsoletion_approve", sk.doc["FXD-05"], f"{DOCS}/{sk.doc['FXD-05']}/obsoletion/approve",
                        obs["digest"], "ma")
    sk.targets = {"revision_approve": revision, "obsoletion_approve": obsoletion,
                  "skill_review": skill("skill_review", to_review, "qa_head", "review"),
                  "skill_approve": skill("skill_approve", to_approve, "qa_head", "approve"),
                  "profile_review": profile("profile_review", profile_to_review, "ma", "review"),
                  "profile_approve": profile("profile_approve", profile_to_approve, "ma", "approve")}
    sk.own = {"revision_approve": Target("revision_approve", rev_id, revision.url, rev_digest, "qa_head"),
              "obsoletion_approve": Target("obsoletion_approve", obsoletion.rid, obsoletion.url, obs["digest"],
                                           "qa_head"),
              "skill_review": skill("skill_review", to_review, "ma", "review"),
              "skill_approve": skill("skill_approve", own_skill, "qa_head", "approve"),
              "profile_review": profile("profile_review", own_to_review, "ma", "review"),
              "profile_approve": profile("profile_approve", own_profile, "ma", "approve")}
    return sk


def _state(ra, t: Target):
    """What the action would change: the record's status and approval or review columns."""
    with ra.session() as s:
        if t.action == "revision_approve":
            r = s.get(DocumentRevision, t.rid)
            return r.status, r.submitted_digest
        if t.action == "obsoletion_approve":
            o = s.scalar(select(DocumentObsoletion).where(DocumentObsoletion.document_id == t.rid))
            return (o.approver_id, o.approved_at) if o is not None else None
        row = (SK.version_row(s, s.get(SkillVersion, t.rid)) if t.action.startswith("skill")
               else SK.profile_row(s, s.get(AgentRoleProfile, t.rid)))
        return row["status"], row["reviewed_by_id"], row["approved_by_id"], row["approved_at"]


def _count(ra, action_name: str) -> int:
    return len(ra.events(action_name))


# ---------- the six routes are the existing step-up routes ----------

def _route(app, method: str, path: str) -> APIRoute:
    found = [r for r in _walk(app.routes) if r.path == path and method in r.methods]
    assert len(found) == 1, (method, path, found)
    return found[0]


def _depends_on(dependant, target) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dependant.dependencies)


@pytest.mark.parametrize("action", sorted(ACTION_ROUTES))
def test_each_screen_action_is_an_existing_route_that_needs_a_fresh_step_up(sim, action):  # noqa: F811
    assert _depends_on(_route(sim.raw.app, "POST", ACTION_ROUTES[action]).dependant, step_up_user)


@pytest.mark.parametrize("action", sorted(ACTION_ROUTES))
def test_without_a_fresh_step_up_the_action_is_401_and_changes_nothing_then_succeeds_with_one(ra, action):
    t = ra.targets[action]
    before, refused, done = _state(ra, t), _count(ra, REFUSED[action]), _count(ra, DONE[action])
    r = ra.post(t.who, t.url, {"digest": t.digest}, stale=True)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    assert _state(ra, t) == before
    assert (_count(ra, REFUSED[action]), _count(ra, DONE[action])) == (refused, done)
    r = ra.post(t.who, t.url, {"digest": t.digest})                            # a fresh step-up, the digest shown
    assert r.status_code == 200, r.text
    assert _state(ra, t) != before and _count(ra, DONE[action]) == done + 1


# ---------- refusals carry their reason (R-123) ----------

def _refused(ra, t: Target, who: str, status: int, reason: str, digest: str | None = None) -> dict:
    action = t.action
    before, events = _state(ra, t), _count(ra, REFUSED[action])
    r = ra.post(who, t.url, {"digest": digest or t.digest})
    assert r.status_code == status, (action, who, r.text)
    body = r.json()
    assert set(body) == {"detail", "reason"} and body["reason"] == reason, body
    assert isinstance(body["detail"], str) and body["detail"]
    refusals = ra.events(REFUSED[action])
    assert len(refusals) == events + 1 and refusals[-1].detail == {"reason": reason}
    assert _state(ra, t) == before
    return body


@pytest.mark.parametrize("action", sorted(ACTION_ROUTES))
def test_the_authors_own_action_is_refused_self_with_the_reason_in_the_body(ra, action):
    own = ra.own[action]
    body = _refused(ra, own, own.who, 403, "self")
    assert "self-approval" in body["detail"] or "author" in body["detail"]


# who may read the record but is not qualified for the action (a draft: its writer, once no longer the head)
NOT_QUALIFIED = {"revision_approve": "qa_head", "profile_review": "eng_head", "obsoletion_approve": "eng_head",
                 "skill_review": "eng_head", "skill_approve": "ma", "profile_approve": "qa_auditor"}


@pytest.mark.parametrize("action", sorted(NOT_QUALIFIED))
def test_a_person_who_is_not_qualified_is_refused_not_qualified_with_the_reason_in_the_body(ra, action):
    if action == "revision_approve":
        with ra.session() as s:
            s.execute(update(Department).where(Department.code == "qa").values(head_user_id=None))
            s.commit()
    _refused(ra, ra.targets[action], NOT_QUALIFIED[action], 403, "not_qualified")


# the approvals refuse a person with a delegation (R-86, R-101); the reviews do not check delegation
DELEGATION = ("revision_approve", "obsoletion_approve", "skill_approve", "profile_approve")


@pytest.mark.parametrize("action", DELEGATION)
def test_a_qualified_person_with_a_delegation_is_refused_delegation_with_the_reason_in_the_body(ra, action):
    t = ra.targets[action]
    with ra.session() as s:
        s.add(Delegation(from_user_id=ra.users[t.who], to_user_id=ra.users["md"], starts_at=utcnow(),
                         ends_at=utcnow() + timedelta(days=1)))
        s.commit()
    _refused(ra, t, t.who, 403, "delegation")


@pytest.mark.parametrize("action", sorted(ACTION_ROUTES))
def test_a_digest_other_than_the_records_is_refused_digest_mismatch_with_the_reason_in_the_body(ra, action):
    t = ra.targets[action]
    _refused(ra, t, t.who, 409, "digest_mismatch", digest="0" * 64)


def test_a_resubmitted_revision_refuses_the_digest_shown_before(ra):
    """The screen sends the digest it showed; the author withdrew and resubmitted a changed revision meanwhile."""
    t = ra.targets["revision_approve"]
    rid = t.rid
    _ok(ra.post("qa_head", f"{DOCS}/revisions/{rid}/withdraw"))
    _ok(ra.call("qa_head", "PATCH", f"{DOCS}/revisions/{rid}", {"effective_date": "2027-02-02"}))
    changed = _ok(ra.post("qa_head", f"{DOCS}/revisions/{rid}/submit"))["digest"]
    assert changed != t.digest
    _refused(ra, t, "ma", 409, "digest_mismatch", digest=t.digest)
    assert ra.post("ma", t.url, {"digest": changed}).status_code == 200


# ---------- what stays as it was ----------

# a draft of another department's document; skill versions from an internal source; profiles (MA, org admins and heads)
UNREADABLE = {"revision_approve": ("eng_head", f"{DOCS}/revisions/{MISSING}/approve"),
              "obsoletion_approve": ("viewer", None),
              "skill_review": ("viewer", f"{SKILLS}/{MISSING}/review"),
              "skill_approve": ("viewer", f"{SKILLS}/{MISSING}/approve"),
              "profile_review": ("eng_pm", f"{PROFILES}/{MISSING}/review"),
              "profile_approve": ("eng_pm", f"{PROFILES}/{MISSING}/approve")}


@pytest.mark.parametrize("action", sorted(UNREADABLE))
def test_a_record_the_caller_may_not_read_is_the_404_of_a_missing_one_with_no_reason(ra, action):
    who, missing = UNREADABLE[action]
    t = ra.targets[action]
    if action == "obsoletion_approve":
        # VIEWER reads FXD-05 (public): a confidential document's obsoletion route instead, and a missing one
        t = Target(action, ra.doc["FXD-06"], f"{DOCS}/{ra.doc['FXD-06']}/obsoletion/approve", t.digest, who)
        missing = f"{DOCS}/{MISSING}/obsoletion/approve"
    before, events = _state(ra, t), _count(ra, REFUSED[action])
    hidden = ra.post(who, t.url, {"digest": t.digest})
    absent = ra.post(who, missing, {"digest": t.digest})
    assert hidden.status_code == absent.status_code == 404
    assert hidden.json() == absent.json() and "reason" not in hidden.json()
    assert _state(ra, t) == before and _count(ra, REFUSED[action]) == events


def test_another_audited_refusal_keeps_its_reason_private(ra):
    """An org admin enrolling an agent for themselves is also refused ``self`` (R-49): its body is unchanged."""
    r = ra.post("viewer", "/api/v1/org/agents", {"person_id": ra.users["viewer"], "label": "Own agent (fixture)",
                                                 "max_classification": "public"})
    assert r.status_code == 403 and set(r.json()) == {"detail"}
    with ra.session() as s:
        last = s.scalars(select(AuditEvent).where(AuditEvent.action == "org.agent.refused")).all()[-1]
    assert last.detail == {"reason": "self"}


def test_only_the_listed_codes_may_be_made_public():
    actor = User(id=1, name="Fixture", email="fixture@fixture-org.example", role="MA")
    for reason in ("not_speaker", "already_enrolled", "integrity"):
        with pytest.raises(ValueError):
            AuditedRefusal(403, "refused", actor=actor, action="x", entity="y", entity_id=1, reason=reason,
                           public_reason=True)
    for reason in AuditedRefusal.PUBLIC_REFUSAL_REASONS:
        refusal = AuditedRefusal(403, "refused", actor=actor, action="x", entity="y", entity_id=1, reason=reason,
                                 public_reason=True)
        assert refusal.body() == {"detail": "refused", "reason": reason}
    assert AuditedRefusal(403, "refused", actor=actor, action="x", entity="y", entity_id=1,
                          reason="self").body() == {"detail": "refused"}
