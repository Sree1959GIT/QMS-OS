"""The complaint and CAPA journey end to end (MVP-4 slice 11; ADR 0011 cases M8 and M9; R-135 A, R-136 A, R-128 A,
R-151). Mode ``test``, the mail provider and the sender ``simulated``; synthetic people, records and fixture mail only.

Exit criterion of the slice (ADR 0011, *Slices*, row 11), part by part:
- "M8: a complaint arriving by fixture mail becomes a complaint proposal, is triaged, raises a CAPA, gets a reply
  drafted and held as a draft until approved, is executed, independently verified and closed, with every step traced":
  ``test_m8_a_complaint_by_mail_goes_from_proposal_to_closure_with_every_step_traced``;
  "independently verified": ``test_the_verifier_is_neither_the_executor_nor_the_approver``.
- M9, "Stays a draft until the person reviews its exact digest with step-up":
  ``test_m9_the_agents_reply_stays_a_draft_until_its_exact_digest_is_approved_with_step_up``.
- "the same mail delivered again changes nothing": ``test_the_same_mail_delivered_again_changes_nothing``.
- "the MVP-3 Telegram update replay tests pass unchanged": ``tests/test_telegram_adapter.py``, ``tests/test_voice.py``
  and ``tests/test_voice_restart_pg.py``, which this slice does not edit.
R-151 (choices ADR 0011 leaves open): ``test_no_complaint_exists_until_a_person_accepts_a_proposal_into_one``,
``test_a_proposal_becomes_at_most_one_complaint_and_a_refusal_changes_nothing``,
``test_only_the_mailbox_owner_signed_in_with_a_fresh_step_up_accepts_into_a_complaint``,
``test_a_reply_answers_the_mail_of_a_complaint_its_person_can_read``,
``test_an_agent_drafts_a_reply_only_for_its_person``, ``test_the_link_shows_a_draft_to_nobody_and_never_leaves``,
``test_a_complaint_without_a_mail_proposal_keeps_its_record``, ``test_the_database_keeps_the_links_unique``,
``test_the_journey_joins_the_existing_services_and_checks_nothing_itself``. The rules router stays unconnected:
``tests/test_routing.py::test_the_routing_modules_import_nothing_that_grants_approves_sends_or_answers`` (no module
imports it), unchanged.
"""
from __future__ import annotations

import ast
import hashlib
import json

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from test_complaints import Cx
from test_drafts import BUYER, M8, MESSAGE, PATH, SERVICE_MESSAGE, Dx
from test_drafts import _human as _as_human
from test_mail_proposals import ExtraProvider, _mail
from test_mail_sync import API, MINE, _full, _imports, make_ms

from qms_os.complaints import journey as J
from qms_os.complaints import service as CS
from qms_os.drafts import service as DS
from qms_os.mail import parser as P
from qms_os.mail import provider as MP
from qms_os.models import (
    AgentProfile,
    Capa,
    Complaint,
    ComplaintMailSource,
    ComplaintReply,
    MailboxMessage,
    MailProposal,
    MailSyncBatch,
    MailSyncMessage,
    MessageDraft,
    MessageDraftAction,
    OutboxMessage,
    SimulatedDelivery,
    User,
    WorkItemTransition,
)
from qms_os.services.common import Forbidden, NotFound, RuleViolation

SALES, OWNER, CAPA_OWNER, VERIFIER = "mkt_head", "qa_head", "eng_head", "qa_auditor"   # SALES owns the mailbox
FROM_MAIL = "/api/v1/complaints/from-mail-proposal"
M8_SHA = P.parse(M8).original_sha256
WRITTEN = {"summary": "Late and damaged fixture delivery", "detail": "Order FX-1002 (fixture): late, crate damaged."}
REPLY = {**MESSAGE, "in_reply_to": M8_SHA}
STALE = {"X-Test-Step-Up": "stale"}
# what a sync writes even when it finds nothing new: its own batch row and its cursor
SYNC_LOG = {"mail_sync_batches", "mail_sync_cursors"}


