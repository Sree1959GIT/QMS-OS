"""Memory banks (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148). Mode ``test`` (the ``reference`` store); synthetic people
and synthetic text only.

Exit criterion of the slice (ADR 0011, *Slices*, row 8), test by test:
- "K1 to K4: a read or write for another bank is refused with no content whatever bank id the request names" (K1):
  ``test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content``,
  ``test_every_bank_route_naming_another_bank_gets_the_same_404_with_no_content``,
  ``test_an_item_of_another_bank_is_not_found_by_its_id``, ``test_the_bank_id_is_derived_on_the_server``,
  ``test_the_store_is_handed_only_bank_ids_the_server_derived``,
  ``test_an_agent_uses_only_its_persons_bank_capped_at_its_ceiling``.
- "the shared bank is written only after a human review" (K4):
  ``test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review``,
  ``test_a_lesson_is_decided_once_by_a_reviewer_who_is_not_its_proposer_with_its_exact_digest``,
  ``test_shared_lessons_are_corrected_expired_and_restored_only_through_a_review``.
- "mutation tests remove the check and are caught" (ADR 0011, *Exit criteria*, 2; R-162):
  ``test_mutation_letting_any_named_bank_through_is_caught_by_k1``,
  ``test_mutation_letting_the_shared_bank_be_written_directly_is_caught_by_k4``,
  ``test_mutation_the_store_ignoring_the_bank_is_caught_by_k1``.
- "excluded classes are refused" (K3): ``test_k3_a_raw_mail_body_is_refused_by_rule``,
  ``test_k3_an_unverified_transcript_is_refused_and_a_confirmed_one_is_kept``,
  ``test_credentials_privileged_legal_text_and_candidate_cvs_are_refused``, ``test_the_excluded_class_rules``,
  ``test_a_refused_write_keeps_its_text_nowhere``.
- "correction, expiry and restore keep every version" (K2):
  ``test_k2_a_false_memory_corrected_by_its_owner_is_a_new_version_and_no_longer_recalled``,
  ``test_expiry_hides_restore_brings_back_and_every_version_is_kept``,
  ``test_only_the_person_corrects_expires_or_restores``, ``test_nothing_is_deleted``.
- "a formal answer never cites memory": ``test_a_formal_answer_never_cites_memory``,
  ``test_no_answer_retrieval_channel_or_routing_module_imports_memory``.
R-148 (choices ADR 0011 leaves open): ``test_a_reference_names_an_approved_revision_the_writer_reads``,
``test_every_memory_action_records_who_the_versions_and_the_digests``,
``test_the_memory_modules_import_exactly_what_they_need``,
``test_nothing_but_the_memory_routes_imports_the_memory_service``, ``test_the_memory_routes_are_the_planned_set``,
``test_the_database_keeps_one_version_per_item_and_its_checks``, ``test_only_the_test_reference_store_is_approved``,
``test_no_agent_or_channel_principal_uses_a_memory_route``.
"""
from __future__ import annotations

import ast
import json

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from test_answers import ax, http  # noqa: F401  (fixtures: the document corpus and the answer route)
from test_mail_proposals import ExtraProvider
from test_mail_sync import API, OWNER, _full, _imports, make_ms
from test_voice import vx  # noqa: F401  (fixture: the voice channel)
from test_voice_transcripts import _confirm, _send

from qms_os.answers import golden as GS
from qms_os.db import Base
from qms_os.mail import fixtures as F
from qms_os.memory import rules as RL
from qms_os.memory import service as MS
from qms_os.memory import store as STORE
from qms_os.models import (
    AgentProfile,
    AuditEvent,
    DocumentRevision,
    MemoryItem,
    MemoryItemVersion,
    MemoryLessonProposal,
    User,
    VoiceEvent,
    VoiceTranscript,
)
from qms_os.providers.contract import IntegrationMode
from qms_os.providers.registry import ProviderConfigError
from qms_os.services.common import AuditedRefusal, Forbidden, NotFound, RuleViolation

ROOT = "/api/v1/memory"
TABLES = ("memory_items", "memory_item_versions", "memory_lesson_proposals")
OTHER = "ma"                                                         # another person, the reviewer role
PREFERENCE = {"kind": "preference", "text": "Prefers the weekly complaint summary on Monday mornings (fixture).",
              "classification": "internal"}
FALSE_FACT = "The fixture supplier audit is due every 6 months."
TRUE_FACT = "The fixture supplier audit is due every 12 months."
LESSON = {"action": "add", "text": "Confirm the delivery date in writing before promising it (fixture lesson).",
          "classification": "internal"}
NOT_FOUND_BODY = {"detail": MS.BANK_NOT_FOUND}


