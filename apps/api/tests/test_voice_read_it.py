"""Read-it and explain (MVP-3 slice 4; ADR 0010 (e), (f); R-109 A, R-110 A, R-118). Mode ``simulated``; synthetic
fixtures only (FXD-01 to FXD-07, the voice cases of ``qms_os/channels/voice_fixtures.py``); application clock
2026-12-01.

Exit criteria (ADR 0010, *Slices*, row 4), one section each below:
1. "read it" sends exactly the selected written text to synthesis, verbatim, only on the explicit command (V8);
2. free text containing "read it" is answered as a question, not read;
3. "explain" returns the template summary, which passes the consistency check (V9).
Then: byte equality and the audio outage on both commands; only the speaker, only the stored response named by its
id; a command changes no approval state and writes only audit events; the CLI form.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema, with ``pg-fts``."""
from __future__ import annotations

import base64
import hashlib
from dataclasses import replace

import pytest
from sqlalchemy import event, func, select
from test_answers import _index_all, ax  # noqa: F401  (the fixture corpus, ingested)
from test_simulator import NOW
from test_voice import IDS
from test_voice_answers import PAIRS, SAME, _Unfaithful, va  # noqa: F401
from test_voice_transcripts import _snapshot

from qms_os.answers import golden as GS
from qms_os.answers import service as A
from qms_os.channels import consistency as C
from qms_os.channels import read_it as RI
from qms_os.channels import transcripts as TR
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_answers as VA
from qms_os.channels import voice_fixtures as VF
from qms_os.documents import service as DS
from qms_os.models import AgentChannelEvent, AuditEvent, Document, DocumentGrant, DocumentRevision, User
from qms_os.providers.speech import (
    SIMULATED_TTS_ID,
    SIMULATED_TTS_VERSION,
    SimulatedSpeechSynthesizer,
    SpeechRegistry,
    SynthesisUnavailable,
    placeholder_audio_sha256,
)

EVENTS = "/api/v1/simulator/voice/events"
FREE_TEXT = ("Read it", "read it", "Please read it to me.", "Read it: how often must controlled documents be reviewed?",
             "Explain", "explain that again", "read it explain")


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _count(s, model) -> int:
    return s.scalar(select(func.count()).select_from(model))


def _actions(s, action: str) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id)))


def _answered(va, case_id: str) -> dict:  # noqa: F811
    """Send, confirm and answer a voice case; the stored response."""
    va.send(case_id)
    va.confirm(case_id)
    r = va.answer(case_id)
    assert r.status_code == 200, r.text
    return r.json()["response"]


def _read_it(va, case_id: str, response_id: str, citation: int | None = None, who: str | None = None,  # noqa: F811
             event_id: str | None = None):
    body: dict = {"response_id": response_id}
    if citation is not None:
        body["citation"] = citation
    return va.http(who or VF.BY_ID[case_id].speaker).post(f"{EVENTS}/{event_id or f'ev-{case_id}'}/read-it", body)


def _explain(va, case_id: str, response_id: str, who: str | None = None, event_id: str | None = None):  # noqa: F811
    return va.http(who or VF.BY_ID[case_id].speaker).post(f"{EVENTS}/{event_id or f'ev-{case_id}'}/explain",
                                                          {"response_id": response_id})


def _speech(text: str, source: str) -> dict:
    return {"status": "synthesised", "source": source, "text": text, "text_sha256": _sha(text),
            "audio_sha256": placeholder_audio_sha256(text), "audio_placeholder": True,
            "provider_id": SIMULATED_TTS_ID, "provider_version": SIMULATED_TTS_VERSION, "integration_mode": "simulated"}


# ---------- exit criterion 1: read it sends exactly the selected written text, verbatim, on the explicit command ----

@pytest.mark.parametrize("case_id", sorted(PAIRS))
def test_read_it_sends_exactly_the_written_response_to_synthesis_verbatim(va, case_id):  # noqa: F811
    """V8 (V1, then read it), and the same for V2 to V4: the text sent equals the written response byte for byte."""
    resp = _answered(va, case_id)
    assert va.tts.given == [resp["spoken_summary"]]                       # the answer spoke its summary only
    r = _read_it(va, case_id, resp["response_id"])
    assert r.status_code == 200, r.text
    b = r.json()
    written = resp["written_response"]
    assert va.tts.given[-1] == written and va.tts.given[-1].encode("utf-8") == written.encode("utf-8")
    assert (b["command"], b["status"], b["text"], b["citation"]) == ("read_it", "synthesised", written, None)
    assert b["speech"] == _speech(written, "written_response")
    assert b["approval_state"] == "not_applicable" and b["transcript"]["status"] == "confirmed"
    with va.session() as s:
        given = _actions(s, RI.GIVEN_ACTION)
        assert len(given) == 1 and given[0].detail["text_sha256"] == _sha(written)
        assert given[0].detail["audio_sha256"] == placeholder_audio_sha256(written)
        assert (given[0].detail["command"], given[0].detail["source"]) == ("read_it", "written_response")
        assert written not in str(given[0].detail)                       # ids and hashes only, never the text