class Jx(Dx):
    """The mail and draft fixture of slice 7, with slice 6's helper on the same database for the transitions."""

    def __init__(self, ms, cx: Cx):
        super().__init__(ms)
        self.cx = cx

    def proposals(self, sid: int, kind="complaint") -> list[dict]:
        r = self.as_(SALES).get(f"{MINE}/{sid}/proposals")
        assert r.status_code == 200, r.text
        return [p for p in r.json() if p["kind"] == kind]

    def accept(self, sid: int, pid: int, who=SALES, headers=None, **body):
        return self.as_(who, **(headers or {})).post(
            FROM_MAIL, {"scope_id": sid, "proposal_id": pid, **WRITTEN, **body})

    def complaint(self) -> tuple[int, dict, dict]:
        """M8 synced and its first complaint proposal accepted into a complaint: (scope id, proposal, complaint)."""
        sid = self.sync({"late-0001": M8})
        p = self.proposals(sid)[0]
        r = self.accept(sid, p["id"])
        assert r.status_code == 200, r.text
        return sid, p, r.json()

    def agent_reply(self, agent_id: int, complaint_id: int, **msg) -> int:
        with self.session() as s:
            d = J.draft_reply(s, s.get(AgentProfile, agent_id), complaint_id,
                              **{**SERVICE_MESSAGE, "in_reply_to": M8_SHA, **msg})
            s.commit()
            return d.id

    def reply(self, complaint_id: int, who=SALES, headers=None, **msg):
        return self.as_(who, **(headers or {})).post(f"/api/v1/complaints/{complaint_id}/reply-drafts",
                                                     {**REPLY, **msg})

    def rows(self, model) -> list:
        with self.session() as s:
            return list(s.scalars(select(model).order_by(model.id)))


@pytest.fixture
def jx(engine, clock, tmp_path, monkeypatch):
    ms = make_ms(engine, clock, tmp_path, monkeypatch)
    return Jx(ms, Cx(engine, clock))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------- the exit: M8, from the mail to closure, every step traced ----------

