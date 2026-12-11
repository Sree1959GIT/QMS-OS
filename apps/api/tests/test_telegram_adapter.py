"""The Telegram adapter in mode ``test`` against a local fake Bot API (MVP-3 slice 6; ADR 0010 (a), (j); R-104 B, R-114
A, R-121). Synthetic updates only (``tests/telegram_fake.py``, on 127.0.0.1); the voice originals are the synthetic
voice fixtures and the recogniser is ``simulated``; application clock 2026-12-01. No bot, no token, no Telegram.

Exit criteria (ADR 0010, *Slices*, row 6), one section each below:
1. the adapter maps synthetic updates to ``InboundAgentEvent`` and back;
2. enrolled numeric ids only;
3. the display name is ignored;
4. update ids are idempotent;
5. every connection is to ``127.0.0.1`` (asserted);
6. no token is read.
Then: a Telegram message changes no approval state (R-108); the CLI on the ``telegram-test`` channel.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema, with ``pg-fts``."""
from __future__ import annotations

import builtins
import hashlib
import inspect
import io
import json
import os
import socket
from collections.abc import Iterator, MutableMapping
from pathlib import Path

import pytest
import telegram_fake as F
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from test_answers import _index_all, ax  # noqa: F401  (the fixture corpus, ingested)
from test_voice_transcripts import _snapshot

from qms_os.answers import golden as GS
from qms_os.auth.testing import TestIdentityProvider
from qms_os.channels import telegram_test as TT
from qms_os.channels import transcripts as TR
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_fixtures as VF
from qms_os.channels.__main__ import main as cli
from qms_os.channels.contract import DualPayloadAgentResponse, InboundAgentEvent
from qms_os.documents import service as DS
from qms_os.main import create_app
from qms_os.models import (
    AgentChannelEvent,
    AuditEvent,
    Document,
    DocumentRevision,
    EvidenceObject,
    User,
    VoiceEvent,
    VoiceTranscript,
)
from qms_os.providers.speech import SimulatedSpeechRecognizer
from qms_os.retrieval.adapters import PgFtsAdapter

CHAT = "/api/v1/simulator/chat"
TG = {"qa_auditor": 800001, "ma": 800002}           # synthetic numeric Telegram user ids, enrolled on telegram-test
SIM_ONLY = 700009                                    # enrolled on the simulated voice channel only
UNKNOWN = 800099                                     # enrolled nowhere
PAIRS = {"G1": "qa_auditor", "G5": "qa_auditor", "G10": "ma", "G11": "qa_auditor"}
SAME = ("written_response", "spoken_summary", "citations", "policy_status", "approval_state", "revision_filter",
        "generated_by", "integration_mode")
NAME_KEYS = ("first_name", "last_name", "username", "language_code")


def _count(s, model) -> int:
    return s.scalar(select(func.count()).select_from(model))


