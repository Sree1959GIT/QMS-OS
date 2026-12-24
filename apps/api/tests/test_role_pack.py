"""The limited role pack (MVP-4 slice 10; ADR 0011 (l); R-137 A, R-150). Synthetic fixtures and fixture people only
(FXD-01 to FXD-07 and the pack's procedures FXD-11 to FXD-14); no agent runtime, channel ``simulated``.

Exit criterion of the slice (ADR 0011, *Slices*, row 10), test by test:
- "The two profiles and their skill versions are proposed, reviewed and approved by fixture process owners": with
  R-101 kept (the Admin's word, 2026-12-16; R-150), each skill version by its procedure's process owner and each
  profile by ``MA``: ``test_the_two_profiles_and_their_skill_versions_are_proposed_reviewed_and_approved``,
  ``test_only_its_process_owner_approves_a_pack_skill``, ``test_only_ma_approves_a_pack_profile``.
- "(author refused)": ``test_the_author_of_a_pack_skill_is_refused``,
  ``test_the_author_of_a_pack_profile_is_refused``.
- "each skill cites a synthetic procedure revision": ``test_each_skill_cites_a_synthetic_procedure_revision``,
  ``test_each_skills_test_question_is_answered_from_its_procedure_through_the_simulated_channel``.
- "no access decision reads the pack (as R-101)": ``test_no_access_decision_reads_the_pack``,
  ``test_approving_and_attaching_the_pack_changes_no_access_decision``,
  ``test_the_guard_catches_a_decision_that_reads_the_pack``,
  ``test_only_the_registry_itself_reads_its_tables_and_nothing_imports_the_pack``.

The new profile name (R-150): ``test_complaint_intake_is_the_only_new_profile_name``, with the migration in
``test_migrations_static.py`` and ``test_postgres.py``. Also run on PostgreSQL from ``test_postgres.py``."""
from __future__ import annotations

import ast
import re
from dataclasses import asdict
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from test_answers import ax  # noqa: F401  (the fixture corpus, ingested)
from test_mail_sync import API, _imports
from test_simulator import sim  # noqa: F401  (the app and client over the ingested corpus)
from test_skills import DOCS, PROFILES, SKILLS, TODAY, _every_access_decision, _registry_tables_read, sk  # noqa: F401

from qms_os.channels.contract import CHANNEL_SIMULATOR, InboundAgentEvent, PrincipalRef
from qms_os.complaints import service as CP
from qms_os.documents import service as DOC
from qms_os.drafts import service as DR
from qms_os.evidence import service as EV
from qms_os.memory import service as MEM
from qms_os.models import (
    SKILL_TABLES,
    AgentProfile,
    AgentProfileAttachment,
    AgentRoleProfile,
    AgentRoleProfileApproval,
    AgentRoleProfileSkill,
    Department,
    Document,
    DocumentRevision,
    EvidenceObject,
    SkillVersion,
    SkillVersionApproval,
    User,
)
from qms_os.retrieval import ingest as IG
from qms_os.retrieval import service as RS
from qms_os.retrieval.adapters import PgFtsAdapter
from qms_os.routing import service as RT
from qms_os.services import access as ACC
from qms_os.services import mailbox as MB
from qms_os.skills import pack as P
from qms_os.vault import service as V

AUTHOR, MA, ADMIN = "ma", "ma", "viewer"           # skills are written by MA; ``viewer`` is an org admin
WRITER = "hr_head"                                   # profiles are written by a department head (R-159)
HEADS = {"qa_head", "pur_head", "it_head", "hr_head", "mkt_head", "eng_head"}
OWNER = {"FXD-11": "mkt_head", "FXD-12": "qa_head", "FXD-13": "qa_head", "FXD-14": "qa_head"}
READER = "qa_auditor"                                # reads up to internal


@pytest.fixture
def pk(sk):  # noqa: F811
    """The skill registry's fixture with the pack's synthetic procedures loaded, ingested and indexed."""
    with sk.session() as s:
        docs = P.load_procedures(s, sk.store)
        s.flush()
        rids = list(s.scalars(select(DocumentRevision.id).where(
            DocumentRevision.document_id.in_([d.id for d in docs.values()])).order_by(DocumentRevision.id)))
        for rid in rids:
            IG.ingest_revision(s, sk.store, rid)
        s.flush()
        if s.get_bind().dialect.name == "postgresql":
            adapter = PgFtsAdapter(s)
            for rid in rids:
                adapter.index_revision(IG.indexable(s, rid))
        s.commit()
    return sk