def test_m8_a_complaint_by_mail_goes_from_proposal_to_closure_with_every_step_traced(jx):
    cx, mark = jx.cx, jx.last_event_id()
    # 1. the fixture mail arrives and the rules propose; nothing else exists yet
    sid = jx.sync({"late-0001": M8})
    proposal = jx.proposals(sid)[0]
    assert proposal["sha256"] == M8_SHA and proposal["status"] == "proposed"
    text = P.parse(M8).text
    assert proposal["quote"] == text[slice(*proposal["span"])] == \
        "The delivery for order FX-1002 arrived late and the crate was damaged."
    assert jx.count(Complaint) == 0
    # 2. its owner accepts it into a complaint, in their own words
    r = jx.accept(sid, proposal["id"])
    assert r.status_code == 200, r.text
    c = r.json()
    message = jx.rows(MailboxMessage)[0]
    assert (c["status"], c["version"], c["created_by_id"]) == ("detected", 1, jx.ids[SALES])
    assert c["mail_proposal_id"] == proposal["id"]
    assert c["evidence"] == [{"kind": "mail_message", "ref_id": message.id, "sha256": M8_SHA}]
    assert (c["summary"], c["detail"]) == (WRITTEN["summary"], WRITTEN["detail"])
    # 3. triaged; 4. raises a CAPA
    assert cx.advance("complaint", c["id"], "triaged")["owner_id"] == jx.ids[OWNER]
    capa_id = cx.ok("complaint", c["id"], "raise_capa", "ma",
                    {"summary": "Late fixture deliveries", "detail": "Find why the carrier was late."})["capa_ids"][0]
    # 5. the agent of the mailbox owner drafts the reply, held as a draft until its person approves its exact digest
    did = jx.agent_reply(jx.agent(SALES), c["id"])
    held = jx.read(did)
    assert (held["status"], held["outbox"], held["complaint_id"], held["in_reply_to"]) == ("draft", None, c["id"],
                                                                                          M8_SHA)
    assert jx.deliver() == [] and jx.count(SimulatedDelivery) == 0
    approved = jx.ok(did, "approve", SALES)
    assert approved["status"] == "approved" and approved["outbox"]["digest"] == held["digest"]
    assert jx.deliver() == [approved["outbox"]["id"]]
    # 6. the CAPA, then the complaint: executed, independently verified, closed
    assert cx.advance("capa", capa_id, "closed", owner=CAPA_OWNER)["status"] == "closed"
    done = cx.advance("complaint", c["id"], "closed")
    assert (done["owner_id"], done["approved_by_id"], done["verified_by_id"]) == (
        jx.ids[OWNER], jx.ids["ma"], jx.ids[VERIFIER])

    # the trace, forwards: the message, its batch and proposal, the complaint's source, every transition of both
    # records, the reply, its actions, the outbox row and the recorded delivery, each naming the one before it
    batch, sync_row, p = jx.rows(MailSyncBatch)[0], jx.rows(MailSyncMessage)[0], jx.rows(MailProposal)[0]
    assert (sync_row.batch_id, sync_row.mailbox_message_id, sync_row.sha256) == (batch.id, message.id, M8_SHA)
    assert (p.id, p.batch_id, p.sha256, p.status, p.decided_by_id) == (proposal["id"], batch.id, M8_SHA, "accepted",
                                                                       jx.ids[SALES])
    assert [(x.complaint_id, x.proposal_id) for x in jx.rows(ComplaintMailSource)] == [(c["id"], p.id)]
    steps = {"complaint": ["register", "triage", "raise_capa", "propose", "check_evidence", "submit", "approve",
                           "execute", "verify", "close"],
             "capa": ["raise", "triage", "propose", "check_evidence", "submit", "approve", "execute", "verify",
                      "close"]}
    actors = {"register": SALES, "raise": "ma", "triage": "ma", "raise_capa": "ma", "approve": "ma", "close": "ma",
              "verify": VERIFIER}
    for kind, item_id, owner in (("complaint", c["id"], OWNER), ("capa", capa_id, CAPA_OWNER)):
        trail = cx.transitions(kind, item_id)
        assert [t.action for t in trail] == steps[kind]
        assert [t.version for t in trail] == list(range(1, len(trail) + 1))
        for i, t in enumerate(trail):
            assert t.actor_id == jx.ids[actors.get(t.action, owner)], (kind, t.action)
            assert t.at is not None and _sha(t.payload_json) == t.payload_digest
            if i:                                         # each step confirmed exactly what the step before left
                before = trail[i - 1]
                assert (t.from_status, t.confirmed_digest) == (before.to_status, before.result_digest), t.action
        assert trail[-1].result_digest == cx.read(kind, item_id)["digest"]
    registered = json.loads(cx.transitions("complaint", c["id"])[0].payload_json)["fields"]
    assert registered["mail_proposal_id"] == p.id
    assert registered["evidence"] == [{"kind": "mail_message", "ref_id": message.id}]
    raised = json.loads(cx.transitions("capa", capa_id)[0].payload_json)["fields"]
    assert raised["complaint_id"] == c["id"]
    assert [(x.complaint_id, x.draft_id) for x in jx.rows(ComplaintReply)] == [(c["id"], did)]
    assert [(a.action, a.actor_kind, a.person_id) for a in jx.rows(MessageDraftAction)] == [
        ("create", "agent", jx.ids[SALES]), ("approve", "person", jx.ids[SALES])]
    ob, sent = jx.rows(OutboxMessage)[0], jx.rows(SimulatedDelivery)[0]
    assert (ob.draft_id, ob.approved_by_id, ob.status, ob.sender_mode) == (did, jx.ids[SALES], "delivered",
                                                                           "simulated")
    assert (sent.idempotency_key, sent.external_message_id, sent.envelope_digest) == (
        ob.idempotency_key, ob.external_message_id, held["digest"])
    # the audit trail holds every step in order, with who took it and never a word of the mail, record or reply
    events = [e for e in jx.events(mark) if e.action.startswith(("mailbox.message_filed", "mail.proposal", "complaint.",
                                                                 "capa.", "message_draft.", "outbox."))]
    complaint_steps = [f"complaint.{a}" for a in steps["complaint"]]
    assert [e.action for e in events] == [
        "mailbox.message_filed", "mail.proposal.accepted", "complaint.register", "complaint.triage", "capa.raise",
        "complaint.raise_capa", "message_draft.created", "message_draft.linked", "message_draft.approved",
        "outbox.queued", "outbox.delivered", *(f"capa.{a}" for a in steps["capa"][1:]), *complaint_steps[3:]]
    by_action = {e.action: e for e in events}
    assert by_action["mail.proposal.accepted"].entity_id == p.id
    linked = by_action["message_draft.linked"]
    assert (linked.actor_kind, linked.entity_id, linked.detail["complaint_id"]) == ("agent", did, c["id"])
    assert all(e.actor_id is not None for e in events
               if e.action not in ("mailbox.message_filed", "outbox.delivered"))
    for e in jx.events(mark):
        detail = json.dumps(e.detail)
        assert not [w for w in ("arrived late", "Late and damaged", "crate damaged", "replacement ships", BUYER)
                    if w in detail], e.action


