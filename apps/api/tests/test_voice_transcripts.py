"""Transcript confirmation, correction and provenance (MVP-3 slice 2; ADR 0010 (d); R-108 A, R-116). Mode
``simulated``; synthetic voice fixtures only (``qms_os/channels/voice_fixtures.py``).

Exit criteria (ADR 0010, *Slices*, row 2), one section each below:
1. nothing is answered from an ``unverified`` transcript;
2. a correction is a new immutable version linked to the audio hash and the corrector;
3. only the speaker may confirm or correct;
4. ambiguous numbers, dates, names and approval words produce a clarification request;
5. a spoken "approve" changes no approval state (tested against a pending revision approval);
6. every transcript view carries the unverified label until confirmed.

On PostgreSQL (``tests/test_postgres.py``) the same tests run against the migrated schema."""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest
from sqlalchemy import event, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_voice import IDS, _actions, _count, vx  # noqa: F401  (vx is a fixture)

from qms_os.answers import service as ANSWERS
from qms_os.channels import clarify as CL
from qms_os.channels import simulator as SIM
from qms_os.channels import transcripts as TR
from qms_os.channels import voice as VOICE
from qms_os.channels import voice_fixtures as VF
from qms_os.documents import service as DS
from qms_os.documents.fixtures import load_documents
from qms_os.models import AgentChannelEvent, AuditEvent, Document, DocumentRevision, User, VoiceEvent, VoiceTranscript

EVENTS = "/api/v1/simulator/voice/events"
UNVERIFIED = "Unverified voice transcript"
V5_SAID = "Is the audit report issued within fifteen working days?"


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _send(vx, case_id="V1", who=None, event_id=None, update_id=None) -> dict:  # noqa: F811
    case = VF.BY_ID[case_id]
    who = who or case.speaker
    r = vx.post(who, vx.body(case_id, who=who, event_id=event_id or f"ev-{case_id}",
                             update_id=update_id or f"9{case_id[1:]:0>4}"))
    assert r.status_code == 200, r.text
    return r.json()


def _http(vx, who):  # noqa: F811
    from conftest import _As
    from fastapi.testclient import TestClient

    from qms_os.auth.testing import TestIdentityProvider
    return _As(TestClient(vx.app), {TestIdentityProvider.header: str(vx.uid[who])})


def _view(vx, who, event_id):  # noqa: F811
    return _http(vx, who).get(f"{EVENTS}/{event_id}")


def _confirm(vx, who, event_id, version=1, sha=None, ack=None, text_=None):  # noqa: F811
    sha = sha or _sha(text_ if text_ is not None else _current_text(vx, event_id))
    return _http(vx, who).post(f"{EVENTS}/{event_id}/confirm",
                               {"version": version, "text_sha256": sha, "acknowledged": ack or []})


def _correct(vx, who, event_id, new_text, version=1, sha=None):  # noqa: F811
    sha = sha or _sha(_current_text(vx, event_id))
    return _http(vx, who).post(f"{EVENTS}/{event_id}/correct",
                               {"version": version, "text_sha256": sha, "text": new_text})


def _current_text(vx, event_id) -> str:  # noqa: F811
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent).where(VoiceEvent.event_id == event_id))
        return TR.versions(s, ev)[0].text


def _item_ids(view: dict) -> list[str]:
    return [it["id"] for it in view["clarification"]["items"]]


def _rows(s, event_id: str) -> list[dict]:
    ev = s.scalar(select(VoiceEvent).where(VoiceEvent.event_id == event_id))
    return [{c.key: getattr(t, c.key) for c in inspect(VoiceTranscript).mapper.column_attrs}
            for t in TR.versions(s, ev)]


# ---------- exit criterion 1: nothing is answered from an unverified transcript ----------

@pytest.fixture
def no_answers(monkeypatch):
    """Any call into the answer path fails the test."""
    calls: list[str] = []

    def boom(name):
        def f(*a, **k):
            calls.append(name)
            raise AssertionError(f"{name} was called from the voice flow")
        return f
    monkeypatch.setattr(SIM, "handle", boom("simulator.handle"))
    monkeypatch.setattr(ANSWERS, "answer", boom("answers.answer"), raising=False)
    return calls


