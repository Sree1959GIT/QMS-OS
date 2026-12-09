"""python -m qms_os.channels chat  (the chat simulator's CLI; mode ``simulated``; synthetic fixtures only; R-90, R-100)

  chat --person-email E [--agent-id N] [--event-id ID] [--session-id ID] [--historical [--as-of YYYY-MM-DD]] TEXT
      send one InboundAgentEvent (channel "simulator") and print the DualPayloadAgentResponse as JSON (ASCII)

The principal is named by the operator on the host, as for the other local commands (``python -m qms_os.evidence``),
never read from TEXT: the person by e-mail address, optionally the agent enrolled for that person. The command refuses
operational mode (QMS_MODE must be demo or test). It needs QMS_DATABASE_URL; QMS_EVIDENCE_DIR is used when set, so
quotes are re-checked against the originals. Audit events have actor kind "operator" and channel "cli". Without
--event-id a new id is generated, so sending the same id again replays the stored response.

Exit codes: 0 answered or no authorised source; 2 refused (or a bad request); 3 held.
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
from ..timeutil import utcnow
from .contract import CHANNEL_SIMULATOR, DualPayloadAgentResponse, InboundAgentEvent, PrincipalRef
from .simulator import EventInProgress, handle, refuse

EXIT = {"answered": 0, "no_authorised_source": 0, "refused": 2, "held": 3}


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
    return ap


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
        event_id = args.event_id or f"cli-{uuid.uuid4().hex}"
        folder = env.get(EVIDENCE_ENV, "").strip()
        store = LocalContentStore(folder, qms_mode=mode.value) if folder else None
        own = engine is None
        engine = make_engine(env.get("QMS_DATABASE_URL") or None) if own else engine
        prepare_schema(engine)
        try:
            with make_sessionmaker(engine)() as s:
                s.info.update(actor_kind="operator", channel="cli")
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
    except (ValueError, EventInProgress, StoreRefused) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(resp.body(), ensure_ascii=True, sort_keys=True), file=out)
    return EXIT[resp.policy_status]


if __name__ == "__main__":
    raise SystemExit(main())