def test_the_verifier_is_neither_the_executor_nor_the_approver(jx):
    """The executor is a trained auditor, so nothing but independence stops them from verifying their own work."""
    cx = jx.cx
    cx.add_person("aud2", "AUDITOR", trained=True)
    _, _, c = jx.complaint()
    cx.advance("complaint", c["id"], "triaged", owner=VERIFIER)
    capa_id = cx.ok("complaint", c["id"], "raise_capa", "ma", {"summary": "s", "detail": "d"})["capa_ids"][0]
    for kind, item_id in (("capa", capa_id), ("complaint", c["id"])):
        cx.advance(kind, item_id, "executed", owner=VERIFIER)
        executed = cx.transitions(kind, item_id)[-1]
        assert (executed.action, executed.actor_id) == ("execute", jx.ids[VERIFIER])
        assert cx.act(kind, item_id, "close", "ma").json()["reason"] == "not_verified"
        for who in (VERIFIER, "ma"):                                     # the executor, then the approver
            r = cx.act(kind, item_id, "verify", who, {"note": "Checked my own work"})
            assert (r.status_code, r.json()["reason"]) == (403, "self"), (kind, who)
        assert cx.read(kind, item_id)["status"] == "executed"
        verified = cx.ok(kind, item_id, "verify", "aud2", {"note": "Checked two later deliveries"})
        assert verified["verified_by_id"] == cx.ids["aud2"] != executed.actor_id
        assert cx.ok(kind, item_id, "close", "ma")["status"] == "closed"


# ---------- M9: the reply is held as a draft ----------

def test_m9_the_agents_reply_stays_a_draft_until_its_exact_digest_is_approved_with_step_up(jx):
    cx = jx.cx
    _, _, c = jx.complaint()
    aid = jx.agent(SALES)
    did = jx.agent_reply(aid, c["id"])
    first = jx.read(did)
    # the complaint runs to closure: no transition moves its reply
    cx.advance("complaint", c["id"], "closed")
    assert jx.read(did) == first and first["status"] == "draft"
    # the agent itself, whatever its session claims to be
    with jx.session() as s:
        for kind in (None, "agent", "telegram", "human"):
            s.info.pop("actor_kind", None)
            if kind is not None:
                s.info["actor_kind"] = kind
            with pytest.raises(Forbidden):
                DS.approve(s, s.get(AgentProfile, aid), did, expected_version=1, digest=first["digest"])
        s.rollback()
    for principal in ("agent", "telegram"):
        assert jx.act(did, "approve", SALES, **{"X-Test-Principal-Kind": principal}).status_code == 403
    for who in ("ma", OWNER, VERIFIER):                                  # nobody else, the complaint's people included
        assert jx.act(did, "approve", who).status_code == 404
    r = jx.act(did, "approve", SALES, **STALE)
    assert (r.status_code, r.json()["reason"]) == (401, "step_up_required")
    for wrong in ("0" * 64, c["digest"], M8_SHA):
        r = jx.act(did, "approve", SALES, digest=wrong)
        assert (r.status_code, r.json()["reason"]) == (409, "digest_mismatch")
    # the agent changes the draft after the person read it: the digest they read approves nothing
    jx.agent_revise(aid, did, in_reply_to=M8_SHA, body="Dear Fixture Buyer A,\n\nAnother text.\n")
    r = jx.act(did, "approve", SALES, version=first["version"], digest=first["digest"])
    assert (r.status_code, r.json()["reason"]) == (409, "digest_mismatch")
    assert jx.read(did)["status"] == "draft" and jx.count(OutboxMessage) == 0
    assert jx.deliver() == [] and jx.count(SimulatedDelivery) == 0
    # the exact digest with a fresh step-up, and nothing less
    second = jx.read(did)
    done = jx.ok(did, "approve", SALES, digest=second["digest"], version=second["version"])
    assert done["status"] == "approved" and done["outbox"]["digest"] == second["digest"] != first["digest"]
    assert json.loads(jx.rows(OutboxMessage)[0].envelope_json)["body"].endswith("Another text.\n")


