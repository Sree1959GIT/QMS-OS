"""Hermes role profiles and the skill registry as governed records (MVP-2 slice 7; ADR 0009 (f); R-92, R-101).
Synthetic fixtures only (FXD-01 to FXD-07, ``fixture-org.example``); application clock 2026-12-01.

Exit criteria (ROADMAP, MVP-2 plan, slice 7), one section each below:
- a skill version with every manifest field is proposed, reviewed and approved by its process owner (author refused);
- superseding its source revision flags it for review without changing it;
- a mutation test shows no access decision reads the skill or profile tables;
- a profile only narrows an agent's ceiling.

Also run on PostgreSQL from ``tests/test_postgres.py``."""
from __future__ import annotations

import inspect
import re
from datetime import date

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from test_answers import ax  # noqa: F401  (the fixture corpus, ingested; see test_answers.py)
from test_org_admin import _make_org_admin
from test_simulator import sim  # noqa: F401  (the app and client over the ingested corpus)

from qms_os.answers import golden as GS
from qms_os.answers import service as ANS
from qms_os.auth.testing import TestIdentityProvider
from qms_os.documents import service as DS
from qms_os.evidence import service as EV
from qms_os.models import (
    SKILL_TABLES,
    AgentProfile,
    AgentProfileAttachment,
    AgentRoleProfile,
    AuditEvent,
    Document,
    DocumentRevision,
    SkillReviewFlag,
    SkillVersion,
    SkillVersionApproval,
    User,
)
from qms_os.retrieval import service as RS
from qms_os.services import access as ACC
from qms_os.skills import digest as SD
from qms_os.skills import service as SK

SKILLS = "/api/v1/skills/versions"
DOCS = "/api/v1/documents"
PROFILES = "/api/v1/agent-role-profiles"
TODAY = date(2026, 12, 1)
BODY_FIELDS = ("purpose", "triggers", "process_owner_id", "source_revision_id", "prohibited_actions",
               "approval_points", "tests", "allowed_data_class", "review_due")


@pytest.fixture
def sk(sim, engine):  # noqa: F811
    with sim.session() as s:
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        docs = {d.doc_ref: d.id for d in s.scalars(select(Document))}
        revs = {(d.doc_ref, r.revision_label): r.id for d, r in s.execute(
            select(Document, DocumentRevision).join(DocumentRevision, DocumentRevision.document_id == Document.id))}
        golden_agent = GS.access_for(s, GS.BY_ID["G13"].asker)[2]
    _make_org_admin(engine, ids["viewer"])               # an org admin who holds no QMS role with document rights
    client = sim.raw

    class Sk:
        users, doc, rev, session, store = ids, docs, revs, sim.session, sim.store
        agent = golden_agent                              # MA's agent, ceiling internal (G13)

        def call(self, who, method, url, json=None, stale=False, kind=None):
            headers = {TestIdentityProvider.header: str(ids[who])}
            if stale:
                headers["X-Test-Step-Up"] = "stale"
            if kind:
                headers["X-Test-Principal-Kind"] = kind
            return client.request(method, url, json=json, headers=headers)

        def post(self, who, url, json=None, **kw):
            return self.call(who, "POST", url, json or {}, **kw)

        def get(self, who, url, **kw):
            return self.call(who, "GET", url, **kw)

        def events(self, action: str) -> list[AuditEvent]:
            with sim.session() as s:
                return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))

    return Sk()


def manifest(sk, **over) -> dict:
    body = {"skill_key": "document-review-reminder", "title": "Document review reminder (fixture)",
            "purpose": "Remind a document owner when a controlled document is due for its periodic review.",
            "triggers": ["a document owner asks when a review is due"],
            "process_owner_id": sk.users["qa_head"], "source_revision_id": sk.rev["FXD-01", "B"],
            "prohibited_actions": ["approve or change a document", "send a message outside QMS OS"],
            "approval_points": ["the document owner approves any change to the review date"],
            "tests": [{"question": "How often must controlled documents be reviewed?",
                       "expected": "FXD-01 rev B §4.2 is cited"}],
            "allowed_data_class": "internal", "review_due": "2027-06-01"}
    body.update(over)
    return body


def propose(sk, who="ma", **over) -> dict:
    r = sk.post(who, SKILLS, manifest(sk, **over))
    assert r.status_code == 200, r.text
    return r.json()