def propose_skill(pk, skill: P.PackSkill, who=AUTHOR) -> dict:
    with pk.session() as s:
        body = P.skill_body(s, skill)
    r = pk.post(who, SKILLS, body)
    assert r.status_code == 200, (skill.key, r.text)
    return r.json()


def step(pk, who, url: str, row: dict, action: str):
    return pk.post(who, f"{url}/{row['id']}/{action}", {"digest": row["digest"]})


def done(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


def approve_skills(pk) -> dict[str, dict]:
    """Every skill version of the pack: proposed by ``MA``, reviewed and approved by its process owner."""
    out = {}
    for skill in P.SKILLS:
        v = propose_skill(pk, skill)
        done(step(pk, OWNER[skill.procedure], SKILLS, v, "review"))
        out[skill.key] = done(step(pk, OWNER[skill.procedure], SKILLS, v, "approve"))
    return out


def propose_profile(pk, profile: P.PackProfile, versions: dict[str, dict], who=WRITER) -> dict:
    return done(pk.post(who, PROFILES, P.profile_body(profile, {k: v["id"] for k, v in versions.items()})))


def approve_pack(pk) -> tuple[dict[str, dict], dict[str, dict]]:
    versions, profiles = approve_skills(pk), {}
    for profile in P.PROFILES:
        p = propose_profile(pk, profile, versions)
        done(step(pk, MA, PROFILES, p, "review"))
        profiles[profile.key] = done(step(pk, MA, PROFILES, p, "approve"))
    return versions, profiles


def refusals(pk, action: str) -> list[str]:
    return [e.detail.get("reason") for e in pk.events(action)]


# ---------- the pack's scope: exactly what R-137 A lists ----------

def test_the_pack_is_the_two_profiles_and_the_generic_skills_of_r137():
    assert [p.key for p in P.PROFILES] == ["complaint_intake", "quality"]
    assert [k.key for k in P.GENERIC] == ["identity-scope-check", "source-citation", "mail-commitment-extraction",
                                         "draft-for-approval", "prompt-injection-defence", "human-fallback"]
    for p in P.PROFILES:
        assert set(P.GENERIC) < set(p.skills) and len(p.skills) == len(set(p.skills))
    assert {k.key for k in P.PROFILES[0].skills} - {k.key for k in P.GENERIC} == {
        "complaint-intake", "customer-commitments", "customer-feedback"}
    assert {k.key for k in P.PROFILES[1].skills} - {k.key for k in P.GENERIC} == {
        "complaint-review", "capa-support", "document-control"}
    assert {k for p in P.PROFILES for k in p.skills} == set(P.SKILLS) and len(P.SKILLS) == 12
    assert len({k.key for k in P.SKILLS}) == 12


# ---------- exit: proposed, reviewed and approved by fixture process owners ----------

def test_the_two_profiles_and_their_skill_versions_are_proposed_reviewed_and_approved(pk):
    versions, profiles = approve_pack(pk)
    assert set(versions) == {k.key for k in P.SKILLS}
    for skill in P.SKILLS:
        v, owner = pk.get(MA, f"{SKILLS}/{versions[skill.key]['id']}").json(), pk.users[OWNER[skill.procedure]]
        assert (v["status"], v["version_no"], v["created_by_id"]) == ("approved", 1, pk.users[AUTHOR]), skill.key
        assert v["reviewed_by_id"] == v["approved_by_id"] == v["manifest"]["process_owner"]["person_id"] == owner
        assert v["review_flags"] == [] and owner != pk.users[AUTHOR]
    for profile in P.PROFILES:
        p = pk.get(MA, f"{PROFILES}/{profiles[profile.key]['id']}").json()
        assert (p["profile_key"], p["status"], p["version_no"]) == (profile.key, "approved", 1)
        assert (p["created_by_id"], p["reviewed_by_id"], p["approved_by_id"]) == (
            pk.users[WRITER], pk.users[MA], pk.users[MA])
        assert p["skill_version_ids"] == sorted(versions[k.key]["id"] for k in profile.skills)
        assert p["purpose"] == profile.purpose and p["max_classification"] == "internal"
    with pk.session() as s:                                        # one digest-bound approval for each, no other
        assert {(a.skill_version_id, a.digest) for a in s.scalars(select(SkillVersionApproval))} == {
            (v["id"], v["digest"]) for v in versions.values()}
        assert {(a.role_profile_id, a.digest, a.approver_id) for a in s.scalars(select(AgentRoleProfileApproval))} \
            == {(p["id"], p["digest"], pk.users[MA]) for p in profiles.values()}
    assert len(pk.events("skill.version.approved")) == 12
    assert len(pk.events("agent_role_profile.approved")) == 2


def test_the_author_of_a_pack_skill_is_refused(pk):
    for skill in P.SKILLS:
        v, owner = propose_skill(pk, skill), OWNER[skill.procedure]
        r = step(pk, AUTHOR, SKILLS, v, "review")                  # MA could review it, but wrote it
        assert r.status_code == 403 and r.json()["reason"] == "self", skill.key
        done(step(pk, owner, SKILLS, v, "review"))
        assert step(pk, AUTHOR, SKILLS, v, "approve").status_code == 403
        own = propose_skill(pk, skill, who=owner)                  # the process owner wrote this one
        assert step(pk, owner, SKILLS, own, "review").json()["reason"] == "self"
        done(step(pk, MA, SKILLS, own, "review"))
        r = step(pk, owner, SKILLS, own, "approve")
        assert r.status_code == 403 and r.json()["reason"] == "self", skill.key
        assert pk.get(MA, f"{SKILLS}/{own['id']}").json()["status"] == "reviewed"
    assert set(refusals(pk, "skill.version.review_refused")) == {"self"}
    assert refusals(pk, "skill.version.approval_refused") == ["not_qualified", "self"] * len(P.SKILLS)
    with pk.session() as s:
        assert s.scalar(select(SkillVersionApproval.id)) is None


def test_only_its_process_owner_approves_a_pack_skill(pk):
    everyone = set(pk.users)
    for skill in (P.INTAKE[0], P.GENERIC[0], P.APPOINTEE[0]):      # one of each procedure owner and of each group
        v, owner = propose_skill(pk, skill), OWNER[skill.procedure]
        done(step(pk, owner, SKILLS, v, "review"))
        for who in sorted(everyone - {owner}):                     # the other process owner, MA, MD, the org admin, ...
            r = step(pk, who, SKILLS, v, "approve")
            assert r.status_code in (403, 404), (skill.key, who, r.text)
            assert r.status_code == 404 or r.json()["reason"] == "not_qualified", (skill.key, who)
        stale = pk.post(owner, f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]}, stale=True)
        assert stale.status_code == 401
        assert pk.call(owner, "POST", f"{SKILLS}/{v['id']}/approve", {"digest": v["digest"]},
                       kind="agent").status_code == 403
        assert pk.get(MA, f"{SKILLS}/{v['id']}").json()["status"] == "reviewed"
        assert done(step(pk, owner, SKILLS, v, "approve"))["approved_by_id"] == pk.users[owner]