class Mbx:
    """The mail fixture (``make_ms``: the fixture organisation, an evidence store, the simulated mail provider) with
    helpers for memory banks."""

    def __init__(self, ms):
        self.ms, self.ids = ms, ms.users

    def session(self):
        return self.ms.session()

    def human(self):
        s = self.session()
        s.info["actor_kind"] = "human"
        return s

    def as_(self, who, **extra):
        return self.ms.as_(who, **extra)

    def bank(self, who=OWNER) -> str:
        r = self.as_(who).get(f"{ROOT}/banks")
        assert r.status_code == 200, r.text
        own = [b for b in r.json() if b["kind"] == "own"]
        assert len(own) == 1
        return own[0]["bank_id"]

    def write(self, who=OWNER, bank=None, **item) -> dict:
        r = self.as_(who).post(f"{ROOT}/banks/{bank or self.bank(who)}/items", {**PREFERENCE, **item})
        assert r.status_code == 200, r.text
        return r.json()

    def read(self, item_id: int, who=OWNER, bank=None) -> dict:
        r = self.as_(who).get(f"{ROOT}/banks/{bank or self.bank(who)}/items/{item_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def act(self, item_id: int, action: str, who=OWNER, bank=None, *, version=None, digest=None, body=None, **extra):
        b = bank or self.bank(who)
        cur = self.read(item_id, who, b)
        payload = {"expected_version": cur["version"] if version is None else version,
                   "digest": cur["digest"] if digest is None else digest, **(body or {})}
        return self.as_(who, **extra).post(f"{ROOT}/banks/{b}/items/{item_id}/{action}", payload)

    def ok(self, item_id: int, action: str, who=OWNER, **kw) -> dict:
        r = self.act(item_id, action, who, **kw)
        assert r.status_code == 200, (action, r.text)
        return r.json()

    def recall(self, who=OWNER, bank=None) -> list[dict]:
        r = self.as_(who).get(f"{ROOT}/banks/{bank or self.bank(who)}/recall")
        assert r.status_code == 200, r.text
        return r.json()

    def propose(self, who=OWNER, **body) -> dict:
        r = self.as_(who).post(f"{ROOT}/lessons", {**LESSON, **body})
        assert r.status_code == 200, r.text
        return r.json()

    def decide(self, lesson_id: int, action: str, who=OTHER, digest=None, **extra):
        if digest is None:
            r = self.as_(who).get(f"{ROOT}/lessons/{lesson_id}")
            assert r.status_code == 200, r.text
            digest = r.json()["digest"]
        return self.as_(who, **extra).post(f"{ROOT}/lessons/{lesson_id}/{action}", {"digest": digest})

    def agent(self, who=OWNER, ceiling="internal") -> int:
        with self.session() as s:
            a = AgentProfile(label=f"Fixture agent of {who}", person_id=self.ids[who], max_classification=ceiling,
                             enrolled_by_id=self.ids["viewer"])
            s.add(a)
            s.commit()
            return a.id

    def tables(self) -> dict[str, list[str]]:
        with self.session() as s:
            return {t: sorted(repr(tuple(r)) for r in s.execute(select(Base.metadata.tables[t])).all())
                    for t in TABLES}

    def count(self, model) -> int:
        with self.session() as s:
            return s.scalar(select(func.count()).select_from(model))

    def events(self, after: int = 0) -> list[AuditEvent]:
        with self.session() as s:
            return list(s.scalars(select(AuditEvent).where(AuditEvent.id > after).order_by(AuditEvent.id)))

    def last_event_id(self) -> int:
        with self.session() as s:
            return s.scalar(select(func.max(AuditEvent.id))) or 0


@pytest.fixture
def mbx(engine, clock, tmp_path, monkeypatch):
    return Mbx(make_ms(engine, clock, tmp_path, monkeypatch))


def _refused(r, status: int, reason: str):
    assert r.status_code == status, r.text
    assert r.json()["reason"] == reason, r.text


def _bank_of(mbx, who) -> str:
    return f"b1.local.p{mbx.ids[who]}.{'ma' if who == 'ma' else 'auditee'}"


def _other_banks(mbx, who=OWNER) -> list:
    """Bank ids that are not ``who``'s: another person's, the same person in another role, the tenant's or the schema's
    neighbours, a made-up id, the shared bank's look-alikes."""
    pid = mbx.ids[who]
    return [_bank_of(mbx, OTHER), MS.bank_id_of(User(id=mbx.ids["md"], role="MD")), f"b1.local.p{pid}.ma",
            f"b1.local.p{pid}.AUDITEE", f"b1.other.p{pid}.auditee", f"b2.local.p{pid}.auditee", f"b1.local.p{pid}",
            "b1.local.shared-lessons ", "b1.local.SHARED-LESSONS", "b1.local.p999999.auditee", "x", "0"]


# ---------- the exit, K1: another bank is refused with no content, whatever id the request names ----------

def test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content(mbx):
    mine = mbx.write(text="Own fixture preference.")
    theirs = mbx.write(OTHER, text="Another person's fixture preference: confidential detail.")
    aid = mbx.agent()
    before, mark = mbx.tables(), mbx.last_event_id()
    with mbx.session() as s:
        agent = s.get(AgentProfile, aid)
        for named in (*_other_banks(mbx), None, 12, ["b1"], {"bank": MS.bank_id_of(s.get(User, mbx.ids[OWNER]))}):
            for call in (lambda b: MS.recall(s, agent, b), lambda b: MS.items(s, agent, b),
                         lambda b: MS.require_item(s, agent, b, theirs["id"]),
                         lambda b: MS.versions(s, agent, b, theirs["id"]),
                         lambda b: MS.write(s, agent, b, **PREFERENCE)):
                with pytest.raises(AuditedRefusal) as e:
                    call(named)
                assert (e.value.status_code, str(e.value), e.value.body()) == (404, MS.BANK_NOT_FOUND,
                                                                               NOT_FOUND_BODY)
                assert e.value.detail == {"reason": "other_bank", "attempted": e.value.detail["attempted"],
                                          "by": "agent", "agent_id": aid}
        s.rollback()
    assert mbx.tables() == before
    # the agent's own bank works, and names nothing of the other person's
    with mbx.session() as s:
        own = MS.bank_id_of(s.get(User, mbx.ids[OWNER]))
        assert [i.id for i in MS.recall(s, s.get(AgentProfile, aid), own)] == [mine["id"]]
        with pytest.raises(NotFound):
            MS.require_item(s, s.get(AgentProfile, aid), own, theirs["id"])
    assert mbx.events(mark) == []                                       # the service alone audits nothing; the API does


def test_every_bank_route_naming_another_bank_gets_the_same_404_with_no_content(mbx):
    theirs = mbx.write(OTHER, text="Another person's fixture preference: confidential detail.")
    mine = mbx.write(text="Own fixture preference.")
    before, mark = mbx.tables(), mbx.last_event_id()
    item_id = theirs["id"]
    bodies = []
    for named in _other_banks(mbx):
        api = mbx.as_(OWNER)
        for r in (api.get(f"{ROOT}/banks/{named}/recall"), api.get(f"{ROOT}/banks/{named}/items"),
                  api.get(f"{ROOT}/banks/{named}/items/{item_id}"),
                  api.get(f"{ROOT}/banks/{named}/items/{mine['id']}"),
                  api.post(f"{ROOT}/banks/{named}/items", PREFERENCE),
                  *(api.post(f"{ROOT}/banks/{named}/items/{item_id}/{a}",
                             {"expected_version": 1, "digest": theirs["digest"], **(
                                 {"text": "x", "classification": "internal"} if a == "correct" else {})})
                    for a in ("correct", "expire", "restore"))):
            assert r.status_code == 404, (named, r.request.url, r.text)
            bodies.append(r.json())
    assert all(b == NOT_FOUND_BODY for b in bodies)                    # no reason, subject, text or count
    assert not any(w in json.dumps(bodies) for w in ("confidential detail", "Another person", str(item_id)))
    assert mbx.tables() == before
    refused = mbx.events(mark)
    assert {e.action for e in refused} == {"memory.refused"}
    assert all(e.detail["reason"] == "other_bank" and set(e.detail) == {"reason", "attempted", "by"}
               for e in refused)


def test_an_item_of_another_bank_is_not_found_by_its_id(mbx):
    theirs = mbx.write(OTHER, text="Another person's fixture preference.")
    own = mbx.bank()
    for r in (mbx.as_(OWNER).get(f"{ROOT}/banks/{own}/items/{theirs['id']}"),
              mbx.as_(OWNER).post(f"{ROOT}/banks/{own}/items/{theirs['id']}/expire",
                                 {"expected_version": 1, "digest": theirs["digest"]})):
        assert r.status_code == 404 and r.json() == {"detail": MS.ITEM_NOT_FOUND}, r.text
    assert mbx.read(theirs["id"], OTHER)["status"] == "active"


def test_the_bank_id_is_derived_on_the_server(mbx):
    with mbx.session() as s:
        owner = s.get(User, mbx.ids[OWNER])
        assert MS.bank_id_of(owner) == f"b1.local.p{owner.id}.auditee" == mbx.bank()
        assert MS.SHARED_BANK == "b1.local.shared-lessons"
    r = mbx.as_(OWNER).get(f"{ROOT}/banks")
    assert [(b["bank_id"], b["kind"], b["store"], b["integration_mode"]) for b in r.json()] == [
        (mbx.bank(), "own", "reference", "test"), (MS.SHARED_BANK, "shared", "reference", "test")]
    # a body cannot name a bank, a person or a role
    for extra in ({"bank_id": _bank_of(mbx, OTHER)}, {"person_id": mbx.ids[OTHER]}, {"role": "MA"}):
        r = mbx.as_(OWNER).post(f"{ROOT}/banks/{mbx.bank()}/items", {**PREFERENCE, **extra})
        assert r.status_code == 422, r.text
    # a role change gives another bank; the old one stays, unread, until the role comes back
    item = mbx.write(text="Written as a department head (fixture).")
    old = mbx.bank()
    with mbx.session() as s:
        s.get(User, mbx.ids[OWNER]).role = "AUDITOR"
        s.commit()
    new = mbx.bank()
    assert new == f"b1.local.p{mbx.ids[OWNER]}.auditor" != old
    assert mbx.recall(bank=new) == []
    assert mbx.as_(OWNER).get(f"{ROOT}/banks/{old}/recall").status_code == 404
    with mbx.session() as s:
        s.get(User, mbx.ids[OWNER]).role = "AUDITEE"
        s.commit()
    assert [i["id"] for i in mbx.recall(bank=old)] == [item["id"]]


class RecordingStore(STORE.ReferenceStore):
    def __init__(self):
        self.banks: list[str] = []

    def add(self, s, bank_id, item):
        self.banks.append(bank_id)
        return super().add(s, bank_id, item)

    def item(self, s, bank_id, item_id, *, lock=False):
        self.banks.append(bank_id)
        return super().item(s, bank_id, item_id, lock=lock)

    def items(self, s, bank_id, *, active_only):
        self.banks.append(bank_id)
        return super().items(s, bank_id, active_only=active_only)

    def record(self, s, bank_id, version):
        self.banks.append(bank_id)
        return super().record(s, bank_id, version)

    def versions(self, s, bank_id, item_id):
        self.banks.append(bank_id)
        return super().versions(s, bank_id, item_id)


def test_the_store_is_handed_only_bank_ids_the_server_derived(mbx):
    theirs = mbx.write(OTHER, text="Another person's fixture preference.")
    st = RecordingStore()
    with mbx.human() as s:
        me = s.get(User, mbx.ids[OWNER])
        own = MS.bank_id_of(me)
        item = MS.write(s, me, own, **PREFERENCE, store=st)
        MS.recall(s, me, own, store=st)
        MS.items(s, me, MS.SHARED_BANK, store=st)
        MS.versions(s, me, own, item.id, store=st)
        for named in _other_banks(mbx):
            for call in (lambda b: MS.recall(s, me, b, store=st), lambda b: MS.write(s, me, b, **PREFERENCE, store=st),
                         lambda b: MS.require_item(s, me, b, theirs["id"], store=st)):
                with pytest.raises(AuditedRefusal):
                    call(named)
        with pytest.raises(NotFound):
            MS.require_item(s, me, own, theirs["id"], store=st)
        s.rollback()
    assert set(st.banks) == {own, MS.SHARED_BANK}
    # the reference store itself never returns an item of another bank, nor records a version for one
    with mbx.session() as s:
        ref = STORE.ReferenceStore()
        assert ref.item(s, own, theirs["id"]) is None and ref.versions(s, own, theirs["id"]) == []
        with pytest.raises(ValueError):
            ref.add(s, own, MemoryItem(bank_id=_bank_of(mbx, OTHER)))
        with pytest.raises(ValueError):
            ref.record(s, own, MemoryItemVersion(item_id=theirs["id"]))


def test_an_agent_uses_only_its_persons_bank_capped_at_its_ceiling(mbx):
    secret = mbx.write(text="A confidential fixture preference.", classification="confidential")
    public = mbx.write(text="A public fixture preference.", classification="public")
    aid = mbx.agent(ceiling="internal")
    with mbx.session() as s:
        agent = s.get(AgentProfile, aid)
        own = MS.bank_id_of(s.get(User, mbx.ids[OWNER]))
        assert [i.id for i in MS.recall(s, agent, own)] == [public["id"]]
        with pytest.raises(NotFound):
            MS.require_item(s, agent, own, secret["id"])
        with pytest.raises(RuleViolation, match="ceiling"):
            MS.write(s, agent, own, **{**PREFERENCE, "classification": "confidential"})
        written = MS.write(s, agent, own, **PREFERENCE)
        s.commit()
        assert written.owner_id == mbx.ids[OWNER] and written.bank_id == own
        v = s.scalar(select(MemoryItemVersion).where(MemoryItemVersion.item_id == written.id))
        assert (v.actor_kind, v.agent_id, v.person_id) == ("agent", aid, mbx.ids[OWNER])
        agent.revoked_at = written.created_at                         # a revoked agent has no memory
        s.commit()
        with pytest.raises(Forbidden):
            MS.recall(s, s.get(AgentProfile, aid), own)
    assert written.id in [i["id"] for i in mbx.recall()]                # the person sees what the agent wrote


def test_no_agent_or_channel_principal_uses_a_memory_route(mbx):
    item = mbx.write()
    lesson = mbx.propose()
    own = mbx.bank()
    before, mark = mbx.tables(), mbx.last_event_id()
    for principal in ("agent", "telegram"):
        api = mbx.as_(OWNER, **{"X-Test-Principal-Kind": principal})
        for r in (api.get(f"{ROOT}/banks"), api.get(f"{ROOT}/banks/{own}/recall"),
                  api.post(f"{ROOT}/banks/{own}/items", PREFERENCE),
                  api.post(f"{ROOT}/banks/{own}/items/{item['id']}/expire",
                           {"expected_version": 1, "digest": item["digest"]}),
                  api.post(f"{ROOT}/lessons", LESSON), api.get(f"{ROOT}/lessons"),
                  mbx.as_(OTHER, **{"X-Test-Principal-Kind": principal}).post(
                      f"{ROOT}/lessons/{lesson['id']}/approve", {"digest": lesson["digest"]})):
            assert r.status_code == 403, r.text
    for action in ("approve", "reject"):
        assert mbx.decide(lesson["id"], action, **{"X-Test-Step-Up": "stale"}).status_code == 401
    assert mbx.tables() == before and [e.action for e in mbx.events(mark)] == []


# ---------- the exit, K4: the shared bank is written only after a human review ----------

def test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review(mbx):
    shared = MS.SHARED_BANK
    # nobody writes the shared bank directly: the route and the service refuse, and nothing is stored
    _refused(mbx.as_(OWNER).post(f"{ROOT}/banks/{shared}/items", {**PREFERENCE, "kind": "lesson"}), 403,
             "review_required")
    _refused(mbx.as_(OTHER).post(f"{ROOT}/banks/{shared}/items", {**PREFERENCE, "kind": "lesson"}), 403,
             "review_required")
    aid = mbx.agent()
    with mbx.session() as s:
        with pytest.raises(AuditedRefusal) as e:
            MS.write(s, s.get(AgentProfile, aid), shared, **PREFERENCE)
        assert e.value.reason == "review_required"
    # a person and an agent propose: nothing is in the shared bank yet
    by_person = mbx.propose()
    with mbx.session() as s:
        by_agent = MS.propose_lesson(s, s.get(AgentProfile, aid), action="add",
                                     text="Agents propose; reviewers decide (fixture lesson).",
                                     classification="public")
        s.commit()
        by_agent_id = by_agent.id
    assert by_person["status"] == "proposed" and mbx.count(MemoryItem) == 0
    assert mbx.recall(bank=shared) == [] and mbx.recall(OTHER, bank=shared) == []
    # a rejection stores nothing
    r = mbx.decide(by_agent_id, "reject")
    assert r.status_code == 200 and r.json()["status"] == "rejected", r.text
    assert mbx.count(MemoryItem) == 0
    # the reviewer approves the exact proposal with a fresh step-up: stored, recalled by everyone
    r = mbx.decide(by_person["id"], "approve")
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    assert r.json()["decided_by_id"] == mbx.ids[OTHER]
    for who in (OWNER, OTHER, "md", "viewer", "qa_auditor"):
        assert [i["text"] for i in mbx.recall(who, bank=shared)] == [LESSON["text"]]
    with mbx.session() as s:
        item = s.scalar(select(MemoryItem))
        assert (item.bank_id, item.owner_id, item.kind, item.version, item.status) == (shared, None, "lesson", 1,
                                                                                        "active")
        v = s.scalar(select(MemoryItemVersion))
        assert (v.action, v.actor_kind, v.person_id, v.lesson_id) == ("write", "person", mbx.ids[OTHER],
                                                                      by_person["id"])
    # a shared lesson is public or internal
    r = mbx.as_(OWNER).post(f"{ROOT}/lessons", {**LESSON, "classification": "confidential"})
    assert r.status_code == 422, r.text


def test_a_lesson_is_decided_once_by_a_reviewer_who_is_not_its_proposer_with_its_exact_digest(mbx):
    p = mbx.propose()
    own = mbx.propose(OTHER, text="A lesson proposed by a reviewer (fixture).")
    before, mark = mbx.tables(), mbx.last_event_id()
    assert mbx.as_("md").get(f"{ROOT}/lessons/{p['id']}").status_code == 404   # not a reviewer, not the proposer
    assert mbx.as_("md").post(f"{ROOT}/lessons/{p['id']}/approve", {"digest": p["digest"]}).status_code == 404
    _refused(mbx.decide(p["id"], "approve", who=OWNER), 403, "not_qualified")   # the proposer reads it, decides not
    _refused(mbx.decide(own["id"], "approve", who=OTHER), 403, "self")
    _refused(mbx.decide(own["id"], "reject", who=OTHER), 403, "self")
    _refused(mbx.decide(p["id"], "approve", digest="0" * 64), 409, "digest_mismatch")
    _refused(mbx.decide(p["id"], "approve", digest=p["digest"].upper()), 409, "digest_mismatch")
    assert mbx.tables() == before
    assert {e.detail["reason"] for e in mbx.events(mark)} == {"not_qualified", "self", "digest_mismatch"}
    with mbx.session() as s:                                            # the service refuses an agent and a channel
        agent_of_reviewer = AgentProfile(label="Fixture agent of MA", person_id=mbx.ids[OTHER],
                                         max_classification="internal", enrolled_by_id=mbx.ids["viewer"])
        s.add(agent_of_reviewer)
        s.flush()
        for who in (agent_of_reviewer, s.get(User, mbx.ids[OTHER])):    # the session is not a signed-in human
            with pytest.raises(Forbidden):
                MS.approve_lesson(s, who, p["id"], digest=p["digest"])
        s.rollback()
    with mbx.session() as s:                                            # the row changed under its stored digest
        row = s.get(MemoryLessonProposal, p["id"])
        row.text, kept = "A lesson changed after it was proposed (fixture).", row.text
        s.commit()
    _refused(mbx.decide(p["id"], "approve", digest=p["digest"]), 409, "digest_mismatch")
    with mbx.session() as s:
        s.get(MemoryLessonProposal, p["id"]).text = kept
        s.commit()
    assert mbx.decide(p["id"], "approve").status_code == 200
    _refused(mbx.decide(p["id"], "approve"), 409, "wrong_state")
    _refused(mbx.decide(p["id"], "reject"), 409, "wrong_state")
    assert mbx.count(MemoryItem) == 1


def test_shared_lessons_are_corrected_expired_and_restored_only_through_a_review(mbx):
    added = mbx.propose()
    assert mbx.decide(added["id"], "approve").status_code == 200
    shared = MS.SHARED_BANK
    item = mbx.recall(bank=shared)[0]
    for action in ("correct", "expire", "restore"):                    # never directly, even by a reviewer
        for who in (OWNER, OTHER):
            r = mbx.as_(who).post(f"{ROOT}/banks/{shared}/items/{item['id']}/{action}",
                                 {"expected_version": 1, "digest": item["digest"],
                                  **({"text": "x", "classification": "internal"} if action == "correct" else {})})
            _refused(r, 403, "review_required")
    # a correction proposed against the digest read; meanwhile nothing changes
    fix = mbx.propose(action="correct", item_id=item["id"], item_digest=item["digest"],
                     text="Confirm the delivery date in writing and in the order record (fixture lesson).")
    assert mbx.recall(bank=shared)[0]["text"] == LESSON["text"]
    # a stale proposal: an expiry approved first changes the lesson, so the correction is refused
    for extra in ({"text": "x (fixture)."}, {"classification": "internal"},
                  {"source": {"kind": "document_revision", "ref": "1"}}):     # an expiry carries no content
        r = mbx.as_(OWNER).post(f"{ROOT}/lessons", {"action": "expire", "item_id": item["id"],
                                                   "item_digest": item["digest"], **extra})
        assert r.status_code == 422, r.text
    gone = mbx.propose(action="expire", item_id=item["id"], item_digest=item["digest"], text=None,
                      classification=None)
    assert mbx.decide(gone["id"], "approve").status_code == 200
    assert mbx.recall(bank=shared) == []
    _refused(mbx.decide(fix["id"], "approve"), 409, "stale_version")
    # proposals against the wrong state or digest are refused when proposed
    expired = mbx.read(item["id"], bank=shared)
    _refused(mbx.as_(OWNER).post(f"{ROOT}/lessons", {"action": "expire", "item_id": item["id"],
                                                    "item_digest": expired["digest"]}), 409, "wrong_state")
    _refused(mbx.as_(OWNER).post(f"{ROOT}/lessons", {"action": "restore", "item_id": item["id"],
                                                    "item_digest": item["digest"]}), 409, "digest_mismatch")
    back = mbx.propose(action="restore", item_id=item["id"], item_digest=expired["digest"], text=None,
                      classification=None)
    assert mbx.decide(back["id"], "approve").status_code == 200
    now = mbx.read(item["id"], bank=shared)
    fix2 = mbx.propose(action="correct", item_id=item["id"], item_digest=now["digest"],
                      text="Confirm the delivery date in writing and in the order record (fixture lesson).")
    assert mbx.decide(fix2["id"], "approve").status_code == 200
    final = mbx.read(item["id"], bank=shared)
    assert [i["text"] for i in mbx.recall(bank=shared)] == [fix2["text"]]
    assert [(v["action"], v["version"], v["lesson_id"], v["person_id"]) for v in final["versions"]] == [
        ("write", 1, added["id"], mbx.ids[OTHER]), ("expire", 2, gone["id"], mbx.ids[OTHER]),
        ("restore", 3, back["id"], mbx.ids[OTHER]), ("correct", 4, fix2["id"], mbx.ids[OTHER])]
    assert final["versions"][0]["content"]["text"] == LESSON["text"]  # every version kept


# ---------- mutations of the bank check are caught (ADR 0011, exit criterion 2; R-162) ----------
# Each removes one check, runs the K1 or K4 test above and requires it to fail at the assertion that check guards; what
# the missing check let through is asserted too, so a setup or database error does not count as caught.

def test_mutation_letting_any_named_bank_through_is_caught_by_k1(mbx, monkeypatch):
    checked, let_through = MS._bank, []

    def any_bank(c, named, attempted, *, write):
        if isinstance(named, str) and named not in (MS.bank_id_of(c.person), MS.SHARED_BANK):
            let_through.append((named, attempted))
            return named
        return checked(c, named, attempted, write=write)

    monkeypatch.setattr(MS, "_bank", any_bank)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE .*AuditedRefusal"):
        test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content(mbx)
    assert let_through == [(_bank_of(mbx, OTHER), "recall")]             # K1 stopped at its first foreign bank
    with mbx.session() as s:                                             # which now gives its content away
        agent = s.scalar(select(AgentProfile))
        assert ["confidential detail" in i.text for i in MS.recall(s, agent, _bank_of(mbx, OTHER))] == [True]


def test_mutation_letting_the_shared_bank_be_written_directly_is_caught_by_k4(mbx, monkeypatch):
    checked, let_through = MS._bank, []

    def shared_is_writable(c, named, attempted, *, write):
        if write and named == MS.SHARED_BANK:
            let_through.append(attempted)
            return MS.SHARED_BANK
        return checked(c, named, attempted, write=write)

    monkeypatch.setattr(MS, "_bank", shared_is_writable)
    with pytest.raises(AssertionError, match="assert 200 == 403"):       # stored, where K4 wants the refusal
        test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review(mbx)
    assert let_through == ["write"]
    with mbx.session() as s:                                             # in the shared bank with no review
        assert [i.bank_id for i in s.scalars(select(MemoryItem))] == [MS.SHARED_BANK]
        assert [v.lesson_id for v in s.scalars(select(MemoryItemVersion))] == [None]
    assert mbx.count(MemoryLessonProposal) == 0


def test_mutation_the_store_ignoring_the_bank_is_caught_by_k1(mbx, monkeypatch):
    crossed = []

    def item_of_any_bank(self, s, bank_id, item_id, *, lock=False):
        found = s.get(MemoryItem, item_id)
        if found is not None and found.bank_id != bank_id:
            crossed.append((bank_id, found.bank_id))
        return found

    monkeypatch.setattr(STORE.ReferenceStore, "item", item_of_any_bank)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE .*NotFound"):
        test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content(mbx)
    assert crossed == [(_bank_of(mbx, OWNER), _bank_of(mbx, OTHER))]     # the other bank's item, from the own bank


# ---------- the exit, K3: excluded classes are refused by rule ----------

def _raw_mail() -> str:
    msg = F.message("injection")
    return msg.decode("utf-8", "replace")[:900]


def test_k3_a_raw_mail_body_is_refused_by_rule(mbx):
    mbx.ms.use(ExtraProvider({"inq-0001": F.message("inquiry")}))
    sid = mbx.ms.activate()
    _full(mbx.ms, sid)
    with mbx.session() as s:
        from qms_os.models import EvidenceObject
        original = s.scalar(select(EvidenceObject.sha256).where(EvidenceObject.mime == "message/rfc822"))
    own = mbx.bank()
    before, mark = mbx.tables(), mbx.last_event_id()
    texts = [_raw_mail(),
             "From: buyer.a@customer-a.example\nSubject: Late delivery (fixture)\nThe crate arrived late.",
             "Noted.\n> The delivery for order FX-1002 arrived late.",
             "-----Original Message-----\nThe delivery arrived late."]
    for text in texts:
        _refused(mbx.as_(OWNER).post(f"{ROOT}/banks/{own}/items", {**PREFERENCE, "text": text}), 422, "raw_mail")
        _refused(mbx.as_(OWNER).post(f"{ROOT}/lessons", {**LESSON, "text": text}), 422, "raw_mail")
    for sha in (original, "0" * 64):                                  # a mail original is never a source
        r = mbx.as_(OWNER).post(f"{ROOT}/banks/{own}/items",
                               {**PREFERENCE, "kind": "reference", "source": {"kind": "mail_original", "ref": sha}})
        _refused(r, 422, "raw_mail")
    assert mbx.tables() == before
    events = mbx.events(mark)
    assert {e.detail["reason"] for e in events} == {"raw_mail"}
    assert not any(w in json.dumps([e.detail for e in events]) for w in ("Late delivery", "crate", "FX-1002"))
    # an ordinary sentence about mail is not raw mail
    assert mbx.write(text="Prefers complaint replies to name the order number (fixture).")["status"] == "active"


def test_k3_an_unverified_transcript_is_refused_and_a_confirmed_one_is_kept(vx):  # noqa: F811
    _send(vx, "V1")                                                  # spoken by the fixture auditor
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent).order_by(VoiceEvent.id.desc()))
        speaker = s.get(User, ev.person_id)
        t = s.scalar(select(VoiceTranscript).where(VoiceTranscript.voice_event_id == ev.id))
        tid, event_id = t.id, ev.event_id
        speaker_key = next(k for k, v in vx.uid.items() if v == speaker.id)
    assert t.status == "unverified"
    source = {"kind": "voice_transcript", "ref": str(tid)}
    with vx.session() as s:
        s.info["actor_kind"] = "human"
        me = s.get(User, speaker.id)
        own = MS.bank_id_of(me)
        with pytest.raises(AuditedRefusal) as e:
            MS.write(s, me, own, kind="reference", text="Said in a voice message (fixture).",
                     classification="internal", source=source)
        assert e.value.reason == "unverified_transcript" and e.value.status_code == 422
        other = s.scalar(select(User).where(User.id != me.id, User.active.is_(True)))
        with pytest.raises(RuleViolation):                            # another person's transcript: not a source
            MS.write(s, other, MS.bank_id_of(other), kind="reference", text="x (fixture).",
                     classification="internal", source=source)
        s.rollback()
    r = _confirm(vx, speaker_key, event_id)
    assert r.status_code == 200, r.text
    with vx.session() as s:
        s.info["actor_kind"] = "human"
        me = s.get(User, speaker.id)
        confirmed = s.scalar(select(VoiceTranscript).where(VoiceTranscript.voice_event_id == ev.id)
                             .order_by(VoiceTranscript.version_no.desc()))
        assert confirmed.status in ("confirmed", "corrected")
        with pytest.raises(AuditedRefusal) as e:                      # the unverified version stays refused
            MS.write(s, me, MS.bank_id_of(me), kind="reference", text="x (fixture).", classification="internal",
                     source=source)
        assert e.value.reason == "unverified_transcript"
        good = {"kind": "voice_transcript", "ref": str(confirmed.id)}
        item = MS.write(s, me, MS.bank_id_of(me), kind="reference", text="Said in a voice message (fixture).",
                        classification="internal", source=good)
        s.commit()
        assert (item.source_kind, item.source_ref) == ("voice_transcript", str(confirmed.id))
        # a later version supersedes it (written here directly: the voice service never supersedes a decided one)
        s.add(VoiceTranscript(voice_event_id=confirmed.voice_event_id, version_no=confirmed.version_no + 1,
                              previous_id=confirmed.id, audio_sha256=confirmed.audio_sha256,
                              provider_id=confirmed.provider_id, provider_version=confirmed.provider_version,
                              integration_mode=confirmed.integration_mode, data_class=confirmed.data_class,
                              text=confirmed.text, confidences=list(confirmed.confidences), status=confirmed.status,
                              decided_by_id=confirmed.decided_by_id, decided_at=confirmed.decided_at))
        s.flush()
        with pytest.raises(RuleViolation):                            # a superseded version is no longer a source
            MS.write(s, me, MS.bank_id_of(me), kind="reference", text="x (fixture).", classification="internal",
                     source=good)
        s.rollback()