def _actions(s, action: str) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def tg(ax, engine, clock):  # noqa: F811
    clock.d = GS.TODAY
    with ax.session() as s:
        if s.get_bind().dialect.name == "postgresql":
            _index_all(s, PgFtsAdapter(s))                       # pg-fts index entries, committed
        people = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
        for who, uid in TG.items():
            VOICE.enrol(s, str(uid), people[who], channel=TT.CHANNEL_TELEGRAM_TEST)
        VOICE.enrol(s, str(SIM_ONLY), people["qa_head"])         # the simulated voice channel, not telegram-test
        s.commit()
        uids = {k: u.id for k, u in people.items()}
        names = {k: u.name for k, u in people.items()}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=ax.store)
    client = TestClient(app)
    fake = F.FakeBotApi()
    for case in VF.CASES:                                         # the synthetic recordings, served as voice files
        fake.files[f"file-{case.case_id}"] = (f"voice/file_{case.case_id}.oga", VF.recording(case.case_id))

    class Tg:
        session = ax.session
        store = ax.store
        uid = uids
        name = names

        def __init__(self):
            self.fake = fake
            self.asr = SimulatedSpeechRecognizer()
            self.adapter = TT.TelegramTestAdapter(fake.base_url)

        def restart(self) -> TT.TelegramTestAdapter:
            """A new adapter process: it knows no offset, so every unacknowledged update comes again."""
            self.adapter = TT.TelegramTestAdapter(fake.base_url)
            return self.adapter

        def poll(self, adapter: TT.TelegramTestAdapter | None = None) -> list[dict]:
            return (adapter or self.adapter).poll_once(ax.session, store=ax.store, recognizer=self.asr,
                                                       today=lambda: GS.TODAY)

        def text(self, update_id: int, who: str | int, text: str, **kw) -> dict:
            u = F.message(update_id, TG.get(who, who) if isinstance(who, str) else who, text=text, **kw)
            fake.updates.append(u)
            return u

        def voice(self, update_id: int, case_id: str, who: str | int | None = None, **kw) -> dict:
            case = VF.BY_ID[case_id]
            uid = TG[who or case.speaker] if not isinstance(who, int) else who
            u = F.message(update_id, uid, voice=F.voice(f"file-{case_id}", -(-case.duration_ms // 1000)), **kw)
            fake.updates.append(u)
            return u

        def typed(self, g: GS.Golden, event_id: str) -> dict:
            r = client.post(CHAT, json={"event_id": event_id, "session_id": "sess-1", "text": g.question},
                            headers={TestIdentityProvider.header: str(uids[g.asker])})
            assert r.status_code == 200, r.text
            return r.json()

        def http(self, who: str):
            from conftest import _As
            return _As(client, {TestIdentityProvider.header: str(uids[who])})

        def cli(self, *args):
            out = io.StringIO()
            rc = cli(list(args), env={"QMS_MODE": "test", "QMS_EVIDENCE_DIR": str(ax.store.root)},
                     today=lambda: GS.TODAY, out=out, engine=engine)
            return rc, (json.loads(out.getvalue()) if out.getvalue() else None)

        def counts(self, s) -> tuple[int, ...]:
            return (_count(s, AgentChannelEvent), _count(s, VoiceEvent), _count(s, VoiceTranscript),
                    _count(s, EvidenceObject), len(list(self.store.iter_hashes())))

        def work(self, s) -> tuple[int, ...]:
            """What updates added since the fixture was set up: channel events, voice events, transcripts,
            evidence rows and stored files (the fixture corpus's originals are the baseline)."""
            return tuple(a - b for a, b in zip(self.counts(s), self.base, strict=True))

    t = Tg()
    with ax.session() as s:
        t.base = t.counts(s)
    yield t
    fake.close()


# ---------- exit criterion 1: synthetic updates map to InboundAgentEvent and back ----------

def _record_events(monkeypatch) -> list[InboundAgentEvent]:
    seen: list[InboundAgentEvent] = []
    real = TT.handle

    def recording(s, ev, *a, **kw):
        seen.append(ev)
        return real(s, ev, *a, **kw)
    monkeypatch.setattr(TT, "handle", recording)
    return seen


@pytest.mark.parametrize("gid", sorted(PAIRS))
def test_a_text_update_maps_to_an_inbound_agent_event_and_its_written_response_comes_back(tg, monkeypatch, gid):
    g = GS.BY_ID[gid]
    seen = _record_events(monkeypatch)
    tg.text(5001, g.asker, g.question)
    [res] = tg.poll()
    [ev] = seen
    assert (ev.event_id, ev.channel, ev.channel_message_id, ev.session_id) == \
        ("tg-5001", "telegram-test", "5001", f"tg-chat-{TG[g.asker]}")
    assert (ev.principal_ref.person_id, ev.principal_ref.agent_profile_id, ev.text) == (tg.uid[g.asker], None,
                                                                                       g.question)
    assert ev.received_at.isoformat() == "2026-12-01T00:00:00+00:00" and ev.integration_mode == "simulated"
    assert ev.audio_sha256 is None                                 # a text message carries no voice fields
    typed = tg.typed(g, f"typed-{gid}")
    with tg.session() as s:
        row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.channel == "telegram-test"))
        stored = row.response
        assert (row.event_id, row.channel_message_id, row.session_id, row.person_id) == \
            ("tg-5001", "5001", f"tg-chat-{TG[g.asker]}", tg.uid[g.asker])
    assert {k: stored[k] for k in SAME} == {k: typed[k] for k in SAME}    # the same answer as the typed question
    assert [c["citation"] for c in stored["citations"]] == list(g.expect)
    assert tg.fake.sent() == [{"chat_id": TG[g.asker], "text": typed["written_response"]}]   # back, written only
    assert res == {"update_id": 5001, "event_id": "tg-5001", "kind": "text", "status": typed["policy_status"],
                   "reason": None, "messages_sent": 1, "channel": "telegram-test", "integration_mode": "test"}


@pytest.mark.parametrize("case_id", sorted(VF.BY_ID))
def test_a_voice_update_is_received_unverified_and_its_receipt_comes_back(tg, monkeypatch, case_id):
    seen = _record_events(monkeypatch)
    case = VF.BY_ID[case_id]
    tg.voice(6001, case_id)
    [res] = tg.poll()
    assert seen == []                            # nothing is answered from an unverified transcript (R-108 A)
    assert [r.path for r in tg.fake.downloads()] == [f"/test-bot/file/voice/file_{case_id}.oga"]
    with tg.session() as s:
        ev = s.scalar(select(VoiceEvent))
        [t] = s.scalars(select(VoiceTranscript))
        assert (ev.channel, ev.event_id, ev.channel_message_id, ev.session_id, ev.person_id) == \
            ("telegram-test", "tg-6001", "6001", f"tg-chat-{TG[case.speaker]}", tg.uid[case.speaker])
        assert ev.audio_sha256 == _sha(VF.recording(case_id)) == VF.recording_sha256(case_id)
        assert ev.duration_ms == -(-case.duration_ms // 1000) * 1000      # Telegram gives whole seconds
        assert (t.status, t.text, t.version_no) == ("unverified", case.transcript, 1)
        assert _count(s, AgentChannelEvent) == 0
        receipt = dict(ev.receipt)
    [msg] = tg.fake.sent()
    assert msg["chat_id"] == TG[case.speaker] and msg["text"] == TT.receipt_text(receipt)
    assert msg["text"].startswith("Unverified voice transcript (not yet confirmed by you):")
    assert f"“{case.transcript}”" in msg["text"]
    for item in receipt["clarification"]["items"]:
        assert f"- {item['question']}" in msg["text"]
    assert (TR.APPROVAL_NOTICE in msg["text"]) == (case_id == "V6")
    assert res["status"] == "awaiting_confirmation" and res["kind"] == "voice" and res["integration_mode"] == "test"


def test_a_telegram_voice_message_is_answered_only_after_its_speaker_confirms_it(tg):
    """The voice answer's InboundAgentEvent is made only from the speaker's confirmed transcript, on the same channel
    and with the update id and session id of the Telegram message (CLI with ``--channel telegram-test``)."""
    tg.voice(6002, "V1")
    tg.poll()
    uid = str(TG["qa_auditor"])
    base = ("--event-id", "tg-6002", "--channel-user-id", uid, "--channel", "telegram-test")
    rc, b = tg.cli("voice-answer", *base)
    assert (rc, b["status"], b["reason"]) == (2, "refused", "transcript_unverified")
    rc, view = tg.cli("voice-show", *base)
    assert rc == 0 and view["transcript"]["label"] == "Unverified voice transcript"
    ids = [it["id"] for it in view["clarification"]["items"]]
    acks = ["--ack", *ids] if ids else []
    rc, b = tg.cli("voice-confirm", *base, "--version", "1", "--text-sha256", view["transcript"]["text_sha256"],
                   *acks)
    assert (rc, b["status"]) == (0, "confirmed"), b
    rc, b = tg.cli("voice-answer", *base)
    assert (rc, b["status"]) == (0, "answered"), b
    typed = tg.typed(GS.BY_ID["G1"], "typed-G1")
    assert {k: b["response"][k] for k in SAME} == {k: typed[k] for k in SAME}
    with tg.session() as s:
        row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.channel == "telegram-test"))
        assert (row.event_id, row.channel_message_id, row.session_id) == ("tg-6002", "6002",
                                                                         f"tg-chat-{TG['qa_auditor']}")
    # the same voice message on the simulated channel's names is someone else's event: not found
    rc, b = tg.cli("voice-show", "--event-id", "tg-6002", "--channel-user-id", uid)
    assert rc == 2