@pytest.mark.parametrize("case_id", sorted(VF.BY_ID))
def test_nothing_is_answered_from_an_unverified_transcript(vx, no_answers, case_id):  # noqa: F811
    case = VF.BY_ID[case_id]
    receipt = _send(vx, case_id)
    assert "written_response" not in receipt and "spoken_summary" not in receipt
    view = _view(vx, case.speaker, receipt["event_id"])
    assert view.status_code == 200 and view.json()["status"] == "awaiting_confirmation"
    if view.json()["clarification"]["required"]:                     # a confirmation without the answers is refused
        assert _confirm(vx, case.speaker, receipt["event_id"]).status_code == 409
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent))
        with pytest.raises(TR.TranscriptUnverified):
            TR.text_for_answer(s, ev)
        assert _count(s, AgentChannelEvent) == 0
        assert not [e for e in s.scalars(select(AuditEvent)) if e.action.startswith(("answer", "simulator"))]
    assert no_answers == []


def _answerable_rules_hold(fn, vx) -> None:  # noqa: F811
    """What ``text_for_answer`` must do; run against the real function and a mutant below."""
    _send(vx, "V5")
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent))
        with pytest.raises(TR.TranscriptUnverified):
            fn(s, ev)
    assert _correct(vx, "qa_auditor", "ev-V5", V5_SAID).status_code == 200
    with vx.session() as s:
        assert fn(s, s.scalar(select(VoiceEvent))) == (2, V5_SAID)      # the speaker's words, not the recognised ones


def test_the_text_an_answer_may_use_is_only_the_speakers_confirmed_or_corrected_version(vx):  # noqa: F811
    _answerable_rules_hold(TR.text_for_answer, vx)
    _send(vx, "V1")
    assert _confirm(vx, "qa_auditor", "ev-V1").status_code == 200
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent).where(VoiceEvent.event_id == "ev-V1"))
        assert TR.text_for_answer(s, ev) == (2, VF.BY_ID["V1"].transcript)


def test_a_mutant_that_answers_the_latest_transcript_whatever_its_status_is_caught(vx):  # noqa: F811
    def mutant(s, ev):
        rows = TR.versions(s, ev)
        return rows[-1].version_no, rows[-1].text
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        _answerable_rules_hold(mutant, vx)


# ---------- exit criterion 2: a correction is a new immutable version linked to the audio hash and the corrector ----

def test_a_correction_is_a_new_immutable_version_linked_to_the_audio_hash_and_the_corrector(vx):  # noqa: F811
    receipt = _send(vx, "V5")
    with vx.session() as s:
        before = _rows(s, "ev-V5")
    r = _correct(vx, "qa_auditor", "ev-V5", "  Is the audit report issued within   fifteen working days? ")
    assert r.status_code == 200, r.text
    with vx.session() as s:
        rows = _rows(s, "ev-V5")
        assert rows[0] == before[0]                                    # the original is unchanged, column by column
        v1, v2 = rows
        assert (v2["version_no"], v2["previous_id"], v2["status"], v2["text"]) == (2, v1["id"], "corrected", V5_SAID)
        assert v2["audio_sha256"] == v1["audio_sha256"] == receipt["audio"]["sha256"] == VF.recording_sha256("V5")
        assert v2["decided_by_id"] == vx.uid["qa_auditor"] and v2["decided_at"] is not None
        assert (v2["provider_id"], v2["provider_version"], v2["confidences"]) == (
            TR.CORRECTION_PROVIDER_ID, TR.CORRECTION_PROVIDER_VERSION, [])
        assert v1["text"] == VF.BY_ID["V5"].transcript and v1["status"] == "unverified"
        audit = _actions(s, "voice.transcript.corrected")
        assert len(audit) == 1 and audit[0].actor_id == vx.uid["qa_auditor"]
        assert audit[0].detail["previous_text_sha256"] == _sha(v1["text"])
        assert audit[0].detail["text_sha256"] == _sha(V5_SAID)
        assert V5_SAID not in str(audit[0].detail) and "fifty" not in str(audit[0].detail)
    body = r.json()
    assert body["status"] == "corrected"
    assert [(h["version"], h["status"], h["text"]) for h in body["history"]] == [
        (1, "unverified", VF.BY_ID["V5"].transcript), (2, "corrected", V5_SAID)]
    for sql in ("update voice_transcripts set text = 'x'", "delete from voice_transcripts",
                "update voice_transcripts set status = 'confirmed' where version_no = 1"):
        with vx.session() as s, pytest.raises(DBAPIError, match=r"R-115"):
            s.execute(text(sql))
            s.flush()