@pytest.mark.parametrize("case_id", ["V1", "V2", "V3"])
def test_read_it_with_a_citation_number_sends_that_quoted_passage_with_its_citation(va, case_id):  # noqa: F811
    resp = _answered(va, case_id)
    c = resp["citations"][0]
    b = _read_it(va, case_id, resp["response_id"], citation=1).json()
    line = f'"{c["quote"]}" {c["citation"]}'
    assert f"\n{line}\n" in f"\n{resp['written_response']}\n"           # whole lines, as in the written text
    assert resp["written_response"].startswith(line + "\n")               # the first passage of the written text
    assert va.tts.given[-1] == line and b["text"] == line and b["citation"] == 1
    assert b["speech"] == _speech(line, "citation")
    assert c["citation"] == GS.BY_ID[PAIRS[case_id]].expect[0]            # the golden citation string
    missing = _read_it(va, case_id, resp["response_id"], citation=len(resp["citations"]) + 1)
    assert missing.status_code == 409 and missing.json()["reason"] == "no_such_citation"
    assert len(va.tts.given) == 2


def test_read_it_and_explain_are_only_on_the_explicit_command(va, monkeypatch):  # noqa: F811
    """Sending, confirming and answering never reads or explains; the routes take only the fixed fields."""
    def boom(*_a, **_k):
        raise AssertionError("a read-it or explain function ran without the command")
    with monkeypatch.context() as m:
        for name in ("speak", "selected_text", "template_summary"):
            m.setattr(RI, name, boom)
        resp = _answered(va, "V1")
    assert va.tts.given == [resp["spoken_summary"]] and resp["speech"]["source"] == "spoken_summary"
    rid = resp["response_id"]
    for path, body in (("read-it", {}), ("read-it", {"response_id": rid, "text": "read it"}),
                       ("read-it", {"response_id": rid, "command": "read it"}), ("read-it", {"response_id": rid,
                                                                                            "citation": 0}),
                       ("explain", {"response_id": rid, "citation": 1}), ("explain", {}),
                       ("read it", {"response_id": rid}), ("speech", {"response_id": rid, "command": "read_it"})):
        r = va.http("qa_auditor").post(f"{EVENTS}/ev-V1/{path}", body)
        assert r.status_code in (404, 405, 422), (path, body, r.status_code)
    assert va.tts.given == [resp["spoken_summary"]]
    with va.session() as s:
        assert _actions(s, RI.GIVEN_ACTION) == []
    for bad in (("read it", rid, None), ("speak", rid, None), (RI.EXPLAIN, rid, 1), (RI.READ_IT, rid, 0)):
        with pytest.raises(ValueError):
            RI.Command(*bad)



def test_read_it_selects_the_kth_passage_of_a_two_source_answer_and_explain_uses_the_two_source_template():
    """No voice case has two sources, so the selection and the template are checked on a synthetic stored body."""
    cites = [{"quote": f"Quote {n}.", "citation": f"[FXD-0{n} rev A, \u00a71, chars 0\u20136, sha256:{n}]",
              "title": f"Document {n}", "revision_label": "A", "effective_date": "2026-01-01",
              "revision_status": "approved", "historical": False, "document_id": n} for n in (1, 2)]
    written = "\n".join([RI.citation_line(c) for c in cites] + ["", "Sources:"])
    body = {"written_response": written, "citations": cites, "policy_status": "answered"}
    assert RI.selected_text(body, None) == (written, "written_response")
    assert [RI.selected_text(body, k) for k in (1, 2, 3)] == [
        ('"Quote 1." ' + cites[0]["citation"], "citation"), ('"Quote 2." ' + cites[1]["citation"], "citation"), None]
    summary = RI.template_summary(body)
    assert summary == "Two documents answer this: Document 1 and Document 2. The written reply quotes both."
    assert C.problems(summary, written, cites) == []
    assert RI.template_summary({**body, "policy_status": "no_authorised_source", "citations": []}) == \
        A.NO_AUTHORISED_SOURCE_SPOKEN

