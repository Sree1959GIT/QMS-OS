"""Reboot recovery of the voice flow with the API server as a separate process on PostgreSQL (MVP-3 slice 5; ADR 0010
(g); R-111 A, R-119; specification journey 6; voice golden case V11). Marker ``postgres``; skipped when
``QMS_TEST_POSTGRES_URL`` is unset (it runs in ``scripts\\run-pg-tests.bat`` and CI's ``postgres`` job).

Exit criteria (ADR 0010, *Slices*, row 5):
1. stopping and restarting the server after the audio is stored and before the transcript is confirmed, and after a
   response is stored and before it is fetched, loses no pending transcript or stored response;
2. a replayed update after the restart gives the stored response and no second work item;
3. a down ASR or TTS adapter shows a degraded state.

The server is the real one (``python -m uvicorn qms_os.main:create_app --factory``, ``tests/server_process.py``) in
``demo`` mode on 127.0.0.1, with the interim evidence store in this test's folder and the ``simulated`` recogniser
and synthesiser. It is stopped **abruptly** (``Popen.kill``: SIGKILL on Linux, TerminateProcess on Windows), never
by a graceful shutdown, and started again on the same database and store. The test process prepares the database
(migration, synthetic fixture, FXD-01 to FXD-07 stored, ingested and indexed for ``pg-fts``, voice enrolments and
server-side sessions issued with the server's key, as ``conftest.session_headers`` does) and reads it to check what
was stored; it never writes a voice, transcript or answer row itself. The server's clock is the host's date, so a
voice answer is compared with the same question typed on the same server, not with a golden string pinned to
2026-12-01. The database URL is never printed."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import pg_support as PG
import pytest

URL = PG.checked_url()
pytestmark = pytest.mark.postgres
if URL is None:
    pytest.skip(f"{PG.ENV} is not set", allow_module_level=True)

import server_process as SP  # noqa: E402
from conftest import write_test_key  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from test_answers import _index_all  # noqa: E402
from test_voice import IDS  # noqa: E402
from test_voice_transcripts import _snapshot  # noqa: E402

from qms_os.auth import service as AS  # noqa: E402
from qms_os.auth.keys import SecretBox, git_work_tree_of, load_key_file  # noqa: E402
from qms_os.channels import voice as VOICE  # noqa: E402
from qms_os.channels import voice_fixtures as VF  # noqa: E402
from qms_os.db import make_engine, make_sessionmaker  # noqa: E402
from qms_os.documents.fixtures import load_documents  # noqa: E402
from qms_os.evidence import local as L  # noqa: E402
from qms_os.fixtures import load  # noqa: E402
from qms_os.models import (  # noqa: E402
    AgentChannelEvent,
    AuditEvent,
    DocumentRevision,
    EvidenceObject,
    User,
    UserCredential,
    VoiceEvent,
    VoiceTranscript,
)
from qms_os.providers.speech import OUTAGE_ENV  # noqa: E402
from qms_os.retrieval import ingest as IG  # noqa: E402
from qms_os.retrieval.adapters import PgFtsAdapter  # noqa: E402
from qms_os.timeutil import utcnow  # noqa: E402

BASE = "/api/v1/simulator"
SAME = ("written_response", "spoken_summary", "citations", "policy_status", "approval_state", "revision_filter",
        "generated_by", "integration_mode")
STORED_WITHIN_S = 60.0
VOICE_TABLES = ("voice_events", "voice_transcripts", "evidence_objects", "audit_events", "agent_channel_events",
                "auth_sessions")


# ---------- the database, the store and the server ----------

class Rig:
    """One database, one evidence store and one key file, shared by every server process of a test."""

    def __init__(self, tmp_path: Path):
        assert git_work_tree_of(tmp_path) is None, (
            "the evidence store refuses a folder inside a Git work tree; run with QMS_TEMP_ROOT outside the "
            "repository (scripts\\env.bat)")
        self.dir = tmp_path
        self.store_dir = L.init_store(tmp_path / "store", "demo")
        self.key_file = write_test_key(tmp_path / "auth.key")
        self.engine = make_engine(URL)
        self.runs = 0
        PG.rebuild_schema(self.engine)
        store = L.LocalContentStore(self.store_dir, qms_mode="demo")
        with make_sessionmaker(self.engine)() as s:
            load(s)
            load_documents(s, store)
            s.flush()
            for rid in s.scalars(select(DocumentRevision.id).order_by(DocumentRevision.id)):
                IG.ingest_revision(s, store, rid)
            _index_all(s, PgFtsAdapter(s))
            people = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
            for who, uid in IDS.items():
                VOICE.enrol(s, uid, people[who])
            s.commit()
            self.uid = {k: u.id for k, u in people.items()}
        self.headers = {who: self._session(self.uid[who]) for who in IDS}

    def _session(self, user_id: int) -> dict[str, str]:
        """A server-side session issued with the server's key (stored in the database, so it outlives a restart)."""
        ctx = AS.AuthContext(box=SecretBox(load_key_file(self.key_file)), now=utcnow)
        with self.session() as s:
            if s.get(UserCredential, user_id) is None:
                s.add(UserCredential(user_id=user_id, status="active", totp_enrolled_at=utcnow()))
            issued = AS.issue_session(s, ctx, s.get(User, user_id), "password_totp", mfa=True)
            s.commit()
        return {"Cookie": f"qms_session={issued.token}", "X-QMS-CSRF": issued.csrf}

    def session(self):
        return make_sessionmaker(self.engine)()

    def env(self, outage: str | None = None) -> dict[str, str]:
        env = SP.child_env(URL, self.key_file)
        env.pop(OUTAGE_ENV, None)
        env[L.EVIDENCE_ENV] = str(self.store_dir)
        if outage is not None:
            env[OUTAGE_ENV] = outage
        return env

    def start(self, outage: str | None = None):
        """A context manager: one server process, with its own log folder; health checked before use."""
        self.runs += 1
        log_dir = self.dir / f"run{self.runs}"
        log_dir.mkdir()
        return _Started(self, SP.running_server(self.env(outage), log_dir))

    def close(self):
        self.engine.dispose()


