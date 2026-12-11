"""python -m qms_os.channels chat  (the chat simulator's CLI; mode ``simulated``; synthetic fixtures only; R-90, R-100)

  chat --person-email E [--agent-id N] [--event-id ID] [--session-id ID] [--historical [--as-of YYYY-MM-DD]] TEXT
      send one InboundAgentEvent (channel "simulator") and print the DualPayloadAgentResponse as JSON (ASCII)

The principal is named by the operator on the host, as for the other local commands (``python -m qms_os.evidence``),
never read from TEXT: the person by e-mail address, optionally the agent enrolled for that person. The command refuses
operational mode (QMS_MODE must be demo or test). It needs QMS_DATABASE_URL; QMS_EVIDENCE_DIR is used when set, so
quotes are re-checked against the originals. Audit events have actor kind "operator" and channel "cli". Without
--event-id a new id is generated, so sending the same id again replays the stored response.

Exit codes: 0 answered or no authorised source; 2 refused (or a bad request); 3 held.

The simulated voice channel (MVP-3 slice 1; ADR 0010 (a); R-104 B, R-115), as the operator on the host:

  voice-enrol --channel-user-id N --person-email E      enrol a numeric channel user id for a person
  voice-revoke --channel-user-id N --reason TEXT        revoke that enrolment
  voice --fixture V1 [--channel-user-id N] [--display-name NAME] [--event-id ID] [--update-id ID]
        [--session-id ID]
      send the synthetic recording of a voice case (V1 to V6) as one voice message and print the receipt as JSON
      (ASCII). Only the generated fixtures can be sent: no audio file is read. The sender is the channel user id; the
      display name is passed on and never used. Needs QMS_EVIDENCE_DIR. Exit codes: 0 receipt; 2 refused or a bad
      request.

The speaker's transcript decisions (MVP-3 slice 2; ADR 0010 (d); R-108 A, R-116), named by the channel user id the
event came from (only the speaker; anyone else gets the answer for an unknown event):

  voice-show --event-id ID --channel-user-id N                  print the transcript view (labels, clarification)
  voice-confirm --event-id ID --channel-user-id N --version V --text-sha256 H [--ack c1 ...]
  voice-correct --event-id ID --channel-user-id N --version V --text-sha256 H TEXT
      Exit codes: 0 done (or the same request again); 2 refused, not found or a bad request.

The answer to a decided transcript (MVP-3 slice 3; ADR 0010 (a), (b), (f); R-106 B, R-110 A, R-117), as its speaker:

  voice-answer --event-id ID --channel-user-id N
      print the answer (the same path as chat) with the simulated synthesiser's speech block, as JSON (ASCII).
      Exit codes: 0 answered or no authorised source (also the same request again); 2 refused, not found, unverified
      or a bad request; 3 held.

The explicit commands on that answer (MVP-3 slice 4; ADR 0010 (e), (f); R-109 A, R-110 A, R-118), as its speaker,
naming the response id the answer printed:

  voice-read-it --event-id ID --channel-user-id N --response-id R [--citation K]
      send the written response (or its K-th quoted passage with its citation) to the simulated synthesiser verbatim
  voice-explain --event-id ID --channel-user-id N --response-id R
      send the template summary, after the consistency check
      Print the result as JSON (ASCII). Exit codes: 0 synthesised or speech unavailable; 2 refused, not found or a bad
      request; 3 held.

The Telegram adapter in mode test (MVP-3 slice 6; ADR 0010 (a); R-104 B, R-121) has its own channel, telegram-test:
every voice-enrol, voice-revoke, voice-show, voice-confirm, voice-correct, voice-answer, voice-read-it and
voice-explain command takes --channel telegram-test to act on its enrolments and on the voice messages it received
(default: simulator-voice, the simulated voice channel). The adapter itself is not started from here: it runs only
against a local fake Bot API (qms_os/channels/telegram_test.py).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Callable
from datetime import date

from sqlalchemy import func, select

from ..answers import service as A
from ..db import make_engine, make_sessionmaker, prepare_schema
from ..evidence.contract import StoreRefused
from ..evidence.local import EVIDENCE_ENV, LocalContentStore
from ..models import User
from ..policy import Mode, load_context
from ..providers.speech import default_speech_registry
from ..services.common import ServiceError
from ..timeutil import utcnow
from . import read_it as RI
from . import transcripts as TR
from . import voice as VOICE
from . import voice_answers as VA
from . import voice_fixtures as VF
from .contract import CHANNEL_SIMULATOR, DualPayloadAgentResponse, InboundAgentEvent, PrincipalRef
from .simulator import EventInProgress, handle, refuse
from .telegram_test import CHANNEL_TELEGRAM_TEST

EXIT = {"answered": 0, "no_authorised_source": 0, "refused": 2, "held": 3}
VOICE_CHANNELS = (VOICE.CHANNEL_VOICE_SIMULATOR, CHANNEL_TELEGRAM_TEST)


def _channel_option(p: argparse.ArgumentParser) -> None:
    p.add_argument("--channel", choices=VOICE_CHANNELS, default=VOICE.CHANNEL_VOICE_SIMULATOR)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m qms_os.channels")
    sub = ap.add_subparsers(dest="cmd", required=True)
    chat = sub.add_parser("chat", help="send one simulated chat message and print the response")
    chat.add_argument("text")
    chat.add_argument("--person-email", required=True)
    chat.add_argument("--agent-id", type=int)
    chat.add_argument("--event-id")
    chat.add_argument("--session-id", default="cli")
    chat.add_argument("--historical", action="store_true")
    chat.add_argument("--as-of", type=date.fromisoformat)
    enrol = sub.add_parser("voice-enrol", help="enrol a numeric channel user id for a person (simulated channel)")
    enrol.add_argument("--channel-user-id", required=True)
    enrol.add_argument("--person-email", required=True)
    _channel_option(enrol)
    rev = sub.add_parser("voice-revoke", help="revoke a channel user id's enrolment (simulated channel)")
    rev.add_argument("--channel-user-id", required=True)
    rev.add_argument("--reason", required=True)
    _channel_option(rev)
    voice = sub.add_parser("voice", help="send a synthetic voice fixture and print the receipt")
    voice.add_argument("--fixture", required=True, choices=sorted(VF.BY_ID))
    voice.add_argument("--channel-user-id")
    voice.add_argument("--display-name")
    voice.add_argument("--event-id")
    voice.add_argument("--update-id")
    voice.add_argument("--session-id", default="cli")
    for name, helptext in (("voice-show", "print a voice transcript as its speaker sees it"),
                           ("voice-confirm", "confirm a voice transcript as its speaker"),
                           ("voice-correct", "correct a voice transcript as its speaker"),
                           ("voice-answer", "answer a confirmed or corrected voice transcript as its speaker")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--event-id", required=True)
        p.add_argument("--channel-user-id", required=True)
        _channel_option(p)
        if name not in ("voice-show", "voice-answer"):
            p.add_argument("--version", type=int, required=True)
            p.add_argument("--text-sha256", required=True)
        if name == "voice-confirm":
            p.add_argument("--ack", nargs="*", default=[])
        if name == "voice-correct":
            p.add_argument("text")
    for name, helptext in (("voice-read-it", "read the answer's written text aloud (simulated), as its speaker"),
                           ("voice-explain", "speak the answer's template summary (simulated), as its speaker")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--event-id", required=True)
        p.add_argument("--channel-user-id", required=True)
        p.add_argument("--response-id", required=True)
        _channel_option(p)
        if name == "voice-read-it":
            p.add_argument("--citation", type=int)
    return ap


def _voice(s, args, store, today: Callable[[], date]) -> tuple[int, dict | None]:
    if args.cmd == "voice-enrol":
        person = s.scalar(select(User).where(func.lower(User.email) == args.person_email.strip().lower()))
        if person is None:
            raise ValueError("no person with that e-mail address")
        row = VOICE.enrol(s, args.channel_user_id, person, channel=args.channel)
        return 0, {"enrolment_id": row.id, "channel": row.channel, "channel_user_id": row.channel_user_id,
                   "person_id": row.person_id}
    if args.cmd == "voice-revoke":
        row = VOICE.revoke(s, args.channel_user_id, args.reason, channel=args.channel)
        return 0, {"enrolment_id": row.id, "revoked": True}
    if args.cmd == "voice-answer":
        out = VA.answer(s, args.event_id, TR.Speaker(channel_user_id=args.channel_user_id), A.default_adapter(s),
                        on=today(), store=store, synthesizer=default_speech_registry(Mode.TEST).synthesizer(),
                        channel=args.channel)
        return (EXIT[out.body["status"]] if out.status_code == 200 else 2), out.body
    if args.cmd in ("voice-read-it", "voice-explain"):
        cmd = (RI.Command(RI.READ_IT, args.response_id, args.citation) if args.cmd == "voice-read-it"
               else RI.Command(RI.EXPLAIN, args.response_id))
        out = RI.speak(s, args.event_id, TR.Speaker(channel_user_id=args.channel_user_id), cmd,
                       synthesizer=default_speech_registry(Mode.TEST).synthesizer(), channel=args.channel)
        if out.status_code != 200:
            return 2, out.body
        return (3 if out.body["status"] == "held" else 0), out.body
    if args.cmd in ("voice-show", "voice-confirm", "voice-correct"):
        who = TR.Speaker(channel_user_id=args.channel_user_id)
        if args.cmd == "voice-show":
            out = TR.view(s, args.event_id, who, args.channel)
        elif args.cmd == "voice-confirm":
            out = TR.confirm(s, args.event_id, who, version=args.version, text_sha256_shown=args.text_sha256,
                             acknowledged=args.ack, channel=args.channel)
        else:
            out = TR.correct(s, args.event_id, who, version=args.version, text_sha256_shown=args.text_sha256,
                             text=args.text, channel=args.channel)
        return (0 if out.status_code == 200 else 2), out.body
    case = VF.BY_ID[args.fixture]
    event_id = args.event_id or f"cli-voice-{uuid.uuid4().hex}"
    msg = VOICE.InboundVoiceMessage(
        event_id=event_id, channel_message_id=args.update_id or event_id, session_id=args.session_id,
        channel_user_id=args.channel_user_id, received_at=utcnow(), audio=VF.recording(case.case_id),
        audio_mime="audio/ogg", duration_ms=case.duration_ms, display_name=args.display_name)
    receipt = VOICE.receive(s, msg, store, default_speech_registry(Mode.TEST).recognizer())
    return (2 if receipt["status"] == "refused" else 0), receipt


def main(argv: list[str] | None = None, env=None, today: Callable[[], date] = date.today,
         out=None, engine=None) -> int:
    """``today`` and ``engine`` are for tests (the application clock; an engine already open on the database)."""
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    args = _parser().parse_args(argv)
    try:
        mode = load_context(env=env).mode
        if mode is Mode.OPERATIONAL:
            print("refused: the chat simulator runs in demo or test mode only (synthetic fixtures)", file=sys.stderr)
            return 2
        folder = env.get(EVIDENCE_ENV, "").strip()
        store = LocalContentStore(folder, qms_mode=mode.value) if folder else None
        own = engine is None
        engine = make_engine(env.get("QMS_DATABASE_URL") or None) if own else engine
        prepare_schema(engine)
        try:
            with make_sessionmaker(engine)() as s:
                s.info.update(actor_kind="operator", channel="cli")
                if args.cmd != "chat":
                    rc, body = _voice(s, args, store, today)
                    s.commit()
                    print(json.dumps(body, ensure_ascii=True, sort_keys=True), file=out)
                    return rc
                event_id = args.event_id or f"cli-{uuid.uuid4().hex}"
                person = s.scalar(select(User).where(func.lower(User.email) == args.person_email.strip().lower()))
                event = InboundAgentEvent(
                    event_id=event_id, channel=CHANNEL_SIMULATOR, channel_message_id=event_id,
                    session_id=args.session_id,
                    principal_ref=PrincipalRef(person.id if person else 0, args.agent_id),
                    received_at=utcnow(), text=args.text, historical=args.historical, as_of=args.as_of)
                resp: DualPayloadAgentResponse = (handle(s, event, A.default_adapter(s), on=today(), store=store)
                                                  if person is not None else
                                                  refuse(s, event, "unknown_principal", None))
                s.commit()
        finally:
            if own:
                engine.dispose()
    except (ValueError, EventInProgress, StoreRefused, ServiceError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(resp.body(), ensure_ascii=True, sort_keys=True), file=out)
    return EXIT[resp.policy_status]


if __name__ == "__main__":
    raise SystemExit(main())