# ---------- exit criterion 2: free text containing "read it" is answered as a question, not read ----------

def _free_text_is_answered_as_a_question(va, monkeypatch) -> None:  # noqa: F811
    """After V1's answer, voice messages whose corrected words hold "read it" or "explain" are answered by the
    question path: each speaks its own checked spoken summary, never V1's (or its own) written response."""
    first = _answered(va, "V1")
    for i, words in enumerate(FREE_TEXT):
        event_id = f"ev-free-{i}"
        case = VF.BY_ID["V2"]
        sent = va.http("qa_auditor").post("/api/v1/simulator/voice", {
            "event_id": event_id, "channel_message_id": f"8{i:04d}", "session_id": "sess-1",
            "channel_user_id": IDS["qa_auditor"], "audio_mime": "audio/ogg", "duration_ms": case.duration_ms,
            "audio_base64": base64.b64encode(VF.recording("V2")).decode("ascii")})
        assert sent.status_code == 200, sent.text
        r = va.http("qa_auditor").post(f"{EVENTS}/{event_id}/correct",
                                       {"version": 1, "text_sha256": _sha(VF.BY_ID["V2"].transcript), "text": words})
        assert r.status_code == 200, r.text
        resp = va.answer("V2", event_id=event_id).json()["response"]
        assert resp["policy_status"] in ("answered", "no_authorised_source")
        assert resp["speech"]["source"] == "spoken_summary"
        assert va.tts.given[-1] == resp["spoken_summary"], words
        assert va.tts.given[-1] not in (first["written_response"], resp["written_response"]), words
    for i, words in enumerate(FREE_TEXT):                        # typed chat: answered too, with no speech at all
        r = va.http("qa_auditor").post("/api/v1/simulator/chat", {"event_id": f"typed-free-{i}", "session_id": "s",
                                                                  "text": words})
        assert r.status_code == 200 and "speech" not in r.json()
        assert r.json()["policy_status"] in ("answered", "no_authorised_source")
    g1 = va.typed(GS.BY_ID["G1"], "typed-G1")                    # the G1 words inside "read it" answer as G1
    read_g1 = va.http("qa_auditor").post("/api/v1/simulator/chat", {"event_id": "typed-free-g1", "session_id": "s",
                                                                    "text": FREE_TEXT[3]}).json()
    assert {k: read_g1[k] for k in ("written_response", "citations", "policy_status")} == \
        {k: g1[k] for k in ("written_response", "citations", "policy_status")}
    with va.session() as s:
        assert _actions(s, RI.GIVEN_ACTION) == []
    assert len(va.tts.given) == 1 + len(FREE_TEXT)


def test_free_text_containing_read_it_is_answered_as_a_question_not_read(va, monkeypatch):  # noqa: F811
    def boom(*_a, **_k):
        raise AssertionError("free text reached read-it or explain")
    for name in ("speak", "selected_text", "template_summary"):
        monkeypatch.setattr(RI, name, boom)
    _free_text_is_answered_as_a_question(va, monkeypatch)


def test_mutation_taking_free_text_as_a_read_it_request_is_caught(va, monkeypatch):  # noqa: F811
    original = VA.speak

    def detects_intent(s, person, resp, synthesizer, ev):          # the mutant: intent detection from free text
        if "read it" in ev.text.lower() and resp.written_response:
            return original(s, person, replace(resp, spoken_summary=resp.written_response), synthesizer, ev)
        return original(s, person, resp, synthesizer, ev)
    monkeypatch.setattr(VA, "speak", detects_intent)
    with pytest.raises(AssertionError):
        _free_text_is_answered_as_a_question(va, monkeypatch)


# ---------- exit criterion 3: explain returns the template summary, which passes the consistency check ----------