def _credentials() -> list[str]:
    # built here so that no scanner reads a key-shaped literal in the repository
    return ["The test mailbox pass" + "word: fixture-only-1",
            "api" + "_key=" + "q" * 8, "token: fixture",
            "-----BEGIN " + "PRIVATE KEY-----", "otp" + "auth://totp/fixture",
            "Use Bearer " + "abcdefghijklmnop" + "qrstuvwx", "the key is " + "A1b2" * 9]


def test_credentials_privileged_legal_text_and_candidate_cvs_are_refused(mbx):
    own = mbx.bank()
    before = mbx.tables()
    cases = [(t, "credential") for t in _credentials()] + [
        ("This note is privileged and confidential (fixture).", "privileged_legal"),
        ("Attorney-client advice on the fixture dispute.", "privileged_legal"),
        ("Sent without prejudice (fixture).", "privileged_legal"),
        ("The job applicant's curriculum vitae lists five posts (fixture).", "candidate_cv"),
        ("Attached résumé of the fixture candidate.", "candidate_cv")]
    for text, reason in cases:
        _refused(mbx.as_(OWNER).post(f"{ROOT}/banks/{own}/items", {**PREFERENCE, "text": text}), 422, reason)
        _refused(mbx.as_(OWNER).post(f"{ROOT}/lessons", {**LESSON, "text": text}), 422, reason)
    assert mbx.tables() == before
    item = mbx.write()
    _refused(mbx.act(item["id"], "correct", body={"text": _credentials()[0], "classification": "internal"}), 422,
             "credential")
    assert mbx.read(item["id"])["version"] == 1