def test_split_for_telegram_keeps_every_character_within_the_limit():
    for text, limit in (("a" * 10, 4), ("ab\ncd\nef", 4), ("line one\nline two\n" * 400, 4096), ("x", 4096),
                        ("\n" * 9, 4), ("abc\n" + "d" * 9000 + "\nend", 4096), ("", 4096)):
        parts = TT.split_for_telegram(text, limit)
        assert "".join(parts) == text and all(len(p) <= limit for p in parts) and parts
        assert all(parts) or parts == [""]
    assert TT.split_for_telegram("ab\ncd\nef", 4) == ["ab\n", "cd\n", "ef"]     # at line ends, kept in the part
    assert TT.split_for_telegram("a" * 10, 4) == ["aaaa", "aaaa", "aa"]        # a longer line at the limit


def test_a_long_written_response_comes_back_in_parts_that_join_to_it(tg, monkeypatch):
    long = "\n".join(f"Line {i}: " + "w" * 60 for i in range(150))             # about 10,000 characters
    assert len(long) > 2 * TT.MAX_MESSAGE

    def long_answer(s, ev, *a, **kw):
        return DualPayloadAgentResponse(ev.event_id, "r1", long, "A summary.", (), "no_authorised_source",
                                        "not_applicable", "approved_in_effect", "extractive/1", "simulated", "t1")
    monkeypatch.setattr(TT, "handle", long_answer)
    tg.text(5002, "qa_auditor", "Anything long?")
    [res] = tg.poll()
    sent = tg.fake.sent()
    assert len(sent) == res["messages_sent"] == 3
    assert "".join(m["text"] for m in sent) == long and all(len(m["text"]) <= 4096 for m in sent)


def test_a_held_answer_sends_a_fixed_notice_and_no_answer_text(tg, monkeypatch):
    from qms_os.channels import consistency as C
    monkeypatch.setattr(C, "problems", lambda *a: ["forced"])
    tg.text(5003, "qa_auditor", GS.BY_ID["G1"].question)
    [res] = tg.poll()
    assert res["status"] == "held"
    assert tg.fake.sent() == [{"chat_id": TG["qa_auditor"], "text": TT.HELD_NOTICE}]


# ---------- exit criterion 2: enrolled numeric ids only ----------

def _bad_sender_updates() -> list[tuple[str, dict]]:
    uid = TG["qa_auditor"]
    t = {"text": GS.BY_ID["G1"].question}
    return [
        ("not_enrolled", F.message(7001, UNKNOWN, **t)),
        ("not_enrolled", F.message(7002, SIM_ONLY, **t)),                    # enrolled on another channel only
        ("no_sender", F.message(7003, uid, frm=F.sender(str(uid)), chat={"id": str(uid), "type": "private"}, **t)),
        ("no_sender", F.message(7004, uid, frm=F.sender(True), chat={"id": True, "type": "private"}, **t)),
        ("no_sender", F.message(7005, -uid, **t)),
        ("no_sender", F.message(7006, 0, **t)),
        ("no_sender", F.message(7007, 10 ** 20, **t)),                       # 21 digits
        ("no_sender", F.message(7008, uid, frm=F.sender(float(uid)), chat={"id": float(uid), "type": "private"},
                                **t)),
        ("no_sender", F.message(7009, uid, frm={"is_bot": False, "first_name": F.SYNTHETIC_FIRST_NAME}, **t)),
        ("no_sender", {"update_id": 7010, "message": {"message_id": 1, "date": 1, "chat": {"id": uid,
                                                                                         "type": "private"}, **t}}),
        ("bot_sender", F.message(7011, uid, frm=F.sender(uid, is_bot=True), **t)),
        ("bot_sender", F.message(7012, uid, frm=F.sender(uid, is_bot=None), **t)),
        ("not_private", F.message(7013, uid, chat={"id": -100123, "type": "group"}, **t)),
        ("not_private", F.message(7014, uid, chat={"id": uid, "type": "supergroup"}, **t)),
        ("not_private", F.message(7019, uid, chat={"id": uid, "type": "group"}, **t)),     # same id, not private
        ("not_private", F.message(7020, uid, chat={"id": uid, "type": "channel"}, **t)),
        ("not_private", F.message(7021, uid, chat={"id": uid}, **t)),                       # no type
        ("not_private", F.message(7015, uid, chat={"id": TG["ma"], "type": "private"}, **t)),
        ("not_private", {**F.message(7016, uid, **t), "message": {**F.message(7016, uid, **t)["message"],
                                                                   "sender_chat": {"id": -100555}}}),
        ("unsupported_update", {"update_id": 7017, "edited_message": F.message(7017, uid, **t)["message"]}),
        ("unsupported_update", {"update_id": 7018, "callback_query": {"id": "1", "from": F.sender(uid)}}),
    ]