def test_only_ma_approves_a_pack_profile(pk):
    """R-101 kept (R-150): the process owners who approve the skills do not approve a profile, nor does any other
    head (R-159); only ``MA`` does."""
    versions = approve_skills(pk)
    for profile in P.PROFILES:
        p = propose_profile(pk, profile, versions)
        done(step(pk, MA, PROFILES, p, "review"))
        for who in sorted(set(pk.users) - {MA}):                   # both process owners, MD and the org admin included
            r = step(pk, who, PROFILES, p, "approve")
            assert r.status_code == (403 if who in {ADMIN, *HEADS} else 404), (who, r.text)
        assert refusals(pk, "agent_role_profile.approval_refused")[-1] == "not_qualified"
        assert pk.get(MA, f"{PROFILES}/{p['id']}").json()["status"] == "reviewed"
        assert done(step(pk, MA, PROFILES, p, "approve"))["approved_by_id"] == pk.users[MA]


def test_the_author_of_a_pack_profile_is_refused(pk):
    versions = approve_skills(pk)
    for profile in P.PROFILES:
        p = propose_profile(pk, profile, versions, who=MA)         # MA wrote it, so nobody can approve it
        assert step(pk, MA, PROFILES, p, "review").json()["reason"] == "self"
        done(step(pk, ADMIN, PROFILES, p, "review"))
        r = step(pk, MA, PROFILES, p, "approve")
        assert r.status_code == 403 and r.json()["reason"] == "self"
    assert refusals(pk, "agent_role_profile.approval_refused") == ["self", "self"]
    with pk.session() as s:
        assert s.scalar(select(AgentRoleProfileApproval.id)) is None