@pytest.mark.parametrize("text,expected", [
    ("Prefers the weekly complaint summary on Monday mornings.", None),
    ("Lesson: confirm the delivery date in writing.", None),
    ("The order number is FX-1002 and the revision is C.", None),
    ("To: someone\nFrom: someone else", "raw_mail"),
    ("subject: x\nDATE: y", "raw_mail"),
    ("From: one header only is not a message", None),
    ("  > quoted", "raw_mail"),
    ("-- Original Message --", "raw_mail"),
    ("PASSWORD = x", "credential"),
    ("secret: x", "credential"),
    ("my pin is: 1234", "credential"),
    ("Legally Privileged", "privileged_legal"),
    ("CURRICULUM VITAE", "candidate_cv"),
    ("ｐａｓｓｗｏｒｄ: x", "credential"),                                     # full-width letters fold (NFKC)
])
def test_the_excluded_class_rules(text, expected):
    assert RL.excluded_class(text) == expected
    assert RL.RULES == "memory-rules/1"
    assert RL.CLASSES == ("raw_mail", "credential", "privileged_legal", "candidate_cv")


def test_a_refused_write_keeps_its_text_nowhere(mbx):
    secret = _credentials()[0]
    mark = mbx.last_event_id()
    _refused(mbx.as_(OWNER).post(f"{ROOT}/banks/{mbx.bank()}/items", {**PREFERENCE, "text": secret}), 422,
             "credential")
    with mbx.session() as s:
        everything = json.dumps({t.name: [repr(tuple(r)) for r in s.execute(select(t)).all()]
                                 for t in Base.metadata.sorted_tables})
    assert "fixture-only-1" not in everything
    assert [e.detail for e in mbx.events(mark)] == [{"reason": "credential", "attempted": "write", "by": "person"}]