def test_a_second_version_of_the_same_number_cannot_be_written(vx):  # noqa: F811
    _send(vx, "V1")
    assert _confirm(vx, "qa_auditor", "ev-V1").status_code == 200
    with vx.session() as s:
        ev = s.scalar(select(VoiceEvent))
        v1 = TR.versions(s, ev)[0]
        s.add(VoiceTranscript(voice_event_id=ev.id, version_no=2, previous_id=v1.id, audio_sha256=v1.audio_sha256,
                              provider_id="x", provider_version="1", integration_mode="simulated",
                              data_class="confidential", text="other", confidences=[], status="corrected",
                              decided_by_id=ev.person_id, decided_at=v1.created_at))
        with pytest.raises(IntegrityError):
            s.flush()


def test_a_transcript_is_decided_once_and_the_same_request_again_writes_nothing(vx):  # noqa: F811
    _send(vx, "V1")
    first = _confirm(vx, "qa_auditor", "ev-V1")
    with vx.session() as s:
        audits = _count(s, AuditEvent)
    again = _confirm(vx, "qa_auditor", "ev-V1")
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == {**first.json(), "replayed": True}
    with vx.session() as s:
        assert _count(s, AuditEvent) == audits and _count(s, VoiceTranscript) == 2
    other = _correct(vx, "qa_auditor", "ev-V1", "How often are controlled documents reviewed?")
    assert other.status_code == 409 and other.json()["reason"] == "already_decided"
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 2
        assert [e.detail["reason"] for e in _actions(s, "voice.transcript.refused")] == ["already_decided"]


@pytest.mark.parametrize("what", ["version", "text_sha256"])
def test_a_decision_on_another_version_or_text_than_the_one_shown_is_refused(vx, what):  # noqa: F811
    _send(vx, "V1")
    r = (_confirm(vx, "qa_auditor", "ev-V1", version=2) if what == "version"
         else _confirm(vx, "qa_auditor", "ev-V1", sha=_sha("How often must documents be reviewed?")))
    assert r.status_code == 409 and r.json()["reason"] == "transcript_mismatch"
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 1


@pytest.mark.parametrize("bad,message", [("", "1 to 500"), ("x" * 501, "1 to 500"), ("a\u0000b", "control"),
                                         (VF.BY_ID["V1"].transcript, "confirm it instead")])
def test_a_correction_must_be_new_plain_text_of_at_most_500_characters(vx, bad, message):  # noqa: F811
    _send(vx, "V1")
    r = _correct(vx, "qa_auditor", "ev-V1", bad)
    assert r.status_code == 422 and message in r.text
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 1


def test_the_cli_shows_corrects_and_confirms_as_the_channel_user_id(vx):  # noqa: F811
    _send(vx, "V5")
    _send(vx, "V1")
    rc, shown = vx.cli("voice-show", "--event-id", "ev-V5", "--channel-user-id", IDS["qa_auditor"])
    assert rc == 0 and shown["transcript"]["label"] == UNVERIFIED
    rc, corrected = vx.cli("voice-correct", "--event-id", "ev-V5", "--channel-user-id", IDS["qa_auditor"],
                           "--version", "1", "--text-sha256", shown["transcript"]["text_sha256"], V5_SAID)
    assert rc == 0 and corrected["status"] == "corrected" and corrected["transcript"]["text"] == V5_SAID
    rc, refused = vx.cli("voice-confirm", "--event-id", "ev-V1", "--channel-user-id", IDS["ma"], "--version", "1",
                         "--text-sha256", _sha(VF.BY_ID["V1"].transcript))
    assert rc == 2 and refused == {"event_id": "ev-V1", "status": "not_found", "detail": TR.NOT_FOUND}
    rc, confirmed = vx.cli("voice-confirm", "--event-id", "ev-V1", "--channel-user-id", IDS["qa_auditor"],
                           "--version", "1", "--text-sha256", _sha(VF.BY_ID["V1"].transcript))
    assert rc == 0 and confirmed["status"] == "confirmed"
    with vx.session() as s:
        decided = [e.actor_id for e in _actions(s, "voice.transcript.corrected")
                   + _actions(s, "voice.transcript.confirmed")]
        assert decided == [vx.uid["qa_auditor"]] * 2


# ---------- exit criterion 3: only the speaker may confirm or correct ----------