def approved_skill(sk, **over) -> dict:
    v = propose(sk, **over)
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/review", {"digest": v["digest"]})
    assert r.status_code == 200, r.text
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]})
    assert r.status_code == 200, r.text
    return r.json()


def _version_columns(sk, vid: int) -> dict:
    with sk.session() as s:
        v = s.get(SkillVersion, vid)
        return {c.name: getattr(v, c.key) for c in SkillVersion.__table__.columns}


# ---------- exit criterion 1: every manifest field; proposed, reviewed, approved by the process owner ----------

def test_a_skill_version_with_every_manifest_field_is_proposed_reviewed_and_approved_by_its_process_owner(sk):
    v = propose(sk)
    assert v["status"] == "proposed" and v["version_no"] == 1 and v["created_by_id"] == sk.users["ma"]
    assert set(v["manifest"]) == set(SD.MANIFEST_FIELDS)
    assert v["manifest"]["process_owner"] == {"person_id": sk.users["qa_head"]}
    assert v["manifest"]["source_document"]["doc_ref"] == "FXD-01"
    assert v["manifest"]["source_revision"]["revision_label"] == "B"
    with sk.session() as s:
        row = s.get(SkillVersion, v["id"])
        assert row.manifest_json == SD.manifest_text(v["manifest"])               # stored as digested
        assert v["digest"] == SD.skill_digest(skill_key="document-review-reminder", version_no=1,
                                              manifest_json=row.manifest_json)
        rb = s.get(DocumentRevision, sk.rev["FXD-01", "B"])
        assert v["manifest"]["source_revision"]["digest"] == rb.submitted_digest
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/review", {"digest": v["digest"]})
    assert r.status_code == 200 and r.json()["status"] == "reviewed", r.text
    assert r.json()["reviewed_by_id"] == sk.users["qa_head"]
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["approved_by_id"] == sk.users["qa_head"]
    with sk.session() as s:
        a = s.scalar(select(SkillVersionApproval).where(SkillVersionApproval.skill_version_id == v["id"]))
        assert (a.digest, a.approver_id) == (v["digest"], sk.users["qa_head"])
    assert [e.entity_id for e in sk.events("skill.version.approved")] == [v["id"]]
    assert sk.events("skill.version.approval_refused") == []
    assert sk.get("qa_head", f"{SKILLS}/{v['id']}").json()["status"] == "approved"


@pytest.mark.parametrize("missing", BODY_FIELDS)
def test_every_manifest_field_is_required(sk, missing):
    body = manifest(sk)
    del body[missing]
    assert sk.post("ma", SKILLS, body).status_code == 422
    with sk.session() as s:                     # the service refuses it too, whatever route calls it
        actor = s.get(User, sk.users["ma"])
        data = {k: v for k, v in manifest(sk, review_due=date(2027, 6, 1)).items() if k != missing}
        with pytest.raises(SK.RuleViolation, match="every manifest field is required"):
            SK.propose_version(s, actor, today=TODAY, **{**data, missing: None})
    with sk.session() as s:
        assert s.scalar(select(SkillVersion.id)) is None


@pytest.mark.parametrize("field,value", [("triggers", []), ("prohibited_actions", []), ("approval_points", []),
                                         ("tests", []), ("purpose", "  "), ("triggers", [""]),
                                         ("allowed_data_class", "secret"), ("review_due", "2026-12-01")])
def test_an_empty_or_invalid_manifest_field_is_refused(sk, field, value):
    assert sk.post("ma", SKILLS, manifest(sk, **{field: value})).status_code == 422


def test_the_author_is_refused_as_reviewer_and_as_approver(sk):
    v = propose(sk)                                                       # MA is the author
    r = sk.post("ma", f"{SKILLS}/{v['id']}/review", {"digest": v["digest"]})
    assert r.status_code == 403 and "author" in r.json()["detail"]
    assert [e.detail.get("reason") for e in sk.events("skill.version.review_refused")] == ["self"]
    # the process owner is the author: MA may review it, but the author can never approve it
    w = propose(sk, who="qa_head", skill_key="review-by-owner")
    assert sk.post("ma", f"{SKILLS}/{w['id']}/review", {"digest": w["digest"]}).status_code == 200
    r = sk.post("qa_head", f"{SKILLS}/{w['id']}/approve", {"digest": w["digest"]})
    assert r.status_code == 403 and "self-approval" in r.json()["detail"]
    assert [e.detail.get("reason") for e in sk.events("skill.version.approval_refused")] == ["self"]
    assert sk.get("qa_head", f"{SKILLS}/{w['id']}").json()["status"] == "reviewed"