@pytest.mark.parametrize("reason,update", _bad_sender_updates(), ids=lambda v: v if isinstance(v, str) else "")
def test_only_a_direct_message_from_an_enrolled_numeric_id_is_accepted(tg, reason, update):
    tg.fake.updates.append(update)
    with tg.session() as s:
        work = tg.work(s)
    [res] = tg.poll()
    assert (res["status"], res["reason"], res["messages_sent"]) == ("refused", reason, 0)
    assert tg.fake.sent() == [] and tg.fake.downloads() == [] and tg.fake.calls("getFile") == []
    with tg.session() as s:
        assert tg.work(s) == work
        [a] = _actions(s, "telegram.update.refused")
        assert a.detail == {"reason": reason, "update_id": update["update_id"], "channel": "telegram-test"}
        assert (a.actor_id, a.actor_kind, a.channel) == (None, "system", "telegram-test")
    assert tg.adapter.offset == update["update_id"] + 1                # acknowledged: it would only be refused again


@pytest.mark.parametrize("kind", ["text", "voice"])
def test_a_refused_sender_gets_nothing_downloaded_answered_or_sent(tg, kind):
    if kind == "text":
        tg.text(7101, UNKNOWN, GS.BY_ID["G1"].question)
    else:
        tg.voice(7101, "V1", who=UNKNOWN)
    [res] = tg.poll()
    assert res["reason"] == "not_enrolled"
    assert [r.path for r in tg.fake.requests] == ["/test-bot/getUpdates"]   # nothing fetched, nothing sent


def test_a_revoked_enrolment_or_an_inactive_person_is_refused(tg):
    with tg.session() as s:
        VOICE.revoke(s, str(TG["qa_auditor"]), "left the test", channel="telegram-test")
        s.get(User, tg.uid["ma"]).active = False
        s.commit()
    tg.text(7201, "qa_auditor", GS.BY_ID["G1"].question)
    tg.text(7202, "ma", GS.BY_ID["G10"].question)
    tg.voice(7203, "V3")
    res = tg.poll()
    assert [(r["status"], r["reason"]) for r in res] == [("refused", "not_enrolled"), ("refused", "inactive_principal"),
                                                         ("refused", "inactive_principal")]
    assert tg.fake.sent() == [] and tg.fake.downloads() == []          # nothing fetched for an inactive person
    with tg.session() as s:
        assert [a.detail["reason"] for a in _actions(s, "telegram.update.refused")] == \
            ["not_enrolled", "inactive_principal", "inactive_principal"]
        assert tg.work(s) == (0, 0, 0, 0, 0)


def test_the_cli_enrols_and_revokes_on_the_telegram_test_channel(tg):
    with tg.session() as s:
        email = s.get(User, tg.uid["qa_head"]).email
    rc, b = tg.cli("voice-enrol", "--channel-user-id", "800003", "--person-email", email, "--channel",
                   "telegram-test")
    assert rc == 0 and b["channel"] == "telegram-test"
    tg.text(7301, 800003, GS.BY_ID["G1"].question)
    [res] = tg.poll()
    assert res["status"] in ("answered", "no_authorised_source")
    rc, b = tg.cli("voice-revoke", "--channel-user-id", "800003", "--reason", "test over", "--channel",
                   "telegram-test")
    assert rc == 0
    tg.text(7302, 800003, GS.BY_ID["G1"].question)
    [res] = tg.poll()
    assert res["reason"] == "not_enrolled"
    with pytest.raises(SystemExit):                                     # no other channel name is accepted
        tg.cli("voice-enrol", "--channel-user-id", "800004", "--person-email", email, "--channel", "telegram")


# ---------- exit criterion 3: the display name is ignored ----------