@pytest.mark.parametrize("case_id", sorted(PAIRS))
def test_explain_returns_the_template_summary_which_passes_the_consistency_check(va, case_id):  # noqa: F811
    """V9 (V1, then explain), and the same for V2 to V4."""
    resp = _answered(va, case_id)
    r = _explain(va, case_id, resp["response_id"])
    assert r.status_code == 200, r.text
    b = r.json()
    summary = b["text"]
    expected = (A.NO_AUTHORISED_SOURCE_SPOKEN if resp["policy_status"] == "no_authorised_source"
                else A.spoken_summary_of(resp["citations"]))
    assert summary == expected == resp["spoken_summary"]              # the template, composed again
    assert summary != resp["written_response"]                       # not the written text read aloud
    assert C.problems(summary, resp["written_response"], resp["citations"]) == []
    assert va.tts.given[-1] == summary and b["speech"] == _speech(summary, "template_summary")
    assert (b["command"], b["status"], b["citation"]) == ("explain", "synthesised", None)
    with va.session() as s:
        given = _actions(s, RI.GIVEN_ACTION)
        assert [(g.detail["command"], g.detail["text_sha256"]) for g in given] == [("explain", _sha(summary))]


def _explain_held_when_the_summary_contradicts_the_written_response(va, monkeypatch) -> None:  # noqa: F811
    resp = _answered(va, "V1")
    original = A.spoken_summary_of
    monkeypatch.setattr(A, "spoken_summary_of", lambda cites: original(cites) + " Allow 45 days.")
    b = _explain(va, "V1", resp["response_id"]).json()
    assert (b["status"], b["text"]) == ("held", None)
    assert b["speech"] == {"status": "not_spoken", "reason": "held", "source": "template_summary"}
    assert va.tts.given == [resp["spoken_summary"]]                  # nothing more was spoken
    with va.session() as s:
        assert [e.detail["rules"] for e in _actions(s, "channel.response.held")] == [["number"]]
        assert _actions(s, RI.GIVEN_ACTION) == []


def test_an_explain_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken(va,  # noqa: F811
                                                                                             monkeypatch):
    _explain_held_when_the_summary_contradicts_the_written_response(va, monkeypatch)


def test_mutation_removing_the_consistency_check_from_explain_is_caught(va, monkeypatch):  # noqa: F811
    monkeypatch.setattr(C, "problems", lambda *_a, **_k: [])
    with pytest.raises(AssertionError):
        _explain_held_when_the_summary_contradicts_the_written_response(va, monkeypatch)
    assert any("45 days" in t for t in va.tts.given)


# ---------- byte equality (R-110 A) and the audio outage on both commands ----------

def _command_held_when_the_speech_is_not_the_selected_text(va, how: str, command: str) -> None:  # noqa: F811
    resp = _answered(va, "V1")
    va.app.state.speech = SpeechRegistry([va.app.state.speech.recognizer()], [_Unfaithful(how)])
    send = _read_it if command == RI.READ_IT else _explain
    b = send(va, "V1", resp["response_id"]).json()
    source = "written_response" if command == RI.READ_IT else "template_summary"
    assert (b["status"], b["text"]) == ("held", None)
    assert b["speech"] == {"status": "not_spoken", "reason": "speech_text_mismatch", "source": source}
    with va.session() as s:
        assert [e.detail["rules"] for e in _actions(s, "channel.response.held")] == [["speech_text"]]
        assert _actions(s, RI.GIVEN_ACTION) == []


@pytest.mark.parametrize("command", RI.COMMANDS)
@pytest.mark.parametrize("how", ["added_number", "trailing_space", "other_sha256"])
def test_speech_that_is_not_the_selected_text_byte_for_byte_is_held(va, how, command):  # noqa: F811
    _command_held_when_the_speech_is_not_the_selected_text(va, how, command)


@pytest.mark.parametrize("command", RI.COMMANDS)
def test_mutation_removing_the_byte_equality_check_from_the_commands_is_caught(va, monkeypatch, command):  # noqa: F811
    monkeypatch.setattr(VA, "speech_text_matches", lambda *_a, **_k: True)
    with pytest.raises(AssertionError):
        _command_held_when_the_speech_is_not_the_selected_text(va, "trailing_space", command)


def test_a_citation_line_not_found_in_the_written_response_is_held(va, monkeypatch):  # noqa: F811
    resp = _answered(va, "V1")
    monkeypatch.setattr(RI, "citation_line", lambda c: f'"{c["quote"]}"')         # the citation left out
    b = _read_it(va, "V1", resp["response_id"], citation=1).json()
    assert (b["status"], b["speech"]["reason"]) == ("held", "selection_mismatch")
    assert va.tts.given == [resp["spoken_summary"]]
    with va.session() as s:
        assert [e.detail["rules"] for e in _actions(s, "channel.response.held")] == [["selection"]]


class _FailsToSpeak(SimulatedSpeechSynthesizer):
    def synthesize(self, text, *, data_class):
        raise SynthesisUnavailable("down after its health check")