class _Started:
    def __init__(self, rig: Rig, cm):
        self.rig, self.cm = rig, cm

    def __enter__(self) -> Client:
        server = self.cm.__enter__()
        SP.assert_demo_health(server, SP.wait_for_health(server))
        return Client(server, self.rig)

    def __exit__(self, *exc):
        return self.cm.__exit__(*exc)


def kill(server: SP.Server) -> None:
    """Stop the server abruptly (no graceful shutdown) and wait until the process is gone."""
    server.proc.kill()
    server.proc.wait(timeout=SP.STOP_TIMEOUT_S)


class Client:
    def __init__(self, server: SP.Server, rig: Rig):
        self.server, self.rig = server, rig
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy

    def call(self, method: str, path: str, who: str, body: dict | None = None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.port}{path}", data=data, method=method,
                                     headers={**self.rig.headers[who], "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def send_without_reading(self, path: str, who: str, body: dict) -> http.client.HTTPConnection:
        """Send a request and never read its response: the speaker has not fetched it."""
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"),
                     headers={**self.rig.headers[who], "Content-Type": "application/json"})
        return conn

    def kill(self) -> None:
        kill(self.server)


def voice_body(case_id: str, update_id: str, event_id: str) -> dict:
    case = VF.BY_ID[case_id]
    return {"event_id": event_id, "channel_message_id": update_id, "session_id": "sess-restart",
            "channel_user_id": IDS[case.speaker], "audio_base64": base64.b64encode(VF.recording(case_id)).decode(),
            "audio_mime": "audio/ogg", "duration_ms": case.duration_ms}


def counts(s) -> dict[str, int]:
    return {m.__tablename__: s.scalar(select(func.count()).select_from(m))
            for m in (VoiceEvent, VoiceTranscript, EvidenceObject, AgentChannelEvent, AuditEvent)}


def actions(s, action: str) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))


def stored_file_sha256(rig: Rig, sha: str) -> str:
    return hashlib.sha256(L.LocalContentStore(rig.store_dir, qms_mode="demo").path_of(sha).read_bytes()).hexdigest()


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    r.close()


# ---------- 1 and 2: the two stopping points of ADR 0010 (g) ----------