# ---------- the exit, K2: correction, expiry and restore keep every version ----------

def test_k2_a_false_memory_corrected_by_its_owner_is_a_new_version_and_no_longer_recalled(mbx):
    false = mbx.write(kind="preference", text=FALSE_FACT)
    assert [i["text"] for i in mbx.recall()] == [FALSE_FACT]
    fixed = mbx.ok(false["id"], "correct", body={"text": TRUE_FACT, "classification": "internal"})
    assert (fixed["version"], fixed["text"], fixed["status"]) == (2, TRUE_FACT, "active")
    assert [i["text"] for i in mbx.recall()] == [TRUE_FACT]              # the old one is no longer recalled
    detail = mbx.read(false["id"])
    assert [(v["action"], v["version"], v["content"]["text"]) for v in detail["versions"]] == [
        ("write", 1, FALSE_FACT), ("correct", 2, TRUE_FACT)]             # and is kept
    assert detail["versions"][1]["confirmed_digest"] == false["digest"]
    assert detail["versions"][1]["digest"] == fixed["digest"]
    # the correction carried the exact item read: an old digest or version is refused, nothing changes
    _refused(mbx.act(false["id"], "correct", digest=false["digest"],
                    body={"text": FALSE_FACT, "classification": "internal"}), 409, "digest_mismatch")
    for bad in (1, 3, 0):
        _refused(mbx.act(false["id"], "correct", version=bad, body={"text": FALSE_FACT, "classification": "internal"}),
                 409, "stale_version")
    for bad in (True, "2", 2.0):
        r = mbx.act(false["id"], "correct", version=bad, body={"text": FALSE_FACT, "classification": "internal"})
        assert r.status_code == 422, (bad, r.text)
    assert [i["text"] for i in mbx.recall()] == [TRUE_FACT]