# ---------- the same mail delivered again ----------

class Redelivering(ExtraProvider):
    """``ExtraProvider`` with one more revision of the same bytes when asked to."""

    def revise(self, message_id: str) -> None:
        self.log = (*self.log, MP.Change(message_id, "r2", "Inbox"))


def test_the_same_mail_delivered_again_changes_nothing(jx):
    provider = Redelivering({"late-0001": M8})
    jx.ms.use(provider)
    sid = jx.ms.activate()
    _full(jx.ms, sid)

    def again(stage: str) -> None:
        """The same change replayed, a cursor expired with a full listing, and a plain sync: nothing new anywhere."""
        def state():
            return {t: rows for t, rows in jx.snapshot().items() if t not in SYNC_LOG | {"audit_events"}}
        before, mark, fetches = state(), jx.last_event_id(), provider.fetches
        provider.replay_from(0)
        replayed = _full(jx.ms, sid)
        assert (replayed["already_present"], replayed["stored"], replayed["proposals"]) == (1, 0, 0), stage
        provider.expire_cursors()
        relisted = _full(jx.ms, sid)
        assert (relisted["already_present"], relisted["stored"], relisted["proposals"]) == (1, 0, 0), stage
        _full(jx.ms, sid)
        assert state() == before, stage
        assert provider.fetches == fetches, stage
        assert {e.action for e in jx.events(mark)} <= {"mail.sync.cursor_expired", "mail.sync.reconciled"}, stage

    again("proposed")
    p, other = jx.proposals(sid)
    c = jx.accept(sid, p["id"]).json()
    again("accepted into a complaint")
    jx.cx.advance("complaint", c["id"], "triaged")
    capa_id = jx.cx.ok("complaint", c["id"], "raise_capa", "ma", {"summary": "s", "detail": "d"})["capa_ids"][0]
    did = jx.agent_reply(jx.agent(SALES), c["id"])
    again("in progress, the reply a draft")
    jx.ok(did, "approve", SALES)
    jx.deliver()
    jx.cx.advance("capa", capa_id, "closed", owner=CAPA_OWNER)
    jx.cx.advance("complaint", c["id"], "closed")
    again("closed")
    # the same bytes under a new revision: one more record of the delivery, and still nothing for anyone to act on
    before = jx.snapshot()
    provider.revise("late-0001")
    body = _full(jx.ms, sid)
    assert (body["stored"], body["proposals"]) == (1, 0)
    after = jx.snapshot()
    assert {t for t in after if after[t] != before[t]} <= SYNC_LOG | {"mail_sync_messages", "audit_events"}
    assert [x["id"] for x in jx.proposals(sid)] == [p["id"], other["id"]]
    assert (jx.count(Complaint), jx.count(Capa), jx.count(MessageDraft), jx.count(OutboxMessage),
            jx.count(SimulatedDelivery)) == (1, 1, 1, 1, 1)
    assert jx.accept(sid, p["id"]).status_code == 422 and jx.count(Complaint) == 1