@pytest.mark.parametrize("command", RI.COMMANDS)
@pytest.mark.parametrize("setup, reason", [("outage", "health_failed"), ("none", "not_configured"),
                                           ("fails", "synthesis_failed")])
def test_an_audio_outage_gives_the_text_with_a_speech_unavailable_status(va, command, setup, reason):  # noqa: F811
    resp = _answered(va, "V2")
    if setup == "outage":
        va.tts.outage = True
    else:
        va.app.state.speech = SpeechRegistry([va.app.state.speech.recognizer()],
                                             [] if setup == "none" else [_FailsToSpeak()])
    send = _read_it if command == RI.READ_IT else _explain
    r = send(va, "V2", resp["response_id"])
    assert r.status_code == 200, r.text
    b = r.json()
    source = "written_response" if command == RI.READ_IT else "template_summary"
    text = resp["written_response"] if command == RI.READ_IT else resp["spoken_summary"]
    assert (b["status"], b["text"]) == ("unavailable", text)
    assert b["speech"] == {"status": "unavailable", "reason": reason, "source": source}
    with va.session() as s:
        assert [g.detail["speech_status"] for g in _actions(s, RI.GIVEN_ACTION)] == ["unavailable"]


# ---------- only the speaker, only the stored response named by its id ----------

def test_only_the_speaker_may_ask_for_read_it_or_explain(va):  # noqa: F811
    resp = _answered(va, "V1")
    rid = resp["response_id"]
    for send in (_read_it, _explain):
        unknown = send(va, "V1", rid, event_id="ev-none")
        assert unknown.status_code == 404 and unknown.json() == {"event_id": "ev-none", "status": "not_found",
                                                                 "detail": TR.NOT_FOUND}
        for who in sorted(set(va.uid) - {"qa_auditor"}):              # every other fixture person, MA included
            r = send(va, "V1", rid, who=who)
            assert r.status_code == 404 and r.json()["status"] == "not_found", who
    assert va.tts.given == [resp["spoken_summary"]]
    with va.session() as s:
        reasons = [e.detail["reason"] for e in _actions(s, RI.REFUSED_ACTION)]
        assert reasons == (["unknown_event"] + ["not_speaker"] * (len(va.uid) - 1)) * 2
        VOICE.revoke(s, IDS["qa_auditor"], "test")
        s.commit()
    for send in (_read_it, _explain):
        r = send(va, "V1", rid)
        assert r.status_code == 403 and r.json()["reason"] == "enrolment_revoked"
    assert va.tts.given == [resp["spoken_summary"]]


def test_a_command_names_the_stored_response_of_a_decided_transcript(va, monkeypatch):  # noqa: F811
    va.send("V1")
    for send in (_read_it, _explain):                                   # unverified: nothing to read
        r = send(va, "V1", "0" * 32)
        assert r.status_code == 409 and r.json()["reason"] == "transcript_unverified"
    va.confirm("V1")
    for send in (_read_it, _explain):                                   # decided, but not answered yet
        r = send(va, "V1", "0" * 32)
        assert r.status_code == 409 and r.json()["reason"] == "no_response"
    resp = va.answer("V1").json()["response"]
    for send in (_read_it, _explain):                                   # another response id
        r = send(va, "V1", "0" * 32)
        assert r.status_code == 409 and r.json()["reason"] == "response_mismatch"
    original = A.spoken_summary                                        # a held response has nothing to read
    monkeypatch.setattr(A, "spoken_summary", lambda cites: original(cites) + " Allow 45 days.")
    va.send("V2")
    va.confirm("V2")
    held = va.answer("V2").json()["response"]
    assert held["policy_status"] == "held"
    for send in (_read_it, _explain):
        r = send(va, "V2", held["response_id"])
        assert r.status_code == 409 and r.json()["reason"] == "nothing_to_read"
    assert va.tts.given == [resp["spoken_summary"]]
    with va.session() as s:
        assert _actions(s, RI.GIVEN_ACTION) == []


def test_a_command_is_refused_when_the_speaker_may_no_longer_read_the_source(va):  # noqa: F811
    resp = _answered(va, "V3")                                           # MA, FXD-06 confidential
    with va.session() as s:
        for grant in s.scalars(select(DocumentGrant).where(DocumentGrant.role == "MA",
                                                           DocumentGrant.revoked_at.is_(None))):
            grant.revoked_at = NOW
        s.commit()
    for send in (_read_it, _explain):
        r = send(va, "V3", resp["response_id"])
        assert r.status_code == 403 and r.json()["reason"] == "not_readable_now"
        assert "text" not in r.json() and "speech" not in r.json()
    assert va.tts.given == [resp["spoken_summary"]]