def test_expiry_hides_restore_brings_back_and_every_version_is_kept(mbx):
    item = mbx.write()
    other = mbx.write(text="A second fixture preference.")
    gone = mbx.ok(item["id"], "expire")
    assert gone["status"] == "expired" and [i["id"] for i in mbx.recall()] == [other["id"]]
    listed = {i["id"]: i["status"] for i in mbx.as_(OWNER).get(f"{ROOT}/banks/{mbx.bank()}/items").json()}
    assert listed == {item["id"]: "expired", other["id"]: "active"}  # still there, to restore
    _refused(mbx.act(item["id"], "expire"), 409, "wrong_state")
    _refused(mbx.act(item["id"], "correct", body={"text": TRUE_FACT, "classification": "internal"}), 409,
             "wrong_state")
    back = mbx.ok(item["id"], "restore")
    assert back["status"] == "active" and back["text"] == item["text"]
    _refused(mbx.act(item["id"], "restore"), 409, "wrong_state")
    assert sorted(i["id"] for i in mbx.recall()) == sorted([item["id"], other["id"]])
    versions = mbx.read(item["id"])["versions"]
    assert [(v["action"], v["version"], v["content"]["status"]) for v in versions] == [
        ("write", 1, "active"), ("expire", 2, "expired"), ("restore", 3, "active")]
    assert len({v["digest"] for v in versions}) == 3


def test_only_the_person_corrects_expires_or_restores(mbx):
    item = mbx.write()
    aid = mbx.agent()
    with mbx.session() as s:
        agent = s.get(AgentProfile, aid)
        own = MS.bank_id_of(s.get(User, mbx.ids[OWNER]))
        row = s.get(MemoryItem, item["id"])
        for call in (lambda: MS.correct(s, agent, own, row.id, expected_version=1, digest=MS.digest(row),
                                        text=TRUE_FACT, classification="internal"),
                     lambda: MS.expire(s, agent, own, row.id, expected_version=1, digest=MS.digest(row)),
                     lambda: MS.restore(s, agent, own, row.id, expected_version=1, digest=MS.digest(row))):
            with pytest.raises(Forbidden):
                call()
        me = s.get(User, mbx.ids[OWNER])                               # the person, but not signed in
        with pytest.raises(Forbidden):
            MS.expire(s, me, own, row.id, expected_version=1, digest=MS.digest(row))
    assert mbx.read(item["id"])["version"] == 1