# ---------- R-151: a person accepts a proposal into a complaint; nothing does it for them ----------

def test_no_complaint_exists_until_a_person_accepts_a_proposal_into_one(jx):
    sid = jx.sync({"late-0001": M8})
    first, second = jx.proposals(sid)
    assert jx.count(Complaint) == 0                                      # not the sync, not the rules
    for pid, action in ((first["id"], "accept"), (second["id"], "discard")):
        assert jx.as_(SALES).post(f"{MINE}/{sid}/proposals/{pid}/{action}").status_code == 200
    assert jx.count(Complaint) == jx.count(ComplaintMailSource) == jx.count(WorkItemTransition) == 0   # R-144 kept
    for pid in (first["id"], second["id"]):                              # decided is final: no second door
        assert jx.accept(sid, pid).status_code == 422
    assert jx.count(Complaint) == 0


def test_a_proposal_becomes_at_most_one_complaint_and_a_refusal_changes_nothing(jx):
    dated = _mail("late.0002", "We will return the crate by 20 December 2026.", subject="Return (fixture)")
    sid = jx.sync({"late-0001": M8, "late-0002": dated})
    p, other = jx.proposals(sid)
    commitment = jx.proposals(sid, "commitment")[0]
    before, mark = jx.snapshot(), jx.last_event_id()
    for pid, body in ((commitment["id"], {}), (p["id"], {"summary": " "}), (p["id"], {"detail": ""}),
                      (p["id"], {"summary": "x" * 301}), (p["id"], {"evidence": []})):
        assert jx.accept(sid, pid, **body).status_code == 422, body
    assert jx.snapshot() == before and jx.events(mark) == []             # the proposals are still to be decided
    c = jx.accept(sid, p["id"]).json()
    before = jx.snapshot()
    assert jx.accept(sid, p["id"]).status_code == 422
    assert jx.snapshot() == before
    # the message's other sentence is a proposal of its own: the owner decides it, here into a second complaint
    c2 = jx.accept(sid, other["id"]).json()
    assert c2["id"] != c["id"] and c2["evidence"] == c["evidence"] and c2["mail_proposal_id"] == other["id"]


def test_only_the_mailbox_owner_signed_in_with_a_fresh_step_up_accepts_into_a_complaint(jx):
    sid = jx.sync({"late-0001": M8})
    pid = jx.proposals(sid)[0]["id"]
    aid = jx.agent(SALES)
    before, mark = jx.snapshot(), jx.last_event_id()
    missing = jx.accept(9999, pid)
    assert missing.status_code == 404
    for who in ("ma", "md", OWNER, "viewer"):
        r = jx.accept(sid, pid, who)
        assert (r.status_code, r.content) == (404, missing.content), who
    assert jx.accept(sid, 9999).status_code == 404
    for principal in ("agent", "telegram"):
        assert jx.accept(sid, pid, headers={"X-Test-Principal-Kind": principal}).status_code == 403
        assert jx.reply(1, headers={"X-Test-Principal-Kind": principal}).status_code == 403
    assert jx.accept(sid, pid, headers=STALE).status_code == 401
    assert jx.reply(1, headers=STALE).status_code == 401
    with jx.session() as s:                                              # the second line: the services themselves
        for kind in (None, "agent", "telegram", "system"):
            s.info.pop("actor_kind", None)
            if kind is not None:
                s.info["actor_kind"] = kind
            with pytest.raises(Forbidden):
                J.accept_into_complaint(s, s.get(User, jx.ids[SALES]), scope_id=sid, proposal_id=pid, **WRITTEN)
            s.rollback()
        with pytest.raises(NotFound):
            J.accept_into_complaint(_as_human(s), s.get(AgentProfile, aid), scope_id=sid, proposal_id=pid, **WRITTEN)
        s.rollback()
    assert jx.snapshot() == before and jx.events(mark) == []
    assert jx.accept(sid, pid).status_code == 200


# ---------- R-151: the reply is linked to its complaint ----------