def test_v11_a_pending_transcript_survives_a_restart_and_confirming_it_answers_as_v1(rig):
    """First stopping point: after the audio is stored and before the transcript is confirmed (V11)."""
    body = voice_body("V1", "910011", "ev-restart-1")
    with rig.start() as c:
        code, receipt = c.call("POST", f"{BASE}/voice", "qa_auditor", body)
        assert code == 200 and receipt["status"] == "awaiting_confirmation", receipt
        assert receipt["transcript"]["status"] == "unverified"
        c.kill()
    with rig.session() as s:
        before = counts(s)
        ev = s.scalar(select(VoiceEvent).where(VoiceEvent.event_id == "ev-restart-1"))
        assert ev is not None, "the client had the receipt, but the voice event was not committed before the stop"
        rows_before = [(t.id, t.version_no, t.status, t.text) for t in s.scalars(
            select(VoiceTranscript).where(VoiceTranscript.voice_event_id == ev.id))]
    assert before["voice_events"] == 1 and before["voice_transcripts"] == 1
    assert rows_before == [(rows_before[0][0], 1, "unverified", VF.BY_ID["V1"].transcript)]
    assert stored_file_sha256(rig, receipt["audio"]["sha256"]) == receipt["audio"]["sha256"]

    with rig.start() as c:
        code, view = c.call("GET", f"{BASE}/voice/events/ev-restart-1", "qa_auditor")      # still pending, labelled
        assert code == 200 and view["status"] == "awaiting_confirmation", view
        assert view["transcript"]["status"] == "unverified"
        assert view["transcript"]["label"] == "Unverified voice transcript"
        assert view["audio"]["sha256"] == receipt["audio"]["sha256"]

        code, again = c.call("POST", f"{BASE}/voice", "qa_auditor", body)                  # the update replayed
        assert code == 200 and again == receipt
        with rig.session() as s:
            assert counts(s) == before                         # no second event, transcript, object or audit event

        code, done = c.call("POST", f"{BASE}/voice/events/ev-restart-1/confirm", "qa_auditor",
                            {"version": 1, "text_sha256": view["transcript"]["text_sha256"],
                             "acknowledged": [it["id"] for it in view["clarification"]["items"]]})
        assert code == 200 and done["status"] == "confirmed", done
        code, answered = c.call("POST", f"{BASE}/voice/events/ev-restart-1/answer", "qa_auditor")
        assert code == 200 and answered["status"] == "answered", answered
        code, typed = c.call("POST", f"{BASE}/chat", "qa_auditor",
                             {"event_id": "typed-restart-1", "session_id": "sess-typed",
                              "text": VF.BY_ID["V1"].transcript})
        assert code == 200, typed
        assert {k: answered["response"][k] for k in SAME} == {k: typed[k] for k in SAME}       # answers as V1
        assert answered["response"]["speech"]["status"] == "synthesised"
    with rig.session() as s:
        assert [t.version_no for t in s.scalars(select(VoiceTranscript).where(
            VoiceTranscript.voice_event_id == ev.id).order_by(VoiceTranscript.version_no))] == [1, 2]
        assert (s.get(VoiceTranscript, rows_before[0][0]).status, s.get(VoiceTranscript, rows_before[0][0]).text) == (
            "unverified", VF.BY_ID["V1"].transcript)                       # version 1 unchanged by the restart


def test_a_stored_response_not_fetched_survives_a_restart_and_the_replay_gives_it_with_no_second_work_item(rig):
    """Second stopping point: after a response is stored and before it is fetched."""
    body = voice_body("V1", "910021", "ev-restart-2")
    path = f"{BASE}/voice/events/ev-restart-2/answer"
    with rig.start() as c:
        code, receipt = c.call("POST", f"{BASE}/voice", "qa_auditor", body)
        assert code == 200, receipt
        code, view = c.call("GET", f"{BASE}/voice/events/ev-restart-2", "qa_auditor")
        code, done = c.call("POST", f"{BASE}/voice/events/ev-restart-2/confirm", "qa_auditor",
                            {"version": 1, "text_sha256": view["transcript"]["text_sha256"],
                             "acknowledged": [it["id"] for it in view["clarification"]["items"]]})
        assert code == 200 and done["status"] == "confirmed", done
        conn = c.send_without_reading(path, "qa_auditor", {})
        deadline = time.monotonic() + STORED_WITHIN_S
        stored = None
        while stored is None and time.monotonic() < deadline:     # wait until the response is committed
            with rig.session() as s:
                stored = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.event_id == "ev-restart-2"))
                if stored is not None:
                    stored_row = (stored.id, stored.response_id, stored.policy_status, stored.request_sha256,
                                  json.dumps(stored.response, sort_keys=True))
            if stored is None:
                time.sleep(0.05)
        assert stored is not None, f"no response stored within {STORED_WITHIN_S:.0f}s\n{c.server.stderr()}"
        c.kill()                                                  # the response was never read by the speaker
        conn.close()
    with rig.session() as s:
        before = counts(s)
        assert len(actions(s, "voice.answer.given")) == 1

    with rig.start() as c:
        code, replayed = c.call("POST", path, "qa_auditor")                   # the request sent again
        assert code == 200 and replayed["status"] == "answered", replayed
        assert json.dumps(replayed["response"], sort_keys=True) == stored_row[4]        # the stored response
        assert replayed["response"]["response_id"] == stored_row[1]
        code, again = c.call("POST", f"{BASE}/voice", "qa_auditor", body)              # the update replayed
        assert code == 200 and again == receipt
        with rig.session() as s:
            assert counts(s) == before                 # no second work item, answer, synthesis or audit event
            row = s.scalar(select(AgentChannelEvent).where(AgentChannelEvent.event_id == "ev-restart-2"))
            assert (row.id, row.response_id, row.policy_status, row.request_sha256,
                    json.dumps(row.response, sort_keys=True)) == stored_row
        code, read = c.call("POST", f"{BASE}/voice/events/ev-restart-2/read-it", "qa_auditor",
                            {"response_id": stored_row[1]})                   # the stored response read aloud
        assert code == 200 and read["status"] == "synthesised", read
        assert read["text"] == replayed["response"]["written_response"]