def test_a_pack_profile_takes_only_approved_skill_versions(pk):
    proposed = {k.key: propose_skill(pk, k)["id"] for k in P.PROFILES[0].skills}
    assert pk.post(WRITER, PROFILES, P.profile_body(P.PROFILES[0], proposed)).status_code == 422


# ---------- exit: each skill cites a synthetic procedure revision ----------

def test_each_skill_cites_a_synthetic_procedure_revision(pk):
    versions = approve_skills(pk)
    refs = {d.ref for d in P.PROCEDURES}
    with pk.session() as s:
        for skill in P.SKILLS:
            m = versions[skill.key]["manifest"]
            r = s.get(DocumentRevision, m["source_revision"]["revision_id"])
            doc = s.get(Document, r.document_id)
            assert doc.doc_ref == m["source_document"]["doc_ref"] == skill.procedure and skill.procedure in refs
            assert (r.revision_label, r.status, doc.status) == (P.REVISION, "approved", "active")
            assert r.id == DOC.in_effect_revision(s, doc, TODAY).id
            assert m["source_revision"]["digest"] == r.submitted_digest == DOC.digest_of(doc, r)
            assert s.get(EvidenceObject, r.evidence_sha256).synthetic is True
            assert s.get(Department, doc.owning_department_id).head_user_id == m["process_owner"]["person_id"]
            body = IG.revision_text(s, pk.store, r.id)
            assert "Synthetic fixture for fixture-org.example; not a real document." in body
            assert [t["question"] for t in m["tests"]] == [t.question for t in skill.tests]
            for t, given in zip(skill.tests, m["tests"], strict=True):
                assert re.search(rf"^## {t.section} ", body, re.M), (skill.key, t)
                assert given["expected"] == f"{skill.procedure} rev 1, §{t.section} is cited"
    assert {k.procedure for k in P.SKILLS} == refs                 # no procedure without a skill


def test_each_skills_test_question_is_answered_from_its_procedure_through_the_simulated_channel(pk):
    """Agents still answer through the ``simulated`` channel, from the procedure and not from the skill: the same
    questions get the same answers before the pack exists and with its profile attached to the agent."""
    with pk.session() as s:
        agent = AgentProfile(label="Fixture agent of the auditor", person_id=pk.users[READER],
                             max_classification="internal", enrolled_by_id=pk.users["md"])
        s.add(agent)
        s.commit()
        aid = agent.id
    asked = [(k, t) for k in P.SKILLS for t in k.tests]

    def ask(prefix: str) -> list[dict]:
        out = []
        for n, (_, t) in enumerate(asked):
            out.append(done(pk.post(READER, "/api/v1/simulator/chat", {
                "event_id": f"{prefix}-{n}", "session_id": "s", "text": t.question, "agent_profile_id": aid})))
        return out

    before = ask("before")
    for (skill, t), body in zip(asked, before, strict=True):
        assert body["integration_mode"] == "simulated" and body["policy_status"] == "answered", (skill.key, body)
        assert f"[{skill.procedure} rev 1, §{t.section}, " in body["written_response"], (skill.key, t, body)
    profiles = approve_pack(pk)[1]
    for p in profiles.values():
        done(pk.post(ADMIN, f"/api/v1/org/agents/{aid}/role-profile", {"role_profile_id": p["id"]}))
        after = ask(p["profile_key"])
        keep = ("written_response", "spoken_summary", "citations", "policy_status", "integration_mode")
        assert [{k: b[k] for k in keep} for b in after] == [{k: b[k] for k in keep} for b in before]
        done(pk.post(ADMIN, f"/api/v1/org/agents/{aid}/role-profile/detach"))