def test_only_the_process_owner_approves_with_a_fresh_step_up_and_the_exact_digest(sk):
    v = propose(sk)
    assert sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]}).status_code == 409  # unreviewed
    assert sk.post("qa_head", f"{SKILLS}/{v['id']}/review", {"digest": v["digest"]}).status_code == 200
    for who in ("ma", "eng_head", "qa_auditor"):                         # qualified elsewhere, or not at all
        r = sk.post(who, f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]})
        assert r.status_code == 403, (who, r.text)
    assert {e.detail.get("reason") for e in sk.events("skill.version.approval_refused")} == {"not_qualified"}
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]}, stale=True)
    assert r.status_code == 401 and r.json()["reason"] == "step_up_required"
    r = sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": "0" * 64})
    assert r.status_code == 409
    assert sk.events("skill.version.approval_refused")[-1].detail.get("reason") == "digest_mismatch"
    assert sk.post("qa_head", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]}).status_code == 200


def test_a_changed_stored_manifest_no_longer_matches_its_digest(sk):
    """The recomputation from the stored manifest is what approval checks (as R-59): a row whose manifest no longer
    hashes to its digest is refused even with the digest the reviewer saw."""
    v = propose(sk)
    with sk.session() as s:
        row = s.get(SkillVersion, v["id"])
        changed = row.manifest_json.replace("periodic review", "periodic reviews")
        assert changed != row.manifest_json
        row.manifest_json = changed
        s.expunge(row)
        assert SK._digest_now(s, row) != v["digest"]


def test_the_source_and_process_owner_are_checked_at_proposal(sk):
    cases = {
        "a draft source revision": {"source_revision_id": sk.rev["FXD-01", "C"]},
        "a superseded source revision": {"source_revision_id": sk.rev["FXD-01", "A"]},
        "an obsolete source revision": {"source_revision_id": sk.rev["FXD-07", "1"]},
        "a process owner who does not own the source": {"process_owner_id": sk.users["eng_head"]},
        "a source the author cannot read": {"source_revision_id": sk.rev["FXD-06", "1"],
                                            "process_owner_id": sk.users["eng_head"]},
    }
    for name, over in cases.items():
        who = "qa_head" if name == "a source the author cannot read" else "ma"
        assert sk.post(who, SKILLS, manifest(sk, **over)).status_code == 422, name
    assert sk.post("qa_auditor", SKILLS, manifest(sk)).status_code == 403            # not an author
    with sk.session() as s:
        assert s.scalar(select(SkillVersion.id)) is None


def test_reads_follow_the_source_revision_and_agents_are_refused(sk):
    v = propose(sk)
    missing = sk.get("viewer", f"{SKILLS}/999999")
    denied = sk.get("viewer", f"{SKILLS}/{v['id']}")         # VIEWER reads public documents only
    assert denied.status_code == missing.status_code == 404 and denied.json() == missing.json()
    assert sk.get("qa_auditor", f"{SKILLS}/{v['id']}").status_code == 200
    for method, url in (("GET", f"{SKILLS}/{v['id']}"), ("POST", SKILLS), ("POST", PROFILES)):
        r = sk.call("ma", method, url, json=manifest(sk) if method == "POST" else None, kind="agent")
        assert r.status_code == 403, url


def test_a_new_version_supersedes_the_old_only_when_approved(sk):
    v1 = approved_skill(sk)
    v2 = propose(sk, purpose="Remind a document owner, two weeks ahead, of a controlled document's review.")
    assert v2["version_no"] == 2
    assert sk.get("ma", f"{SKILLS}/{v1['id']}").json()["status"] == "approved"           # still approved
    assert sk.post("qa_head", f"{SKILLS}/{v2['id']}/review", {"digest": v2["digest"]}).status_code == 200
    assert sk.get("ma", f"{SKILLS}/{v1['id']}").json()["status"] == "approved"
    assert sk.post("qa_head", f"{SKILLS}/{v2['id']}/approve", {"digest": v2["digest"]}).status_code == 200
    old = sk.get("ma", f"{SKILLS}/{v1['id']}").json()
    assert old["status"] == "retired" and old["superseded_by_version_id"] == v2["id"]
    assert old["manifest"] == v1["manifest"] and old["digest"] == v1["digest"]