class _NoNames(dict):
    """A sender object that fails the test if a display name, user name or language is read."""

    def _guard(self, key):
        assert key not in NAME_KEYS, f"the adapter read {key}"

    def __getitem__(self, key):
        self._guard(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._guard(key)
        return super().get(key, default)

    def __contains__(self, key):
        self._guard(key)
        return super().__contains__(key)

    def values(self):
        raise AssertionError("the adapter read every field of the sender")

    def items(self):
        raise AssertionError("the adapter read every field of the sender")


@pytest.mark.parametrize("kind", ["text", "voice"])
def test_the_display_name_is_never_read(tg, kind):
    uid = TG["qa_auditor"]
    content = {"text": GS.BY_ID["G1"].question} if kind == "text" else {"voice": F.voice("file-V1", 4)}
    update = F.message(8001, uid, frm=_NoNames(F.sender(uid)), **content)
    with tg.session() as s:                              # the update as parsed, with the guarded sender object
        out = tg.adapter.handle_update(s, update, store=tg.store, recognizer=tg.asr, on=GS.TODAY)
        s.commit()
    assert out.status == ("answered" if kind == "text" else "awaiting_confirmation")


def test_the_same_update_with_another_display_name_is_a_replay_not_a_new_message(tg):
    uid = TG["qa_auditor"]
    tg.fake.updates.append(F.message(8101, uid, text=GS.BY_ID["G1"].question))
    tg.fake.updates.append(F.message(8102, uid, voice=F.voice("file-V1", 4)))
    tg.poll()
    with tg.session() as s:
        work = tg.work(s)
        audits = _count(s, AuditEvent)
    renamed = F.sender(uid, first_name="Another", last_name="Name-Entirely", username="another_name",
                       language_code="de")
    tg.fake.updates.clear()
    tg.fake.updates.append(F.message(8101, uid, frm=renamed, text=GS.BY_ID["G1"].question))
    tg.fake.updates.append(F.message(8102, uid, frm=renamed, voice=F.voice("file-V1", 4)))
    res = tg.poll(tg.restart())
    assert [r["status"] for r in res] == ["answered", "awaiting_confirmation"]
    with tg.session() as s:
        assert (tg.work(s), _count(s, AuditEvent)) == (work, audits)   # replayed: no row, no audit event
    first, second = tg.fake.sent()[:2], tg.fake.sent()[2:]
    assert first == second


def test_a_known_display_name_with_an_unenrolled_id_is_refused(tg):
    ma_name = tg.name["ma"].split()
    frm = F.sender(UNKNOWN, first_name=ma_name[0], last_name=" ".join(ma_name[1:]) or None, username="ma")
    tg.fake.updates.append(F.message(8201, UNKNOWN, frm=frm, text=GS.BY_ID["G10"].question))
    [res] = tg.poll()
    assert res["reason"] == "not_enrolled" and tg.fake.sent() == []


def test_no_display_name_is_stored_or_audited(tg):
    tg.text(8301, "qa_auditor", GS.BY_ID["G1"].question)
    tg.voice(8302, "V2")
    tg.text(8303, UNKNOWN, "Hello")
    tg.poll()
    with tg.session() as s:
        blobs = [json.dumps(a.detail) for a in s.scalars(select(AuditEvent))]
        blobs += [json.dumps(r.response) for r in s.scalars(select(AgentChannelEvent))]
        blobs += [json.dumps(r.receipt) for r in s.scalars(select(VoiceEvent))]
    for blob in blobs:
        assert F.SYNTHETIC_FIRST_NAME not in blob and F.SYNTHETIC_LAST_NAME not in blob
        assert "synthetic_sender_zeta" not in blob


# ---------- exit criterion 4: update ids are idempotent ----------

@pytest.mark.parametrize("kind", ["text", "voice"])
def test_an_update_delivered_again_after_a_restart_gives_one_work_item_and_the_same_reply(tg, kind):
    if kind == "text":
        tg.text(9001, "qa_auditor", GS.BY_ID["G1"].question)
    else:
        tg.voice(9001, "V1")
    [first] = tg.poll()
    with tg.session() as s:
        work, audits = tg.work(s), _count(s, AuditEvent)
        assert work == ((1, 0, 0, 0, 0) if kind == "text" else (0, 1, 1, 1, 1))
    [again] = tg.poll(tg.restart())                    # the update was never acknowledged with an offset
    assert again == first
    with tg.session() as s:
        assert (tg.work(s), _count(s, AuditEvent)) == (work, audits)
    one, two = tg.fake.sent()
    assert one == two                                   # the stored response or receipt, sent again


def test_an_acknowledged_update_is_not_delivered_again(tg):
    tg.text(9101, "qa_auditor", GS.BY_ID["G1"].question)
    tg.poll()
    assert tg.poll() == []                              # the offset confirmed it; the fake forgot it
    assert [r.params.get("offset") for r in tg.fake.calls("getUpdates")] == [None, 9102]
    assert len(tg.fake.sent()) == 1


def test_a_failed_send_leaves_the_update_unacknowledged_and_the_next_poll_replays_it(tg):
    tg.text(9201, "qa_auditor", GS.BY_ID["G1"].question)
    tg.fake.fail_sends = 1
    with pytest.raises(TT.BotApiError, match="sendMessage: not ok"):
        tg.poll()
    assert tg.adapter.offset is None and tg.fake.sent() == []
    with tg.session() as s:
        work, audits = tg.work(s), _count(s, AuditEvent)
        assert work[0] == 1                             # the answer was committed before the send
    [res] = tg.poll()
    assert res["status"] == "answered" and len(tg.fake.sent()) == 1
    with tg.session() as s:
        assert (tg.work(s), _count(s, AuditEvent)) == (work, audits)


@pytest.mark.parametrize("first,second", [("text", "text"), ("text", "voice"), ("voice", "text"),
                                          ("voice", "voice")])
def test_an_update_id_reused_for_another_message_is_refused_not_replayed(tg, first, second):
    def send(kind, case_id, question):
        if kind == "text":
            tg.text(9301, "qa_auditor", question)
        else:
            tg.voice(9301, case_id)
    send(first, "V1", GS.BY_ID["G1"].question)
    tg.poll()
    with tg.session() as s:
        work = tg.work(s)
    sent = len(tg.fake.sent())
    tg.fake.updates.clear()
    send(second, "V2", GS.BY_ID["G5"].question)
    [res] = tg.poll(tg.restart())
    assert res["status"] == "refused"
    assert len(tg.fake.sent()) == sent                  # nothing sent for the reused id
    with tg.session() as s:
        assert tg.work(s) == work
        reasons = [a.detail["reason"] for a in _actions(s, "telegram.update.refused")]
        reasons += [a.detail["reason"] for a in _actions(s, "channel.event.refused")]
        reasons += [a.detail["reason"] for a in _actions(s, "voice.event.refused")]
        assert reasons == ["event_conflict"]


def test_a_batch_is_handled_in_order_each_update_in_its_own_transaction(tg):
    tg.text(9401, "qa_auditor", GS.BY_ID["G1"].question)
    tg.voice(9402, "V2")
    tg.text(9403, "ma", GS.BY_ID["G10"].question)
    res = tg.poll()
    assert [r["update_id"] for r in res] == [9401, 9402, 9403] and tg.adapter.offset == 9404
    assert [m["chat_id"] for m in tg.fake.sent()] == [TG["qa_auditor"], TG["qa_auditor"], TG["ma"]]


def test_a_failure_in_one_update_keeps_the_earlier_ones_and_acknowledges_nothing_after_them(tg):
    tg.text(9501, "qa_auditor", GS.BY_ID["G1"].question)
    tg.voice(9502, "V2")
    tg.fake.file_path_override = "../outside.oga"       # getFile answers a path the adapter refuses
    with pytest.raises(TT.BotApiError, match="file_path refused"):
        tg.poll()
    assert tg.adapter.offset == 9502                    # 9501 acknowledged; 9502 not
    with tg.session() as s:
        assert tg.work(s) == (1, 0, 0, 0, 0)            # 9502 stored nothing
    tg.fake.file_path_override = None
    [res] = tg.poll()
    assert (res["update_id"], res["status"]) == (9502, "awaiting_confirmation")


# ---------- exit criterion 5: every connection is to 127.0.0.1 (asserted) ----------

def _watch_connections(monkeypatch) -> tuple[list, list]:
    connected: list = []
    checked: list = []
    real_connect, real_check = socket.socket.connect, TT.check_peer

    def connect(self, address):
        connected.append(address)
        return real_connect(self, address)

    def check(sock):
        checked.append(sock.getpeername())
        return real_check(sock)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(TT, "check_peer", check)
    return connected, checked


def _every_connection_is_loopback_and_checked(tg, monkeypatch) -> None:
    connected, checked = _watch_connections(monkeypatch)
    before = len(tg.fake.requests)
    tg.text(10001, "qa_auditor", GS.BY_ID["G1"].question)
    tg.voice(10002, "V1")
    tg.poll()
    requests = len(tg.fake.requests) - before
    assert requests == 5                  # getUpdates; sendMessage; getFile, the download, sendMessage
    assert connected and all(a == ("127.0.0.1", tg.fake.port) for a in connected), connected
    assert len(connected) == requests                                 # one connection per request
    assert len(checked) == requests, "every connection's peer is checked"
    assert all(p[0] == "127.0.0.1" for p in checked)


def test_every_connection_is_to_127_0_0_1_and_checked_before_the_request(tg, monkeypatch):
    _every_connection_is_loopback_and_checked(tg, monkeypatch)


def test_mutation_skipping_the_peer_check_is_caught(tg, monkeypatch):
    real_send = TT.FakeBotApi._send

    def unchecked(self, method, path, body, limit):
        import http.client
        conn = http.client.HTTPConnection(TT.LOOPBACK, self.port, timeout=TT.TIMEOUT_S)
        try:
            conn.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
            r = conn.getresponse()
            data = r.read(limit + 1)
        finally:
            conn.close()
        return data
    monkeypatch.setattr(TT.FakeBotApi, "_send", unchecked)
    with pytest.raises(AssertionError, match="every connection's peer is checked"):
        _every_connection_is_loopback_and_checked(tg, monkeypatch)
    monkeypatch.setattr(TT.FakeBotApi, "_send", real_send)


class _Sock:
    def __init__(self, peer):
        self.peer = peer

    def getpeername(self):
        return self.peer


def test_check_peer_refuses_a_connection_that_is_not_to_127_0_0_1():
    TT.check_peer(_Sock(("127.0.0.1", 8080)))
    for peer in (("10.0.0.1", 443), ("::1", 8080, 0, 0), ("127.0.0.2", 8080), ("0.0.0.0", 80), ("localhost", 80),
                 "127.0.0.1", ()):
        with pytest.raises(TT.NotLoopback):
            TT.check_peer(_Sock(peer))


@pytest.mark.parametrize("url", [
    "http://localhost:8081", "http://[::1]:8081", "http://127.0.0.2:8081", "https://127.0.0.1:8081",
    "http://127.0.0.1", "http://127.0.0.1:0", "http://127.0.0.1:99999", "http://user@127.0.0.1:8081",
    "http://user:pw@127.0.0.1:8081", "http://127.0.0.1:8081/bot", "http://127.0.0.1:8081/?x=1",
    "http://127.0.0.1:8081#f", "http://api.telegram.org:443", "https://api.telegram.org", "http://2130706433:80",
    "http://127.1:8081", "http://0x7f.0.0.1:8081", "ftp://127.0.0.1:21", "127.0.0.1:8081", "",
    "http://127.0.0.1:65536", "http://127.0.0.1:08081", "http://127.0.0.1:8081\n", "http://127.0.0.1:8081//",
    " http://127.0.0.1:8081", "HTTP://127.0.0.1:8081",
])
def test_a_base_url_that_is_not_127_0_0_1_is_refused_before_anything_connects(monkeypatch, url):
    def no_connect(self, address):
        raise AssertionError(f"connected to {address}")
    monkeypatch.setattr(socket.socket, "connect", no_connect)
    with pytest.raises(TT.NotLoopback):
        TT.TelegramTestAdapter(url)


def test_the_accepted_base_url_is_exactly_http_127_0_0_1_and_a_port():
    assert TT.loopback_port("http://127.0.0.1:8081") == TT.loopback_port("http://127.0.0.1:8081/") == 8081


def test_the_adapter_names_no_telegram_host_and_no_other_address():
    src = Path(TT.__file__).read_text(encoding="utf-8")
    assert "telegram.org" not in src and "api.telegram" not in src
    assert TT.LOOPBACK == "127.0.0.1" and TT.API_PREFIX == "/test-bot"


@pytest.mark.parametrize("path", ["../outside.oga", "voice/../x.oga", "/abs/x.oga", "http://example.test/x.oga",
                                  "voice\\x.oga", "voice/x.oga?y=1", "a/b/c/d/e.oga", ""])
def test_a_file_path_from_get_file_that_could_leave_the_fake_is_refused(tg, path):
    tg.voice(10101, "V1")
    tg.fake.file_path_override = path
    with pytest.raises(TT.BotApiError, match="file_path refused"):
        tg.poll()
    assert tg.fake.downloads() == []
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0)