# ---------- 3: a down recogniser or synthesiser shows a degraded state ----------

def _files(rig: Rig) -> list[str]:
    return sorted(p.name for p in (rig.store_dir / "sha256").rglob("*") if p.is_file())


def _outside_voice(s) -> dict:
    return {k: v for k, v in _snapshot(s).items() if k not in VOICE_TABLES}


def _confirm(c: Client, event_id: str) -> None:
    code, view = c.call("GET", f"{BASE}/voice/events/{event_id}", "qa_auditor")
    assert code == 200, view
    code, done = c.call("POST", f"{BASE}/voice/events/{event_id}/confirm", "qa_auditor",
                        {"version": 1, "text_sha256": view["transcript"]["text_sha256"],
                         "acknowledged": [it["id"] for it in view["clarification"]["items"]]})
    assert code == 200 and done["status"] == "confirmed", done


@pytest.mark.parametrize("outage, asr, tts, effects", [
    ("recognition", "down", "up", ["receiving_refused"]),
    ("synthesis", "up", "down", ["speech_unavailable"]),
    ("recognition,synthesis", "down", "down", ["receiving_refused", "speech_unavailable"]),
])
def test_a_down_recogniser_or_synthesiser_shows_a_degraded_state_after_a_restart(rig, outage, asr, tts, effects):
    pending = voice_body("V2", "910032", "ev-restart-3b")
    with rig.start() as c:                                       # before: up, one answer given, one transcript pending
        code, st = c.call("GET", f"{BASE}/voice/status", "qa_auditor")
        assert code == 200 and (st["state"], st["effects"]) == ("ok", []), st
        code, r = c.call("POST", f"{BASE}/voice", "qa_auditor", voice_body("V1", "910031", "ev-restart-3a"))
        assert code == 200, r
        _confirm(c, "ev-restart-3a")
        code, first = c.call("POST", f"{BASE}/voice/events/ev-restart-3a/answer", "qa_auditor")
        assert code == 200 and first["response"]["speech"]["status"] == "synthesised", first
        code, receipt_pending = c.call("POST", f"{BASE}/voice", "qa_auditor", pending)
        assert code == 200 and receipt_pending["transcript"]["status"] == "unverified", receipt_pending
        c.kill()

    with rig.session() as s:
        before, snap = counts(s), _outside_voice(s)
    files_before = _files(rig)
    with rig.start(outage=outage) as c:                          # restarted with the adapter(s) down
        code, st = c.call("GET", f"{BASE}/voice/status", "qa_auditor")
        assert code == 200, st
        assert (st["state"], st["speech_recognition"]["status"], st["speech_synthesis"]["status"],
                st["effects"]) == ("degraded", asr, tts, effects), st

        code, again = c.call("POST", f"{BASE}/voice", "qa_auditor", pending)          # a stored update: its receipt
        assert code == 200 and again == receipt_pending
        code, replayed = c.call("POST", f"{BASE}/voice/events/ev-restart-3a/answer", "qa_auditor")
        assert code == 200 and replayed == first                                      # a stored response: as it was
        with rig.session() as s:
            assert counts(s) == before

        if asr == "down":                                        # a new message: refused, nothing stored
            code, refused = c.call("POST", f"{BASE}/voice", "qa_auditor", voice_body("V4", "910033", "ev-new"))
            assert code == 503 and refused["reason"] == "recognition_down", refused
            with rig.session() as s:
                assert counts(s) == before
            assert _files(rig) == files_before

        code, read = c.call("POST", f"{BASE}/voice/events/ev-restart-3a/read-it", "qa_auditor",
                            {"response_id": first["response"]["response_id"]})
        assert code == 200, read
        if tts == "down":                                        # the written text, speech unavailable
            assert (read["status"], read["speech"]["reason"]) == ("unavailable", "health_failed"), read
            assert read["text"] == first["response"]["written_response"]
        else:
            assert read["status"] == "synthesised", read

        _confirm(c, "ev-restart-3b")                             # the pending transcript can still be decided
        code, answered = c.call("POST", f"{BASE}/voice/events/ev-restart-3b/answer", "qa_auditor")
        assert code == 200 and answered["status"] == "answered", answered
        assert answered["response"]["speech"]["status"] == ("unavailable" if tts == "down" else "synthesised")
        c.kill()
    with rig.session() as s:
        assert _outside_voice(s) == snap                         # nothing outside the voice records changed

    with rig.start() as c:                                       # up again
        code, st = c.call("GET", f"{BASE}/voice/status", "qa_auditor")
        assert code == 200 and (st["state"], st["effects"]) == ("ok", []), st