def test_only_the_speaker_may_view_confirm_or_correct(vx):  # noqa: F811
    _send(vx, "V1")
    unknown = _view(vx, "qa_auditor", "ev-none")
    assert unknown.status_code == 404
    others = sorted(k for k in vx.uid if k != "qa_auditor")
    assert {"ma", "md", "qa_head"} <= set(others) and len(others) >= 10  # MA, top management, the auditor's head
    for who in others:
        for r in (_view(vx, who, "ev-V1"), _confirm(vx, who, "ev-V1"),
                  _correct(vx, who, "ev-V1", "How often are controlled documents reviewed?")):
            assert r.status_code == 404 and r.json() == {**unknown.json(), "event_id": "ev-V1"}, (who, r.text)
            assert "How often" not in r.text
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 1
        reasons = [e.detail["reason"] for e in _actions(s, "voice.transcript.refused")]
        assert reasons == ["unknown_event"] + ["not_speaker"] * (3 * len(others))
        assert not _actions(s, "voice.transcript.confirmed") and not _actions(s, "voice.transcript.corrected")
    assert _confirm(vx, "qa_auditor", "ev-V1").status_code == 200


def test_after_the_enrolment_is_revoked_the_speaker_can_no_longer_decide(vx):  # noqa: F811
    _send(vx, "V1")
    with vx.session() as s:
        VOICE.revoke(s, IDS["qa_auditor"], "synthetic")
        s.commit()
    for r in (_view(vx, "qa_auditor", "ev-V1"), _confirm(vx, "qa_auditor", "ev-V1")):
        assert r.status_code == 403 and r.json()["reason"] == "enrolment_revoked"
        assert "How often" not in r.text
    with vx.session() as s:                         # a new id for the same person does not reopen the old event
        VOICE.enrol(s, "700099", s.get(User, vx.uid["qa_auditor"]))
        s.commit()
    rc, out = vx.cli("voice-confirm", "--event-id", "ev-V1", "--channel-user-id", "700099", "--version", "1",
                     "--text-sha256", _sha(VF.BY_ID["V1"].transcript))
    assert rc == 2 and out["reason"] == "enrolment_revoked"
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 1


# ---------- exit criterion 4: ambiguous numbers, dates, names and approval words produce a clarification request ----

@pytest.mark.parametrize("said,expected", [
    ("How often must controlled documents be reviewed?", []),
    ("Within how many working days is the audit report issued?", []),
    ("Is the audit report issued within 15 working days?", [("number", "15")]),
    ("Is it reviewed every twenty-four months?", [("number", "twenty-four")]),
    ("Was it the third revision?", [("number", "third")]),
    ("Was the audit on 2026-03-01 or on Friday?", [("date", "2026-03-01"), ("date", "Friday")]),
    ("Is the review due tomorrow or in March?", [("date", "tomorrow"), ("date", "March")]),
    ("Is the reserve 40,000 euros or 5 %?", [("number", "40,000"), ("amount", "euros"), ("number", "5"),
                                             ("amount", "%")]),
    ("What is the Project Alder contingency reserve?", [("name", "Project Alder")]),
    ("Approve revision C of the document control procedure", [("approval", "Approve"), ("name", "C")]),
    ("Please sign off and release it.", [("approval", "sign"), ("approval", "release")]),
    ("Who approved it? Reviews are yearly.", [("approval", "approved")]),
])
def test_the_clarification_rules_find_numbers_dates_amounts_names_and_approval_words(said, expected):
    assert [(it.kinds[0], it.text) for it in CL.items(said)] == expected


def test_a_word_heard_with_low_confidence_is_asked_about():
    case = VF.BY_ID["V5"]
    confidences = [{"word": w, "confidence": c} for w, c in case.words]
    found = CL.items(case.transcript, confidences)
    assert [(it.kinds, it.text) for it in found] == [(("number", "low_confidence"), "fifty")]
    assert found[0].question() == 'Did you say the number "fifty"?'
    assert [it.kinds for it in CL.items("Is the report issued within weeks?", [
        {"word": w, "confidence": 0.5 if w == "weeks?" else 0.97}
        for w in "Is the report issued within weeks?".split()])] == [("low_confidence",)]


@pytest.mark.parametrize("case_id,kinds", [("V1", []), ("V2", []), ("V3", [["name"]]), ("V4", [["name"]]),
                                           ("V5", [["number", "low_confidence"]]), ("V6", [["approval"], ["name"]])])