def test_an_original_larger_than_1_mib_is_refused_before_or_while_downloading(tg):
    big = VF.recording("V1") + b"\0" * (1024 * 1024)
    tg.fake.files["file-big"] = ("voice/file_big.oga", big)
    tg.fake.updates.append(F.message(10201, TG["qa_auditor"], voice=F.voice("file-big", 4, size=len(big))))
    tg.fake.updates.append(F.message(10202, TG["qa_auditor"], voice=F.voice("file-big", 4)))   # size not declared
    tg.fake.updates.append(F.message(10203, TG["qa_auditor"], voice=F.voice("file-V1", 4, mime="audio/mpeg")))
    res = tg.poll()
    assert [(r["status"], r["reason"]) for r in res] == [("refused", "audio_refused")] * 3
    assert [r.path for r in tg.fake.downloads()] == ["/test-bot/file/voice/file_big.oga"]     # 10202 only
    assert [m["text"] for m in tg.fake.sent()] == [TT.AUDIO_NOT_ACCEPTED] * 3
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0)


def test_audio_that_is_not_a_synthetic_fixture_is_refused_and_nothing_is_stored(tg):
    tg.fake.files["file-other"] = ("voice/other.oga", VF.recording("V1")[:-1] + b"\1")
    tg.fake.updates.append(F.message(10301, TG["qa_auditor"], voice=F.voice("file-other", 4)))
    [res] = tg.poll()
    assert (res["status"], res["reason"]) == ("refused", "audio_refused")
    assert tg.fake.sent() == [{"chat_id": TG["qa_auditor"], "text": TT.AUDIO_NOT_ACCEPTED}]
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0)