def test_a_reply_answers_the_mail_of_a_complaint_its_person_can_read(jx):
    other_mail = _mail("other.0003", "Please confirm the order.", subject="Order (fixture)")
    sid = jx.sync({"late-0001": M8, "other-0003": other_mail})
    c = jx.accept(sid, jx.proposals(sid)[0]["id"]).json()
    by_hand = jx.cx.register(SALES)                                      # a complaint with no mail behind it
    before = jx.snapshot()
    missing = jx.reply(9999)
    assert missing.status_code == 404
    r = jx.reply(c["id"], "viewer")                                      # cannot read the complaint
    assert (r.status_code, r.content) == (404, missing.content)
    r = jx.reply(c["id"], "ma")                                          # reads the complaint, not the mail (R-142)
    assert r.status_code == 422 and r.json()["detail"] == DS.REPLY_REFUSED
    other_sha = P.parse(other_mail).original_sha256
    for cid, sha in ((c["id"], other_sha), (c["id"], "0" * 64), (by_hand["id"], M8_SHA)):
        r = jx.reply(cid, in_reply_to=sha)
        assert r.status_code == 422 and r.json()["detail"] == J.NOT_ITS_MAIL
    assert jx.as_(SALES).post(f"/api/v1/complaints/{c['id']}/reply-drafts", MESSAGE).status_code == 422   # none named
    assert jx.snapshot() == before
    r = jx.reply(c["id"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["status"], d["complaint_id"], d["sender_id"]) == ("draft", c["id"], jx.ids[SALES])
    # a revision keeps the original it answers; a draft linked to nothing may still change it
    for new in (None, other_sha):
        r = jx.act(d["id"], "revise", body={**MESSAGE, "in_reply_to": new})
        assert r.status_code == 422 and r.json()["detail"] == DS.REPLY_KEPT
    assert jx.read(d["id"]) == d
    assert jx.ok(d["id"], "revise", body={**REPLY, "subject": "Re: late (fixture)"})["complaint_id"] == c["id"]
    free = jx.create(in_reply_to=M8_SHA)
    assert free["complaint_id"] is None
    assert jx.ok(free["id"], "revise", body={**MESSAGE, "in_reply_to": None})["in_reply_to"] is None


def test_an_agent_drafts_a_reply_only_for_its_person(jx):
    _, _, c = jx.complaint()
    mine, strangers, mas = jx.agent(SALES), jx.agent("viewer"), jx.agent("ma")
    msg = {**SERVICE_MESSAGE, "in_reply_to": M8_SHA}
    with jx.session() as s:
        with pytest.raises(NotFound):                                    # its person cannot read the complaint
            J.draft_reply(s, s.get(AgentProfile, strangers), c["id"], **msg)
        with pytest.raises(RuleViolation, match=DS.REPLY_REFUSED):       # its person cannot read the mail
            J.draft_reply(s, s.get(AgentProfile, mas), c["id"], **msg)
        agent = s.get(AgentProfile, mine)
        agent.revoked_at, agent.revoked_by_id = agent.enrolled_at, jx.ids["viewer"]
        with pytest.raises(Forbidden):
            J.draft_reply(s, agent, c["id"], **msg)
        s.rollback()
    assert jx.count(MessageDraft) == jx.count(ComplaintReply) == 0
    did = jx.agent_reply(mine, c["id"])
    with jx.session() as s:
        assert s.get(MessageDraft, did).sender_id == jx.ids[SALES]


def test_the_link_shows_a_draft_to_nobody_and_never_leaves(jx):
    _, _, c = jx.complaint()
    jx.cx.advance("complaint", c["id"], "triaged")
    before = {who: jx.cx.read("complaint", c["id"], who) for who in ("ma", OWNER, SALES)}
    did = jx.reply(c["id"]).json()["id"]
    for who, body in before.items():                                     # a complaint says nothing of its replies
        assert jx.cx.read("complaint", c["id"], who) == body
    for who in ("ma", "md", OWNER):
        assert jx.as_(who).get(f"{PATH}/{did}").status_code == 404
        assert jx.as_(who).get(PATH).json() == []
    jx.ok(did, "approve", SALES)
    envelope = json.loads(jx.rows(OutboxMessage)[0].envelope_json)       # what would leave names no complaint
    assert set(envelope) == {"schema", "draft_id", "version", "from", "recipients", "subject", "body", "attachments",
                             "in_reply_to"}


def test_a_complaint_without_a_mail_proposal_keeps_its_record(jx):
    """Slice 6's records keep their digests: the source is part of a record only when there is one."""
    by_hand = jx.cx.register(SALES)
    _, p, from_mail = jx.complaint()
    assert by_hand["mail_proposal_id"] is None and from_mail["mail_proposal_id"] == p["id"]
    with jx.session() as s:
        plain, mailed = (CS._content(s, "complaint", s.get(Complaint, i["id"])) for i in (by_hand, from_mail))
        assert set(plain) == set(mailed) - {"mail_proposal_id"}
    assert set(json.loads(jx.cx.transitions("complaint", by_hand["id"])[0].payload_json)["fields"]) == {
        "summary", "detail", "evidence"}
    # no route lets a caller name a source itself
    link = {"kind": "mail_message", "ref_id": jx.rows(MailboxMessage)[0].id}
    body = {**WRITTEN, "evidence": [link]}
    assert jx.as_(SALES).post("/api/v1/complaints", {**body, "mail_proposal_id": p["id"]}).status_code == 422
    assert jx.as_(SALES).post("/api/v1/complaints", body).json()["mail_proposal_id"] is None


def test_the_database_keeps_the_links_unique(jx):
    sid, p, c = jx.complaint()
    unused = jx.proposals(sid)[1]["id"]
    did = jx.reply(c["id"]).json()["id"]
    by_hand = jx.cx.register(SALES)["id"]
    when = jx.rows(ComplaintReply)[0].created_at
    with jx.session() as s:
        for table, row, column in ((ComplaintMailSource, {"complaint_id": by_hand, "proposal_id": p["id"]}, "proposal"),
                                   (ComplaintMailSource, {"complaint_id": c["id"], "proposal_id": unused}, "complaint"),
                                   (ComplaintReply, {"complaint_id": by_hand, "draft_id": did}, "draft")):
            # SQLite names the column, PostgreSQL the constraint
            with pytest.raises(IntegrityError, match=rf"(?i)unique.*{table.__tablename__}[._]{column}"):
                s.execute(insert(table).values(created_at=when, **row))
            s.rollback()
        s.execute(insert(ComplaintMailSource).values(created_at=when, complaint_id=by_hand, proposal_id=unused))
        s.rollback()                                                     # both free: the database takes the row
    assert (jx.count(ComplaintMailSource), jx.count(ComplaintReply)) == (1, 1)


# ---------- the join itself ----------

def test_the_journey_joins_the_existing_services_and_checks_nothing_itself():
    path = API / "qms_os" / "complaints" / "journey.py"
    ours = {n for n in _imports(path, "qms_os.complaints.journey") if n.startswith("qms_os")}
    assert ours == {"qms_os.complaints", "qms_os.complaints.service", "qms_os.drafts", "qms_os.drafts.service",
                    "qms_os.models", *(f"qms_os.models.{m}" for m in ("AgentProfile", "Complaint", "ComplaintReply",
                                                                      "MessageDraft", "User")),
                    "qms_os.services", "qms_os.services.mail_proposals", "qms_os.services.common",
                    "qms_os.services.common.RuleViolation"}, sorted(ours)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = {f"{n.value.id}.{n.attr}" for n in ast.walk(tree) if isinstance(n, ast.Attribute)
             and isinstance(n.value, ast.Name) and n.value.id in ("CS", "DS", "PR")}
    # each step is the service's own function, with its own checks; no approval, delivery or transition is reachable
    assert calls == {"PR.decide", "PR.proposals_in_scope", "CS.register", "CS.require", "CS.evidence_links",
                     "CS.COMPLAINT", "DS.create", "DS._audit", "DS._author"}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} \
        | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"role", "Role", "active", "can_read", "can_read_original", "Forbidden", "NotFound"}