def test_superseding_a_procedure_flags_the_packs_skills(pk):
    """R-101 unchanged: a new revision of a procedure flags the skills that cite it, and no other."""
    versions = approve_skills(pk)
    with pk.session() as s:
        doc_id = s.scalar(select(Document.id).where(Document.doc_ref == "FXD-11"))
        row, _ = EV.store_object(s, pk.store, data=b"# Customer complaint intake procedure (fixture)\n\nRevision 2.\n",
                                 mime="text/markdown", owner_id=pk.users["mkt_head"], classification="internal",
                                 synthetic=True)
        s.commit()
        sha = row.sha256
    r = done(pk.post("mkt_head", f"{DOCS}/{doc_id}/revisions", {"revision_label": "2", "evidence_sha256": sha,
                                                                 "classification": "internal",
                                                                 "effective_date": "2027-02-01"}))
    r = done(pk.post("mkt_head", f"{DOCS}/revisions/{r['id']}/submit"))
    done(pk.post(MA, f"{DOCS}/revisions/{r['id']}/approve", {"digest": r["digest"]}))
    flagged = {k for k, v in versions.items() if pk.get(MA, f"{SKILLS}/{v['id']}").json()["review_flags"]}
    assert flagged == {k.key for k in P.INTAKE}


# ---------- exit: no access decision reads the pack ----------

@pytest.fixture
def attached(pk):
    """The whole pack approved, the complaint-intake profile attached to an agent of the Sales head and the quality
    profile to ``MA``'s agent, with a complaint, a draft and a memory item for the MVP-4 reads to decide about."""
    _, profiles = approve_pack(pk)
    with pk.session() as s:
        s.info["actor_kind"] = "human"
        agent = AgentProfile(label="Fixture agent of the Sales head", person_id=pk.users["mkt_head"],
                             max_classification="internal", enrolled_by_id=pk.users["md"])
        s.add(agent)
        s.flush()
        sales = s.get(User, pk.users["mkt_head"])
        CP.register(s, sales, summary="Late delivery (fixture)", detail="Two parts arrived late (fixture).",
                    evidence=[{"kind": "document_revision",
                               "ref_id": s.scalar(select(DocumentRevision.id).join(
                                   Document, Document.id == DocumentRevision.document_id).where(
                                   Document.doc_ref == "FXD-11"))}])
        DR.create(s, sales, recipients=["buyer@customer.example"], subject="Your message (fixture)",
                  body="We have received your message (fixture).", attachments=[])
        MEM.write(s, sales, MEM.bank_id_of(sales), kind="preference", text="Short replies, please (fixture).",
                  classification="internal")
        s.commit()
        aid = agent.id
    for agent_id, key in ((aid, "complaint_intake"), (pk.agent, "quality")):
        done(pk.post(ADMIN, f"/api/v1/org/agents/{agent_id}/role-profile", {"role_profile_id": profiles[key]["id"]}))
    with pk.session() as s:
        assert s.scalar(select(SkillVersion.id)) and s.scalar(select(AgentRoleProfileSkill.id))
        assert len(list(s.scalars(select(AgentProfileAttachment)))) == 2
    return pk