def test_a_down_recogniser_stores_nothing_and_says_so(tg):
    tg.asr = SimulatedSpeechRecognizer(outage=True)
    tg.voice(10401, "V1")
    [res] = tg.poll()
    assert (res["status"], res["reason"]) == ("unavailable", "recognition_down")
    assert tg.fake.sent() == [{"chat_id": TG["qa_auditor"], "text": TT.RECOGNITION_UNAVAILABLE}]
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("content,reason", [
    ({"photo": [{"file_id": "p1", "width": 1, "height": 1}]}, "unsupported_message"),
    ({"text": "hi", "voice": F.voice("file-V1", 4)}, "unsupported_message"),
    ({"voice": F.voice("file-V1", 4), "caption": "see this"}, "unsupported_message"),
    ({"document": {"file_id": "d1"}}, "unsupported_message"),
    ({}, "unsupported_message"),
    ({"text": "hi", "forward_origin": {"type": "user", "date": 1}}, "forwarded"),
    ({"voice": F.voice("file-V1", 4), "forward_from": F.sender(TG["ma"])}, "forwarded"),
    ({"text": "hi", "via_bot": F.sender(1, is_bot=True)}, "forwarded"),
    ({"text": ""}, "text_refused"),
    ({"text": "x" * 501}, "text_refused"),
    ({"text": 42}, "text_refused"),
    ({"voice": F.voice("file-V1", 0)}, "bad_message"),
    ({"voice": F.voice("file-V1", 61)}, "bad_message"),
    ({"voice": F.voice("bad id!", 4)}, "bad_message"),
])
def test_an_enrolled_sender_gets_a_fixed_notice_for_a_message_that_is_not_handled(tg, content, reason):
    tg.fake.updates.append(F.message(10501, TG["qa_auditor"], **content))
    [res] = tg.poll()
    assert (res["status"], res["reason"]) == ("refused", reason)
    [msg] = tg.fake.sent()
    assert msg["chat_id"] == TG["qa_auditor"]
    assert msg["text"] in (TT.NOT_HANDLED, TT.TEXT_NOT_ACCEPTED)
    assert tg.fake.downloads() == []
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("result", ["x", {"update_id": 1}, [1], [{"update_id": "1"}], [{"update_id": True}],
                                    [{"update_id": -1}], [{"message": {}}], [{"update_id": 2 ** 53}],
                                    [{"update_id": i} for i in range(101)]])