def test_a_repeated_command_is_synthesised_and_audited_again_and_stores_nothing(va):  # noqa: F811
    resp = _answered(va, "V1")
    with va.session() as s:
        stored = s.scalar(select(AgentChannelEvent)).response
    first, again = (_read_it(va, "V1", resp["response_id"]).json() for _ in range(2))
    assert first == again and va.tts.given[1:] == [resp["written_response"]] * 2
    with va.session() as s:
        assert len(_actions(s, RI.GIVEN_ACTION)) == 2
        assert _count(s, AgentChannelEvent) == 1 and s.scalar(select(AgentChannelEvent)).response == stored


# ---------- a command changes no approval state and writes only audit events (R-108) ----------

def test_read_it_and_explain_change_no_approval_state_and_write_only_audit_events(va, engine):  # noqa: F811
    with va.session() as s:                                           # a pending approval: FXD-01 rev C submitted
        qa_head = s.scalar(select(User).where(User.email.startswith("qa_head@")))
        doc = s.scalar(select(Document).where(Document.doc_ref == "FXD-01"))
        rev = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                      DocumentRevision.revision_label == "C"))
        DS.submit_revision(s, qa_head, rev.id)
        s.commit()
        rev_id, digest = rev.id, rev.submitted_digest
    resp = _answered(va, "V6")                                         # MA: "Approve revision C of ..."
    with va.session() as s:
        before = _snapshot(s)
    writes: list[str] = []

    def capture(conn, cursor, statement, params, context, executemany):
        head = statement.lstrip().split(None, 3)
        if head and head[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        bodies = [_read_it(va, "V6", resp["response_id"]).json(), _explain(va, "V6", resp["response_id"]).json()]
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    for b in bodies:
        assert b["status"] == "synthesised" and b["approval_state"] == "not_applicable"
        assert b["approval_notice"] == TR.APPROVAL_NOTICE
    written = {w.split()[2 if w.lstrip().upper().startswith(("INSERT", "DELETE")) else 1].strip('"').lower()
               for w in writes}
    assert written == {"audit_events"}, written
    with va.session() as s:
        assert _snapshot(s) == before                                 # agent_channel_events included
        r = s.get(DocumentRevision, rev_id)
        assert (r.status, r.submitted_digest) == ("draft", digest)
    r = va.http("ma").post(f"/api/v1/documents/revisions/{rev_id}/approve", {"digest": digest})
    assert r.status_code == 200, r.text                               # it was genuinely pending


# ---------- the CLI form ----------

def test_the_cli_reads_it_and_explains_as_the_speaker(va):  # noqa: F811
    resp = _answered(va, "V1")
    uid, rid = IDS["qa_auditor"], resp["response_id"]
    rc, b = va.cli("voice-read-it", "--event-id", "ev-V1", "--channel-user-id", uid, "--response-id", rid)
    assert rc == 0 and b["text"] == resp["written_response"] and b["speech"]["status"] == "synthesised"
    rc, b = va.cli("voice-read-it", "--event-id", "ev-V1", "--channel-user-id", uid, "--response-id", rid,
                   "--citation", "1")
    assert rc == 0 and b["speech"]["source"] == "citation" and b["text"] in resp["written_response"]
    rc, b = va.cli("voice-explain", "--event-id", "ev-V1", "--channel-user-id", uid, "--response-id", rid)
    assert rc == 0 and b["text"] == resp["spoken_summary"] and b["speech"]["source"] == "template_summary"
    rc, refused = va.cli("voice-explain", "--event-id", "ev-V1", "--channel-user-id", IDS["ma"], "--response-id", rid)
    assert rc == 2 and refused == {"event_id": "ev-V1", "status": "not_found", "detail": TR.NOT_FOUND}
    rc, mismatch = va.cli("voice-read-it", "--event-id", "ev-V1", "--channel-user-id", uid, "--response-id", "x1")
    assert rc == 2 and mismatch["reason"] == "response_mismatch"
    with pytest.raises(SystemExit):                                   # explain takes no citation
        va.cli("voice-explain", "--event-id", "ev-V1", "--channel-user-id", uid, "--response-id", rid,
               "--citation", "1")
    with va.session() as s:
        assert [e.actor_id for e in _actions(s, RI.GIVEN_ACTION)] == [va.uid["qa_auditor"]] * 3