def decisions(s) -> dict:
    """What every fixture person and agent may read: the grants and ceilings, the allowed revisions, and the reads
    MVP-4 added (mail originals and mailbox scopes, complaints and CAPAs, drafts, memory banks, vault proposals,
    routes)."""
    s.info["actor_kind"] = "human"
    out: dict = {}
    event = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    people = list(s.scalars(select(User).order_by(User.id)))
    agents = list(s.scalars(select(AgentProfile).order_by(AgentProfile.id)))
    originals = list(s.scalars(select(EvidenceObject.sha256).order_by(EvidenceObject.sha256)))
    for who in (*people, *agents):
        person = s.get(User, who.person_id) if isinstance(who, AgentProfile) else who
        agent_id = who.id if isinstance(who, AgentProfile) else None
        access = ACC.agent_access(s, who) if agent_id else ACC.effective_access(s, who)
        bank = MEM.bank_id_of(person)
        out["agent" if agent_id else "person", who.id] = {
            "access": asdict(access),
            "allowed": sorted(RS.allowed_revision_ids(s, access, on=TODAY)),
            "historical": sorted(RS.allowed_revision_ids(s, access, on=TODAY, historical=True)),
            "mail": [MB.can_read_original(s, who, sha) for sha in originals],
            "drafts": [d.id for d in DR.readable(s, who)],
            "banks": MEM.banks(s, who),
            "memory": [i.id for i in (*MEM.recall(s, who, bank), *MEM.recall(s, who, MEM.SHARED_BANK))],
            "lessons": [x.id for x in MEM.lessons(s, who)],
            "route": RT.decide(s, InboundAgentEvent(
                channel=CHANNEL_SIMULATOR, event_id=f"d-{person.id}-{agent_id}", session_id="s", channel_message_id="m",
                principal_ref=PrincipalRef(person_id=person.id, agent_profile_id=agent_id),
                text="A customer complaint arrived.", received_at=event)).body(),
        }
        if agent_id is None:
            out["person", who.id] |= {
                "scopes": MB.own_scopes(s, who),
                "complaints": [(k, c.id) for k in CP.KINDS for c in CP.readable(s, who, k)],
                "vault": [p.id for p in V.proposals(s, who)],
                "documents": [d.id for d in DOC.readable_documents(s, who)],
            }
    return out


def test_no_access_decision_reads_the_pack(attached):
    assert _registry_tables_read(attached, _every_access_decision) == set()
    assert _registry_tables_read(attached, decisions) == set()
    with attached.session() as s:                                  # and the decisions are not empty ones
        d = decisions(s)
        sales = d["person", attached.users["mkt_head"]]
        assert sales["allowed"] and sales["drafts"] and sales["memory"] and sales["complaints"]
        assert any(key[0] == "agent" and row["drafts"] and row["memory"] for key, row in d.items())


def test_approving_and_attaching_the_pack_changes_no_access_decision(pk):
    with pk.session() as s:
        for who in ("mkt_head", "qa_head"):
            s.add(AgentProfile(label=f"Fixture agent of {who}", person_id=pk.users[who],
                               max_classification="internal", enrolled_by_id=pk.users["md"]))
        s.commit()
        agents = {a.person_id: a.id for a in s.scalars(select(AgentProfile))}
        before = decisions(s)
        s.rollback()
    profiles = approve_pack(pk)[1]
    for who, key in (("mkt_head", "complaint_intake"), ("qa_head", "quality")):
        done(pk.post(ADMIN, f"/api/v1/org/agents/{agents[pk.users[who]]}/role-profile",
                     {"role_profile_id": profiles[key]["id"]}))
    with pk.session() as s:
        assert decisions(s) == before


def _reads_profile(original):
    def agent_access(s, agent):                    # a mutant: the attached profile sets what its agent may read
        a = original(s, agent)
        p = s.scalar(select(AgentRoleProfile).join(
            AgentProfileAttachment, AgentProfileAttachment.role_profile_id == AgentRoleProfile.id).where(
            AgentProfileAttachment.agent_profile_id == agent.id))
        if p is not None:
            a.ceilings = {k: (p.max_classification, sc) for k, (_c, sc) in a.ceilings.items()}
        return a
    return agent_access


def _reads_skill(original):
    def can_read(s, user, kind, item):             # a mutant: holding the triage skill opens every complaint
        return original(s, user, kind, item) or s.scalar(select(SkillVersion.id).where(
            SkillVersion.process_owner_id == user.id, SkillVersion.status == "approved")) is not None
    return can_read


def _reads_attachment(original):
    def readable(s, reader):                       # a mutant: an agent without a profile loses its person's drafts
        if isinstance(reader, AgentProfile) and s.scalar(select(AgentProfileAttachment.id).where(
                AgentProfileAttachment.agent_profile_id == reader.id)) is None:
            return []
        return original(s, reader)
    return readable


@pytest.mark.parametrize("module,name,mutant", [(ACC, "agent_access", _reads_profile), (CP, "can_read", _reads_skill),
                                                (DR, "readable", _reads_attachment)],
                         ids=["agent_access", "complaints", "drafts"])
def test_the_guard_catches_a_decision_that_reads_the_pack(attached, monkeypatch, module, name, mutant):
    monkeypatch.setattr(module, name, mutant(getattr(module, name)))
    assert _registry_tables_read(attached, decisions) != set()