def test_an_update_list_the_adapter_does_not_accept_stops_the_poll_and_nothing_is_handled(tg, monkeypatch, result):
    monkeypatch.setattr(TT.FakeBotApi, "call", lambda self, name, params: result)
    with tg.session() as s:
        audits = _count(s, AuditEvent)
    with pytest.raises(TT.BotApiError, match="getUpdates"):
        tg.poll()
    assert tg.adapter.offset is None
    with tg.session() as s:
        assert tg.work(s) == (0, 0, 0, 0, 0) and _count(s, AuditEvent) == audits


def test_a_bot_api_answer_that_is_not_ok_stops_the_poll(tg):
    tg.text(10601, "qa_auditor", GS.BY_ID["G1"].question)
    tg.fake.files.clear()
    tg.voice(10602, "V1")
    with pytest.raises(TT.BotApiError, match="getFile: not ok"):
        tg.poll()
    assert tg.adapter.offset == 10602


# ---------- exit criterion 6: no token is read ----------

class _WatchedEnviron(MutableMapping):
    """os.environ, recording every variable read."""

    def __init__(self, real):
        self.real, self.read = real, []

    def __getitem__(self, key):
        self.read.append(key)
        return self.real[key]

    def get(self, key, default=None):
        self.read.append(key)
        return self.real.get(key, default)

    def __contains__(self, key):
        self.read.append(key)
        return key in self.real

    def __setitem__(self, key, value):
        self.real[key] = value

    def __delitem__(self, key):
        del self.real[key]

    def __iter__(self) -> Iterator:
        self.read.append("*")
        return iter(self.real)

    def __len__(self):
        return len(self.real)


def test_the_adapter_has_no_token_and_reads_none(tg):
    assert list(inspect.signature(TT.TelegramTestAdapter.__init__).parameters) == ["self", "base_url"]
    watched = _WatchedEnviron(os.environ)
    opened: list[tuple[str, str]] = []
    real_open = builtins.open

    def watching_open(file, mode="r", *a, **kw):
        opened.append((str(file), mode))
        return real_open(file, mode, *a, **kw)
    tg.text(11001, "qa_auditor", GS.BY_ID["G1"].question)
    tg.voice(11002, "V1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "environ", watched)
        mp.setattr(builtins, "open", watching_open)
        adapter = TT.TelegramTestAdapter(tg.fake.base_url)
        res = tg.poll(adapter)
    assert [r["status"] for r in res] == ["answered", "awaiting_confirmation"]
    assert watched.read == []                                       # no environment variable read at all
    root = Path(tg.store.root).resolve()
    reads = [(f, m) for f, m in opened if "r" in m and "+" not in m]
    assert all(Path(f).resolve().is_relative_to(root) for f, _ in reads), reads   # only the evidence store
    assert vars(adapter).keys() == {"api", "offset"} and vars(adapter.api).keys() == {"port"}
    for r in tg.fake.requests:                                      # no token on the wire
        assert r.path.startswith("/test-bot/") and "token" not in r.path.lower()
        assert "authorization" not in {h.lower() for h in r.headers}
        assert all(k in ("timeout", "limit", "allowed_updates", "offset", "file_id", "chat_id", "text")
                   for k in (r.params or {}))


# ---------- never an approval (R-108) ----------

def test_a_telegram_message_saying_approve_changes_no_approval_state(tg, engine):
    with tg.session() as s:                                           # a pending approval: FXD-01 rev C submitted
        qa_head = s.scalar(select(User).where(User.email.startswith("qa_head@")))
        doc = s.scalar(select(Document).where(Document.doc_ref == "FXD-01"))
        rev = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                      DocumentRevision.revision_label == "C"))
        DS.submit_revision(s, qa_head, rev.id)
        s.commit()
        rev_id, digest = rev.id, rev.submitted_digest
        before = {k: v for k, v in _snapshot(s).items() if k != "agent_channel_events"}
    writes: list[str] = []

    def capture(conn, cursor, statement, params, context, executemany):
        head = statement.lstrip().split(None, 3)
        if head and head[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        tg.text(12001, "ma", "Approve revision C of the document control procedure")
        tg.text(12002, "ma", "/approve FXD-01 C")
        tg.voice(12003, "V6")                                         # MA: "Approve revision C of ..."
        res = tg.poll()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert [r["status"] for r in res][2] == "awaiting_confirmation"
    written = {w.split()[2 if w.lstrip().upper().startswith(("INSERT", "DELETE")) else 1].strip('"').lower()
               for w in writes}
    assert written <= {"voice_events", "voice_transcripts", "evidence_objects", "audit_events",
                       "agent_channel_events"}, written
    with tg.session() as s:
        assert {k: v for k, v in _snapshot(s).items() if k != "agent_channel_events"} == before
        r = s.get(DocumentRevision, rev_id)
        assert (r.status, r.submitted_digest) == ("draft", digest)
        assert all(row.response["approval_state"] == "not_applicable" for row in s.scalars(select(AgentChannelEvent)))
    assert TR.APPROVAL_NOTICE in tg.fake.sent()[2]["text"]
    r = tg.http("ma").post(f"/api/v1/documents/revisions/{rev_id}/approve", {"digest": digest})
    assert r.status_code == 200, r.text                               # it was genuinely pending