def test_each_voice_case_gets_its_clarification_request_with_the_receipt_and_the_view(vx, case_id, kinds):  # noqa
    receipt = _send(vx, case_id)
    view = _view(vx, VF.BY_ID[case_id].speaker, receipt["event_id"]).json()
    assert receipt["clarification"] == view["clarification"]
    assert [it["kinds"] for it in view["clarification"]["items"]] == kinds
    assert view["clarification"]["required"] is bool(kinds) and view["clarification"]["rules"] == "clarify/1"


def test_confirmation_needs_every_clarification_item_acknowledged_and_nothing_else(vx):  # noqa: F811
    receipt = _send(vx, "V5")
    ids = _item_ids(receipt)
    assert ids == ["c1"]
    for ack in ([], ["c2"], ["c1", "c2"], ["c1", "c1"]):
        r = _confirm(vx, "qa_auditor", "ev-V5", ack=ack)
        assert r.status_code == 409 and r.json()["reason"] == "clarification_required", ack
        assert r.json()["view"]["clarification"]["items"][0]["question"] == 'Did you say the number "fifty"?'
    with vx.session() as s:
        assert _count(s, VoiceTranscript) == 1
        assert [e.detail["reason"] for e in _actions(s, "voice.transcript.refused")] == ["clarification_required"] * 4
    r = _confirm(vx, "qa_auditor", "ev-V5", ack=ids)                   # the speaker confirms "fifty" was said
    assert r.status_code == 200 and r.json()["status"] == "confirmed" and r.json()["clarification"] is None
    with vx.session() as s:
        assert _actions(s, "voice.transcript.confirmed")[0].detail["clarification_items"] == 1


# ---------- exit criterion 5: a spoken "approve" changes no approval state ----------

VOICE_TABLES = {"voice_events", "voice_transcripts", "voice_channel_enrolments", "evidence_objects", "audit_events"}


def _snapshot(s) -> dict[str, list]:
    """Every row of every table outside the voice channel, its evidence originals and the audit log."""
    out = {}
    for name in sorted(inspect(s.get_bind()).get_table_names()):
        if name in VOICE_TABLES or name == "alembic_version":
            continue
        out[name] = sorted((tuple(r) for r in s.execute(text(f'select * from "{name}"'))), key=repr)
    return out


def test_a_spoken_approve_changes_no_approval_state(vx, engine):  # noqa: F811
    with vx.session() as s:                                           # a pending approval: FXD-01 rev C submitted
        load_documents(s, vx.store)
        qa_head = s.scalar(select(User).where(User.email.startswith("qa_head@")))
        doc = s.scalar(select(Document).where(Document.doc_ref == "FXD-01"))
        rev = s.scalar(select(DocumentRevision).where(DocumentRevision.document_id == doc.id,
                                                      DocumentRevision.revision_label == "C"))
        DS.submit_revision(s, qa_head, rev.id)
        s.commit()
        rev_id, digest = rev.id, rev.submitted_digest
        assert DS.is_qualified_approver(s, s.get(User, vx.uid["ma"]), doc)     # MA could approve it on the screen
        before = _snapshot(s)
        audits_before = _count(s, AuditEvent)

    writes: list[str] = []

    def capture(conn, cursor, statement, params, context, executemany):
        head = statement.lstrip().split(None, 3)
        if head and head[0].upper() in ("INSERT", "UPDATE", "DELETE"):
            writes.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        receipt = _send(vx, "V6")                                         # MA: "Approve revision C of ..."
        assert receipt["approval_notice"] == TR.APPROVAL_NOTICE
        assert receipt["clarification"]["items"][0]["kinds"] == ["approval"]
        assert "cannot approve, release or sign" in receipt["clarification"]["items"][0]["question"]
        confirmed = _confirm(vx, "ma", "ev-V6", ack=_item_ids(receipt))
        assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"
        assert confirmed.json()["approval_notice"] == TR.APPROVAL_NOTICE
        second = _send(vx, "V6", event_id="ev-V6b", update_id="99996")    # and a corrected "approve" too
        corrected = _correct(vx, "ma", "ev-V6b", "Approve and release revision C of the document control "
                                                   "procedure now, signed MA")
        assert corrected.status_code == 200 and second["status"] == "awaiting_confirmation"
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    written = {w.split()[2 if w.lstrip().upper().startswith(("INSERT", "DELETE")) else 1].strip('"').lower()
               for w in writes}
    assert written <= {"voice_events", "voice_transcripts", "evidence_objects", "audit_events"}, written
    with vx.session() as s:
        assert _snapshot(s) == before                                     # no approval, revision or workflow change
        r = s.get(DocumentRevision, rev_id)
        assert (r.status, r.submitted_digest) == ("draft", digest)
        added = list(s.scalars(select(AuditEvent).where(AuditEvent.id > audits_before)))
        assert added and all(e.action.startswith(("voice.", "evidence.")) for e in added), [e.action for e in added]
    # the approval was genuinely pending: the approval route, with its own checks, still works afterwards
    r = _http(vx, "ma").post(f"/api/v1/documents/revisions/{rev_id}/approve", {"digest": digest})
    assert r.status_code == 200, r.text