# ---------- exit criterion 2: superseding the source revision flags the skill, never changes it ----------

def _approve_new_fxd01_revision(sk) -> int:
    """FXD-01 rev D (effective 2027-02-01) authored by the process owner and approved by MA: rev B is superseded."""
    with sk.session() as s:
        row, _ = EV.store_object(s, sk.store, data=b"# Document control procedure (fixture)\n\nRevision D.\n",
                                 mime="text/markdown", owner_id=sk.users["qa_head"], classification="internal",
                                 synthetic=True)
        s.commit()
        sha = row.sha256
    r = sk.post("qa_head", f"{DOCS}/{sk.doc['FXD-01']}/revisions", {
        "revision_label": "D", "evidence_sha256": sha, "classification": "internal", "effective_date": "2027-02-01"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    r = sk.post("qa_head", f"{DOCS}/revisions/{rid}/submit")
    assert r.status_code == 200, r.text
    r = sk.post("ma", f"{DOCS}/revisions/{rid}/approve", {"digest": r.json()["digest"]})
    assert r.status_code == 200, r.text
    return rid


def test_superseding_the_source_revision_flags_the_skill_for_review_without_changing_it(sk):
    approved = approved_skill(sk)
    proposed = propose(sk, skill_key="review-pending")
    before = {vid: _version_columns(sk, vid) for vid in (approved["id"], proposed["id"])}
    rid = _approve_new_fxd01_revision(sk)
    with sk.session() as s:
        assert s.get(DocumentRevision, sk.rev["FXD-01", "B"]).status == "superseded"
        flags = list(s.scalars(select(SkillReviewFlag).order_by(SkillReviewFlag.id)))
    assert [(f.skill_version_id, f.source_revision_id, f.reason) for f in flags] == [
        (approved["id"], sk.rev["FXD-01", "B"], "source_superseded"),
        (proposed["id"], sk.rev["FXD-01", "B"], "source_superseded")]
    assert {vid: _version_columns(sk, vid) for vid in before} == before        # not changed, not even its status
    shown = sk.get("ma", f"{SKILLS}/{approved['id']}").json()
    assert shown["status"] == "approved" and shown["digest"] == approved["digest"]
    assert [f["reason"] for f in shown["review_flags"]] == ["source_superseded"]
    assert [e.entity_id for e in sk.events("skill.version.review_flagged")] == [approved["id"], proposed["id"]]
    # a version whose source is no longer approved cannot be approved
    assert sk.post("qa_head", f"{SKILLS}/{proposed['id']}/review", {"digest": proposed["digest"]}).status_code == 200
    r = sk.post("qa_head", f"{SKILLS}/{proposed['id']}/approve", {"digest": proposed["digest"]})
    assert r.status_code == 409
    assert sk.events("skill.version.approval_refused")[-1].detail.get("reason") == "source_not_approved"
    # a new version from the new revision can be proposed (approval needs it to be in effect or approved: it is)
    assert propose(sk, source_revision_id=rid)["version_no"] == 2


def test_obsoleting_the_source_document_flags_the_skill_for_review(sk):
    v = approved_skill(sk, skill_key="policy-reminder", source_revision_id=sk.rev["FXD-05", "1"],
                       allowed_data_class="public")
    before = _version_columns(sk, v["id"])
    r = sk.post("qa_head", f"{DOCS}/{sk.doc['FXD-05']}/obsoletion", {"reason": "Replaced (fixture)."})
    assert r.status_code == 200, r.text
    assert sk.post("ma", f"{DOCS}/{sk.doc['FXD-05']}/obsoletion/approve",
                   {"digest": r.json()["digest"]}).status_code == 200
    with sk.session() as s:
        assert [(f.skill_version_id, f.reason) for f in s.scalars(select(SkillReviewFlag))] == [
            (v["id"], "source_obsolete")]
    assert _version_columns(sk, v["id"]) == before


def test_skill_registry_rows_refuse_changes_and_deletion_in_the_database(sk):
    v = approved_skill(sk)
    p = _approved_profile(sk, [v["id"]])
    _approve_new_fxd01_revision(sk)                                   # a flag row exists
    attach = sk.post("viewer", f"/api/v1/org/agents/{sk.agent}/role-profile", {"role_profile_id": p["id"]})
    assert attach.status_code == 200, attach.text
    refused = [
        f"update skill_versions set manifest_json = '{{}}' where id = {v['id']}",
        f"update skill_versions set status = 'proposed' where id = {v['id']}",
        f"update skill_versions set digest = '{'0' * 64}' where id = {v['id']}",
        f"delete from skill_versions where id = {v['id']}",
        "update skills set title = 'x'", "delete from skills",
        "update skill_version_approvals set digest = 'x'", "delete from skill_version_approvals",
        "update skill_review_flags set reason = 'source_obsolete'", "delete from skill_review_flags",
        f"update agent_role_profiles set max_classification = 'confidential' where id = {p['id']}",
        f"delete from agent_role_profiles where id = {p['id']}",
        "update agent_role_profile_skills set skill_version_id = 1", "delete from agent_role_profile_skills",
        "update agent_role_profile_approvals set digest = 'x'", "delete from agent_role_profile_approvals",
        "update agent_profile_attachments set role_profile_id = role_profile_id",
        "delete from agent_profile_attachments",
    ]
    for sql in refused:
        with sk.session() as s, pytest.raises(DBAPIError):
            s.execute(text(sql))
            s.flush()
    # the permitted steps still work: retire by approving a successor, detach an attachment
    assert sk.post("viewer", f"/api/v1/org/agents/{sk.agent}/role-profile/detach").status_code == 200
    with sk.session() as s, pytest.raises(DBAPIError):            # a detached attachment is final
        s.execute(text("update agent_profile_attachments set detached_at = null"))


# ---------- role profiles ----------

def _approved_profile(sk, skill_ids: list[int], ceiling="internal", key="quality") -> dict:
    r = sk.post("hr_head", PROFILES, {"profile_key": key, "purpose": "Assist the quality representative (fixture).",
                                     "max_classification": ceiling, "skill_version_ids": skill_ids})
    assert r.status_code == 200, r.text
    p = r.json()
    assert sk.post("ma", f"{PROFILES}/{p['id']}/review", {"digest": p["digest"]}).status_code == 200
    r = sk.post("ma", f"{PROFILES}/{p['id']}/approve", {"digest": p["digest"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_role_profile_is_proposed_reviewed_and_approved_with_its_digest(sk):
    v = approved_skill(sk)
    p = _approved_profile(sk, [v["id"]])
    assert p["status"] == "approved" and p["skill_version_ids"] == [v["id"]] and p["approved_by_id"] == sk.users["ma"]
    assert p["digest"] == SD.profile_digest(profile_key="quality", version_no=1,
                                            purpose="Assist the quality representative (fixture).",
                                            max_classification="internal", skill_versions=[
                                                {"skill_key": "document-review-reminder", "version_no": 1,
                                                 "digest": v["digest"]}])
    # the author is refused; only MA approves; reads by MA, org admins and department heads only (R-159)
    r = sk.post("ma", PROFILES, {"profile_key": "project", "purpose": "Assist a project manager (fixture).",
                                 "max_classification": "internal", "skill_version_ids": []})
    q = r.json()
    assert sk.post("ma", f"{PROFILES}/{q['id']}/review", {"digest": q["digest"]}).status_code == 403
    assert sk.post("viewer", f"{PROFILES}/{q['id']}/review", {"digest": q["digest"]}).status_code == 200
    assert sk.post("viewer", f"{PROFILES}/{q['id']}/approve", {"digest": q["digest"]}).status_code == 403
    assert sk.post("ma", f"{PROFILES}/{q['id']}/approve", {"digest": q["digest"]}).status_code == 403
    assert [e.detail.get("reason") for e in sk.events("agent_role_profile.approval_refused")] == [
        "not_qualified", "self"]
    missing, denied = sk.get("qa_auditor", f"{PROFILES}/999999"), sk.get("qa_auditor", f"{PROFILES}/{p['id']}")
    assert denied.status_code == missing.status_code == 404 and denied.json() == missing.json()
    assert sk.post("qa_auditor", PROFILES, {"profile_key": "quality", "purpose": "x", "max_classification": "public",
                                            "skill_version_ids": []}).status_code == 403


def test_a_profile_lists_only_approved_unflagged_skills_no_wider_than_its_ceiling(sk):
    v = approved_skill(sk)                                            # allowed_data_class internal
    body = {"profile_key": "quality", "purpose": "Assist (fixture).", "skill_version_ids": [v["id"]]}
    r = sk.post("hr_head", PROFILES, {**body, "max_classification": "public"})
    assert r.status_code == 422 and "only narrow" in r.json()["detail"]
    w = propose(sk, skill_key="not-yet-approved")
    assert sk.post("hr_head", PROFILES, {**body, "max_classification": "internal",
                                        "skill_version_ids": [w["id"]]}).status_code == 422
    pending = sk.post("hr_head", PROFILES, {**body, "max_classification": "internal"}).json()
    _approve_new_fxd01_revision(sk)                                   # the listed skill is now flagged
    assert sk.post("hr_head", PROFILES, {**body, "max_classification": "internal"}).status_code == 422
    assert sk.post("ma", f"{PROFILES}/{pending['id']}/review", {"digest": pending["digest"]}).status_code == 200
    r = sk.post("ma", f"{PROFILES}/{pending['id']}/approve", {"digest": pending["digest"]})
    assert r.status_code == 409
    assert sk.events("agent_role_profile.approval_refused")[-1].detail.get("reason") == "skill_not_approved"


# ---------- exit criterion 4: a profile only narrows an agent's ceiling ----------

def test_a_profile_only_narrows_an_agents_ceiling(sk):
    with sk.session() as s:
        agent = s.get(AgentProfile, sk.agent)
        assert agent.max_classification == "internal"
        before = ACC.agent_access(s, agent)
    wide = _approved_profile(sk, [], ceiling="confidential", key="project")
    url = f"/api/v1/org/agents/{sk.agent}/role-profile"
    r = sk.post("viewer", url, {"role_profile_id": wide["id"]})
    assert r.status_code == 422 and "only narrow" in r.json()["detail"]
    assert [e.detail.get("reason") for e in sk.events("org.agent.role_profile.refused")] == ["widens"]
    narrow = _approved_profile(sk, [], ceiling="public", key="quality")
    r = sk.post("viewer", url, {"role_profile_id": narrow["id"]})
    assert r.status_code == 200 and r.json()["active"] is True, r.text
    assert sk.post("viewer", url, {"role_profile_id": narrow["id"]}).status_code == 409     # one at a time
    with sk.session() as s:
        after = ACC.agent_access(s, s.get(AgentProfile, sk.agent))
    assert after == before                                  # attaching never widened (nor decided) anything
    # equal ceilings are allowed; an unapproved profile and an org admin's own agent are refused
    assert sk.post("viewer", f"{url}/detach").status_code == 200
    equal = _approved_profile(sk, [], ceiling="internal", key="quality")
    assert sk.post("viewer", url, {"role_profile_id": equal["id"]}).status_code == 200
    proposed = sk.post("hr_head", PROFILES, {"profile_key": "project", "purpose": "x", "max_classification": "public",
                                            "skill_version_ids": []}).json()
    assert sk.post("viewer", f"{url}/detach").status_code == 200
    assert sk.post("viewer", url, {"role_profile_id": proposed["id"]}).status_code == 422
    assert sk.post("viewer", url, {"role_profile_id": equal["id"]}, stale=True).status_code == 401
    assert sk.post("ma", url, {"role_profile_id": equal["id"]}).status_code == 403          # not an org admin
    with sk.session() as s:
        assert s.scalar(select(AgentRoleProfile.retired_at).where(AgentRoleProfile.id == narrow["id"])) is not None


def test_an_attached_profile_does_not_change_what_the_agent_is_answered(sk):
    g = GS.BY_ID["G13"]                                      # MA's internal agent asks about a confidential document
    first = sim_answer(sk, g, "e-before")
    p = _approved_profile(sk, [], ceiling="internal")
    assert sk.post("viewer", f"/api/v1/org/agents/{sk.agent}/role-profile",
                   {"role_profile_id": p["id"]}).status_code == 200
    second = sim_answer(sk, g, "e-after")
    keep = ("written_response", "spoken_summary", "citations", "policy_status")
    assert {k: first[k] for k in keep} == {k: second[k] for k in keep}
    assert second["written_response"] == ANS.NO_AUTHORISED_SOURCE


def sim_answer(sk, g, event_id) -> dict:
    with sk.session() as s:
        _, person, agent_id = GS.access_for(s, g.asker)
    r = sk.post("ma", "/api/v1/simulator/chat", {"event_id": event_id, "session_id": "s", "text": g.question,
                                                 "agent_profile_id": agent_id})
    assert r.status_code == 200, r.text
    return r.json()


# ---------- exit criterion 3: no access decision reads the skill or profile tables (mutation-tested) ----------

TABLE_RE = re.compile(r"\b(" + "|".join(SKILL_TABLES) + r")\b")


def _registry_tables_read(sk, run) -> set[str]:
    """The skill and profile tables named by any SQL statement ``run(session)`` sends."""
    seen: set[str] = set()

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.update(TABLE_RE.findall(statement))

    with sk.session() as s:
        bind = s.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        try:
            run(s)
        finally:
            event.remove(bind, "before_cursor_execute", record)
    return seen


def _every_access_decision(s) -> None:
    """Every grant, ceiling and allowed-revision computation, for every fixture person and agent, both ways
    (default and historical), plus the previews built from them."""
    for u in s.scalars(select(User).order_by(User.id)):
        access = ACC.effective_access(s, u)
        ACC.preview(s, u)
        for historical in (False, True):
            RS.allowed_revision_ids(s, access, on=TODAY, historical=historical)
        for doc in s.scalars(select(Document)):
            ACC.decide(access, ACC.document_resource(doc))
            DS.can_read_document(access, doc)
    for a in s.scalars(select(AgentProfile).order_by(AgentProfile.id)):
        access = ACC.agent_access(s, a)
        ACC.agent_preview(s, a)
        RS.allowed_revision_ids(s, access, on=TODAY)


@pytest.fixture
def populated(sk):
    """Every registry table holds rows, so a decision that read them could depend on them."""
    v = approved_skill(sk)
    p = _approved_profile(sk, [v["id"]])
    _approve_new_fxd01_revision(sk)                                   # flags
    assert sk.post("viewer", f"/api/v1/org/agents/{sk.agent}/role-profile",
                   {"role_profile_id": p["id"]}).status_code == 200
    with sk.session() as s:
        for table in SKILL_TABLES:
            assert s.execute(text(f"select count(*) from {table}")).scalar() > 0, table
    return v


def test_no_access_decision_reads_the_skill_or_profile_tables(sk, populated):
    assert _registry_tables_read(sk, _every_access_decision) == set()
    # and the answer path an agent takes (the simulator with an attached profile) does not read them either
    g = GS.BY_ID["G13"]
    assert _registry_tables_read(sk, lambda s: ANS.answer(
        s, ANS.default_adapter(s), GS.access_for(s, g.asker)[0], g.question, actor=None, on=TODAY)) == set()


def _mutant_agent_access(original):
    def agent_access(s, agent):                  # a mutant that lets the attached profile set the ceiling
        a = original(s, agent)
        att = SK.active_attachment(s, agent.id)
        if att is not None:
            p = s.get(AgentRoleProfile, att.role_profile_id)
            a.ceilings = {k: (p.max_classification, sc) for k, (_c, sc) in a.ceilings.items()}
        return a
    return agent_access


def _mutant_effective_access(original):
    def effective_access(s, user):               # a mutant that lets a skill's data class widen a person's reads
        a = original(s, user)
        widest = s.scalar(select(SkillVersion.allowed_data_class).where(SkillVersion.status == "approved"))
        if widest is not None and "document" in a.ceilings:
            a.ceilings["document"] = (widest, "all")
        return a
    return effective_access


@pytest.mark.parametrize("name,mutant", [("agent_access", _mutant_agent_access),
                                         ("effective_access", _mutant_effective_access)])
def test_the_guard_catches_a_mutation_that_reads_the_registry(sk, populated, monkeypatch, name, mutant):
    monkeypatch.setattr(ACC, name, mutant(getattr(ACC, name)))
    assert _registry_tables_read(sk, _every_access_decision) != set()


def test_the_access_and_retrieval_modules_do_not_import_the_registry():
    from qms_os.answers import service as answers_service
    from qms_os.channels import simulator
    for module in (ACC, RS, answers_service, simulator):
        source = inspect.getsource(module)
        assert "skills" not in source and "RoleProfile" not in source and "Attachment" not in source, module


def test_the_registry_does_not_touch_the_agent_row(sk, populated):
    with sk.session() as s:
        agent = s.get(AgentProfile, sk.agent)
        assert agent.max_classification == "internal" and agent.revoked_at is None
        assert s.scalar(select(AgentProfileAttachment.role_profile_id).where(
            AgentProfileAttachment.agent_profile_id == agent.id)) is not None