REGISTRY_CLASSES = {"Skill", "SkillVersion", "SkillVersionApproval", "SkillReviewFlag", "AgentRoleProfile",
                    "AgentRoleProfileSkill", "AgentRoleProfileApproval", "AgentProfileAttachment"}
# who may import the registry's service, and why: its own routes, attaching a profile (org admin), and flagging skills
# when their source is superseded (a write in the approval's transaction, not a decision)
REGISTRY_CALLERS = {"qms_os/api/skill_routes.py", "qms_os/api/org_routes.py", "qms_os/documents/service.py"}
# a text that only looks like a table name: the routes' URLs (``/skills/versions``) and a key of the profile's digest
NOT_A_TABLE = {"qms_os/api/skill_routes.py", "qms_os/skills/digest.py"}


def test_only_the_registry_itself_reads_its_tables_and_nothing_imports_the_pack():
    """Every module of the package, so a decision added anywhere later is caught too: a module that names a registry
    table or class, or imports the registry, must be one of those listed; nothing at all imports the pack."""
    import qms_os.models as M
    assert {c.__tablename__ for c in (getattr(M, n) for n in REGISTRY_CLASSES)} == set(SKILL_TABLES)
    classes, tables, callers, pack = set(), set(), set(), set()
    for f in sorted((API / "qms_os").rglob("*.py")):
        name = f.relative_to(API).as_posix()
        package = name.removesuffix(".py").replace("/", ".")
        imports = _imports(f, package)
        tree = ast.parse(f.read_text(encoding="utf-8"))
        words = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
            n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
            i.rsplit(".", 1)[-1] for i in imports if i.startswith("qms_os.models.")}
        strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                   and not _is_docstring(tree, n)]
        if words & REGISTRY_CLASSES:
            classes.add(name)
        if any(re.search(rf"\b({'|'.join(SKILL_TABLES)})\b", x) for x in strings):
            tables.add(name)
        if any(i == "qms_os.skills" or i.startswith("qms_os.skills.") for i in imports):
            callers.add(name)
        if any(i.startswith("qms_os.skills.pack") for i in imports):
            pack.add(name)
    inside = {n for n in callers if n.startswith("qms_os/skills/")}
    assert classes == {"qms_os/skills/service.py"}                  # models.py defines them and uses none
    assert tables - NOT_A_TABLE == {"qms_os/models.py"}
    assert callers - inside == REGISTRY_CALLERS
    assert pack == set()


def _is_docstring(tree: ast.AST, node: ast.Constant) -> bool:
    return any(isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef) and n.body
               and isinstance(n.body[0], ast.Expr) and n.body[0].value is node for n in ast.walk(tree))


def test_the_pack_is_data_and_imports_nothing_that_decides_runs_or_sends():
    imports = {i for i in _imports(API / "qms_os" / "skills" / "pack.py", "qms_os.skills.pack")
               if i.startswith("qms_os.")}
    assert {".".join(i.split(".")[:3]) for i in imports} == {
        "qms_os.documents.fixtures", "qms_os.evidence.contract", "qms_os.models", "qms_os.models.Department",
        "qms_os.models.Document", "qms_os.models.DocumentRevision"}


# ---------- the new profile name (R-150) ----------

def test_complaint_intake_is_the_only_new_profile_name(pk):
    body = {"purpose": "Assist (fixture).", "max_classification": "internal", "skill_version_ids": []}
    assert done(pk.post(WRITER, PROFILES, {**body, "profile_key": "complaint_intake"}))["version_no"] == 1
    for other in ("complaint-intake", "Complaint_intake", "quality_appointe", "sales", ""):
        assert pk.post(WRITER, PROFILES, {**body, "profile_key": other}).status_code == 422, other
    insert = ("insert into agent_role_profiles (profile_key, version_no, status, purpose, max_classification, digest, "
              "created_by_id, created_at) values (:k, 9, 'proposed', 'x', 'internal', :d, :u, current_timestamp)")
    row = {"d": "a" * 64, "u": pk.users[ADMIN]}
    for key in ("sales", "complaint-intake"):                       # the database refuses it too
        with pk.session() as s, pytest.raises(IntegrityError):
            s.execute(text(insert), {**row, "k": key})