APPROVAL_MODULES = ("qms_os.documents", "qms_os.workflow.service", "qms_os.workflow.cases", "qms_os.workflow.proposals",
                    "qms_os.workflow.graph", "qms_os.workflow.validator", "qms_os.skills", "qms_os.services",
                    "qms_os.auth", "qms_os.api", "qms_os.rules")
ALLOWED = ("qms_os.services.common",)            # the audit log and the error classes


def _imports(tree: ast.AST) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = {0: "", 1: "qms_os.channels", 2: "qms_os"}[node.level]
            mod = ".".join(p for p in (base, node.module or "") if p)
            imported |= {mod} | {f"{mod}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
    return imported


def test_the_voice_modules_import_no_approval_service():
    """No voice module can reach an approval, release or signature: none imports the documents, workflow, skills,
    auth, API or business services (only the audit log and error classes of ``services.common``)."""
    root = Path(VOICE.__file__).parent
    for name in ("voice.py", "transcripts.py", "clarify.py", "voice_fixtures.py", "voice_answers.py", "read_it.py",
                 "voice_status.py", "telegram_test.py"):
        imported = _imports(ast.parse((root / name).read_text(encoding="utf-8")))
        bad = {m for m in imported if any(m == a or m.startswith(a + ".") for a in APPROVAL_MODULES)
               and not any(m == a or m.startswith(a + ".") for a in ALLOWED)}
        assert not bad, (name, bad)
    # the guard itself sees such an import (a relative one, as the modules write them)
    probe = ast.parse("from ..documents import service as DS\nfrom ..workflow.digest import dumps\n")
    assert {"qms_os.documents.service", "qms_os.workflow.digest.dumps"} <= _imports(probe)


# ---------- exit criterion 6: every transcript view carries the unverified label until confirmed ----------

def _unverified_versions(obj) -> list[dict]:
    found = []
    if isinstance(obj, dict):
        if obj.get("status") == "unverified" and "text" in obj:
            found.append(obj)
        for v in obj.values():
            found += _unverified_versions(v)
    elif isinstance(obj, list):
        for v in obj:
            found += _unverified_versions(v)
    return found


def test_every_transcript_view_carries_the_unverified_label_until_confirmed(vx):  # noqa: F811
    receipt = _send(vx, "V5")
    views = {"receipt": receipt,
             "receipt replayed": vx.post("qa_auditor", vx.body("V5", event_id="ev-V5", update_id="90005")).json(),
             "view": _view(vx, "qa_auditor", "ev-V5").json(),
             "refusal: clarification": _confirm(vx, "qa_auditor", "ev-V5").json(),
             "refusal: mismatch": _confirm(vx, "qa_auditor", "ev-V5", version=3, ack=["c1"]).json(),
             "cli show": vx.cli("voice-show", "--event-id", "ev-V5", "--channel-user-id", IDS["qa_auditor"])[1]}
    for name, body in views.items():
        shown = _unverified_versions(body)
        assert shown, name
        assert all(v["label"] == UNVERIFIED for v in shown), name
        current = body.get("transcript") or body["view"]["transcript"]
        assert (current["status"], current["label"]) == ("unverified", UNVERIFIED), name
    confirmed = _confirm(vx, "qa_auditor", "ev-V5", ack=["c1"]).json()
    assert confirmed["transcript"]["label"] == "Voice transcript confirmed by the speaker"
    assert confirmed["history"][0]["label"] == UNVERIFIED                  # version 1 keeps its label
    assert all(v["label"] == UNVERIFIED for v in _unverified_versions(confirmed))
    later = _view(vx, "qa_auditor", "ev-V5").json()
    assert later["transcript"]["status"] == "confirmed" and later["history"][0]["label"] == UNVERIFIED