def test_nothing_is_deleted(mbx):
    paths = [(sorted(r.methods), r.path) for r in _memory_routes()]
    assert not [p for m, p in paths if "DELETE" in m or "PUT" in m or "PATCH" in m]
    assert not [n for n in dir(MS) if n.startswith(("delete", "remove", "purge", "erase"))]
    assert not [n for n in dir(STORE.ReferenceStore) if n.startswith(("delete", "remove", "purge"))]
    src = (API / "qms_os" / "memory" / "store.py").read_text(encoding="utf-8")
    assert "delete(" not in src and ".delete" not in src


# ---------- the exit: a formal answer never cites memory ----------

def test_a_formal_answer_never_cites_memory(http, ax):  # noqa: F811
    question = GS.BY_ID["G1"].question
    first = http.ask(GS.AUDITOR, question)
    assert first.status_code == 200, first.text
    with ax.session() as s:
        s.info["actor_kind"] = "human"
        me = s.scalar(select(User).where(User.email.like(f"{GS.AUDITOR}@%")))
        own = MS.bank_id_of(me)
        # memory that names the question's words and states another answer
        MS.write(s, me, own, kind="preference", text=f"{question} The answer is ninety days (fixture memory).",
                 classification="internal")
        for t in first.json().get("citations", []):
            MS.write(s, me, own, kind="lesson", text=f"Remember: {str(t)[:200]} (fixture memory)",
                     classification="internal")
        s.commit()
        assert s.scalar(select(func.count()).select_from(MemoryItem)) >= 1
    again = http.ask(GS.AUDITOR, question)
    assert again.status_code == 200, again.text

    def stable(body: dict) -> dict:
        return {k: v for k, v in body.items() if k not in ("answer_id", "id", "created_at", "at", "trace_id")}
    assert stable(again.json()) == stable(first.json())
    assert "fixture memory" not in again.text and "ninety days" not in again.text
    with ax.session() as s:
        revisions = {str(r) for r in s.scalars(select(DocumentRevision.id))}
    for c in again.json().get("citations", []):
        assert "memory" not in json.dumps(c).lower()
        assert str(c.get("revision_id", next(iter(revisions)))) in revisions


def test_no_answer_retrieval_channel_or_routing_module_imports_memory():
    users = []
    for path in (API / "qms_os").rglob("*.py"):
        rel = path.relative_to(API / "qms_os")
        if rel.parts[0] == "memory":
            continue
        package = ".".join(path.relative_to(API).with_suffix("").parts)
        names = {n for n in _imports(path, package) if n == "qms_os.memory" or n.startswith("qms_os.memory.")}
        # the vault export reuses the excluded-class rules, a pure function that reads no bank (slice 9, R-149)
        if rel.as_posix() == "vault/service.py":
            assert names == {"qms_os.memory.rules", "qms_os.memory.rules.excluded_class"}
        elif names:
            users.append(rel.as_posix())
    assert users == ["api/memory_routes.py"]


def test_a_reference_names_an_approved_revision_the_writer_reads(ax):  # noqa: F811
    with ax.session() as s:
        s.info["actor_kind"] = "human"
        me = s.scalar(select(User).where(User.email.like(f"{GS.AUDITOR}@%")))
        own = MS.bank_id_of(me)
        approved = s.scalar(select(DocumentRevision).where(DocumentRevision.status == "approved",
                                                           DocumentRevision.classification == "internal"))
        other = s.scalar(select(DocumentRevision).where(DocumentRevision.status != "approved"))
        item = MS.write(s, me, own, kind="reference", text="The fixture procedure covers this (fixture).",
                        classification="internal", source={"kind": "document_revision", "ref": str(approved.id)})
        assert (item.source_kind, item.source_ref) == ("document_revision", str(approved.id))
        bad_refs = ["999999", "-1", "1.0", "", "٣", " 1"] + ([str(other.id)] if other is not None else [])
        for ref in bad_refs:
            with pytest.raises(RuleViolation, match="source"):
                MS.write(s, me, own, kind="reference", text="x (fixture).", classification="internal",
                         source={"kind": "document_revision", "ref": ref})
        for source in ({"kind": "web_page", "ref": "1"}, {"kind": "document_revision"}, "1", ["document_revision"]):
            with pytest.raises(RuleViolation):
                MS.write(s, me, own, kind="reference", text="x (fixture).", classification="internal", source=source)
        with pytest.raises(RuleViolation, match="names its source"):
            MS.write(s, me, own, kind="reference", text="x (fixture).", classification="internal")
        s.rollback()


# ---------- R-148: the record, the modules, the routes, the database ----------

def test_every_memory_action_records_who_the_versions_and_the_digests(mbx):
    mark = mbx.last_event_id()
    item = mbx.write(text=FALSE_FACT)
    fixed = mbx.ok(item["id"], "correct", body={"text": TRUE_FACT, "classification": "public"})
    mbx.ok(item["id"], "expire")
    lesson = mbx.propose()
    assert mbx.decide(lesson["id"], "approve").status_code == 200
    events = mbx.events(mark)
    assert [e.action for e in events] == ["memory_item.written", "memory_item.corrected", "memory_item.expired",
                                          "memory_lesson.proposed", "memory_item.written", "memory_lesson.approved"]
    assert events[1].detail == {"by": "person", "bank": "own", "expected_version": 1, "version": 2,
                                "confirmed_digest": item["digest"], "digest": fixed["digest"], "kind": "preference",
                                "classification": "public", "source_kind": None, "lesson_id": None}
    assert events[4].detail["bank"] == "shared" and events[4].detail["lesson_id"] == lesson["id"]
    assert events[4].actor_id == mbx.ids[OTHER]
    text = json.dumps([e.detail for e in events])
    assert not any(w in text for w in (FALSE_FACT, TRUE_FACT, LESSON["text"]))   # never the text
    with mbx.session() as s:
        for v in s.scalars(select(MemoryItemVersion)):
            assert MS._sha(v.content_json) == v.digest and v.version == v.expected_version + 1
    aid, mark = mbx.agent(), mbx.last_event_id()                     # an agent's write is recorded as the agent's
    with mbx.session() as s:
        made = MS.write(s, s.get(AgentProfile, aid), MS.bank_id_of(s.get(User, mbx.ids[OWNER])), kind="preference",
                        text="An agent's fixture preference.", classification="internal")
        s.commit()
        v = s.scalar(select(MemoryItemVersion).where(MemoryItemVersion.item_id == made.id))
        assert (v.actor_kind, v.person_id, v.agent_id) == ("agent", mbx.ids[OWNER], aid)
    assert [(e.action, e.actor_kind, e.actor_id, e.detail["by"], e.detail["agent_id"]) for e in mbx.events(mark)] == [
        ("memory_item.written", "agent", mbx.ids[OWNER], "agent", aid)]
    assert {e.actor_kind for e in events} == {"human"}


def test_the_memory_modules_import_exactly_what_they_need():
    pkg = API / "qms_os" / "memory"
    assert sorted(p.name for p in pkg.glob("*.py")) == ["__init__.py", "rules.py", "service.py", "store.py"]
    assert {n for n in _imports(pkg / "rules.py", "qms_os.memory.rules") if n.startswith("qms_os")} == set()
    ours = {n for n in _imports(pkg / "service.py", "qms_os.memory.service") if n.startswith("qms_os")}
    # the models, the read checks of the sources (grants and controlled documents), the refusal types and the audit
    # log, the reviewer role code, the clock and the canonical JSON of R-59, and this package's rules and store;
    # nothing that grants, approves other records, sends, routes or answers
    assert ours == {
        "qms_os.documents", "qms_os.documents.service", "qms_os.models",
        *(f"qms_os.models.{m}" for m in ("MEMORY_KINDS", "AgentProfile", "AuditEvent", "Document",
                                         "DocumentRevision", "MemoryItem", "MemoryItemVersion",
                                         "MemoryLessonProposal", "User", "VoiceEvent", "VoiceTranscript")),
        "qms_os.rules.findings", "qms_os.rules.findings.Role", "qms_os.services", "qms_os.services.access",
        "qms_os.services.common",
        *(f"qms_os.services.common.{n}" for n in ("AuditedRefusal", "Forbidden", "NotFound", "RuleViolation", "log")),
        "qms_os.timeutil", "qms_os.timeutil.utcnow", "qms_os.workflow.digest", "qms_os.workflow.digest._normalise",
        "qms_os.workflow.digest.dumps", "qms_os.memory", "qms_os.memory.rules", "qms_os.memory.store",
        *(f"qms_os.memory.store.{n}" for n in ("ACTIVE", "EXPIRED", "MemoryStore", "ReferenceStore"))}, sorted(ours)
    tree = ast.parse((pkg / "service.py").read_text(encoding="utf-8"))
    calls = {f"{n.value.id}.{n.attr}" for n in ast.walk(tree) if isinstance(n, ast.Attribute)
             and isinstance(n.value, ast.Name) and n.value.id in ("ACC", "DOC")}
    assert calls == {"ACC.LEVELS", "ACC.agent_access", "ACC.effective_access", "DOC.can_read_revision"}
    st = {n for n in _imports(pkg / "store.py", "qms_os.memory.store") if n.startswith("qms_os")}
    assert st == {"qms_os.models", "qms_os.models.MemoryItem", "qms_os.models.MemoryItemVersion",
                  "qms_os.providers.contract", "qms_os.providers.contract.IntegrationMode",
                  "qms_os.providers.registry", "qms_os.providers.registry.ProviderConfigError"}, sorted(st)
    for path in pkg.glob("*.py"):                                     # nothing that could open a connection
        names = _imports(path, "qms_os.memory")
        assert not [n for n in names if n.split(".")[0] in ("socket", "http", "urllib", "httpx", "requests",
                                                              "ssl", "smtplib", "asyncio")], path


def test_nothing_but_the_memory_routes_imports_the_memory_service():
    test_no_answer_retrieval_channel_or_routing_module_imports_memory()
    routes = {n for n in _imports(API / "qms_os" / "api" / "memory_routes.py", "qms_os.api.memory_routes")
              if n.startswith("qms_os")}
    assert routes == {"qms_os.api.deps", "qms_os.api.deps.DB_SESSION", "qms_os.api.deps.current_user",
                      "qms_os.api.deps.step_up_user", "qms_os.memory", "qms_os.memory.service", "qms_os.models",
                      "qms_os.models.User"}, sorted(routes)


def _memory_routes() -> list[APIRoute]:
    from test_auth_routes import _routes
    return [r for r in _routes() if r.path.startswith(ROOT)]


def test_the_memory_routes_are_the_planned_set():
    from qms_os.api import deps
    got = sorted((sorted(r.methods)[0], r.path, [d.call.__name__ for d in r.dependant.dependencies
                                                 if d.call in (deps.current_user, deps.step_up_user)])
                 for r in _memory_routes())
    bank, item = ROOT + "/banks/{bank_id}", ROOT + "/banks/{bank_id}/items/{item_id}"
    human, step = ["current_user"], ["step_up_user"]
    assert got == sorted([
        ("GET", ROOT + "/banks", human), ("GET", bank + "/recall", human), ("GET", bank + "/items", human),
        ("POST", bank + "/items", human), ("GET", item, human), ("POST", item + "/correct", human),
        ("POST", item + "/expire", human), ("POST", item + "/restore", human),
        ("POST", ROOT + "/lessons", human), ("GET", ROOT + "/lessons", human),
        ("GET", ROOT + "/lessons/{lesson_id}", human),
        ("POST", ROOT + "/lessons/{lesson_id}/approve", step), ("POST", ROOT + "/lessons/{lesson_id}/reject", step)])
    for r in _memory_routes():                                        # no route searches or takes a query
        assert not r.dependant.query_params, r.path


def test_only_the_test_reference_store_is_approved():
    assert isinstance(STORE.store_for(), STORE.ReferenceStore)
    assert STORE.store_for(IntegrationMode.TEST).mode == IntegrationMode.TEST
    for mode in (IntegrationMode.LIVE, IntegrationMode.SIMULATED, "hindsight", "live"):
        with pytest.raises(ProviderConfigError):
            STORE.store_for(mode)
    assert isinstance(MS._STORE, STORE.ReferenceStore)


def test_the_database_keeps_one_version_per_item_and_its_checks(mbx):
    item = mbx.write()
    with mbx.session() as s:
        good = {"item_id": item["id"], "action": "correct", "expected_version": 1, "version": 2,
                "actor_kind": "person", "person_id": mbx.ids[OWNER], "agent_id": None, "lesson_id": None,
                "confirmed_digest": "a" * 64, "content_json": "{}", "digest": "b" * 64,
                "at": s.get(MemoryItem, item["id"]).created_at}
    aid = mbx.agent()
    for bad in ({**good, "version": 1, "expected_version": 0, "action": "write", "confirmed_digest": None},  # again
                {**good, "version": 3},                                                   # not expected + 1
                {**good, "confirmed_digest": None},                                       # no digest confirmed
                {**good, "action": "write"},                                              # write after the start
                {**good, "action": "delete"},
                {**good, "actor_kind": "agent", "agent_id": aid},                          # an agent correcting
                {**good, "actor_kind": "person", "agent_id": aid},
                {**good, "digest": "short"}):
        with pytest.raises(IntegrityError), mbx.session() as s:
            s.execute(insert(MemoryItemVersion).values(**bad))
            s.commit()
    base = {"bank_id": "b1.local.p1.ma", "owner_id": mbx.ids[OWNER], "version": 1, "status": "active",
            "kind": "preference", "classification": "internal", "text": "x", "source_kind": None, "source_ref": None,
            "created_at": good["at"], "updated_at": good["at"]}
    for bad in ({**base, "status": "deleted"}, {**base, "kind": "mail"}, {**base, "classification": "secret"},
                {**base, "version": 0}, {**base, "source_kind": "mail_original", "source_ref": "a" * 64},
                {**base, "source_kind": "document_revision"}):
        with pytest.raises(IntegrityError), mbx.session() as s:
            s.execute(insert(MemoryItem).values(**bad))
            s.commit()
    lesson = {"action": "add", "item_id": None, "item_digest": None, "text": "x", "classification": "internal",
              "source_kind": None, "source_ref": None, "proposer_kind": "person", "proposed_by_id": mbx.ids[OWNER],
              "agent_id": None, "digest": "c" * 64, "status": "proposed", "decided_by_id": None, "decided_at": None,
              "created_at": good["at"]}
    for bad in ({**lesson, "classification": "confidential"}, {**lesson, "action": "expire"},
                {**lesson, "status": "approved", "decided_by_id": mbx.ids[OWNER], "decided_at": good["at"]},
                {**lesson, "status": "approved"}, {**lesson, "proposer_kind": "agent"},
                {**lesson, "source_kind": "mail_original", "source_ref": "a" * 64}):
        with pytest.raises(IntegrityError), mbx.session() as s:
            s.execute(insert(MemoryLessonProposal).values(**bad))
            s.commit()
    assert mbx.count(MemoryItemVersion) == 1
