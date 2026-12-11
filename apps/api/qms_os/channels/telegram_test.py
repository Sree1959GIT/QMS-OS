"""The Telegram adapter in mode ``test``, against a local fake Bot API only (MVP-3 slice 6; ADR 0010 (a), (j); R-104 B,
R-114 A, R-121). It never talks to Telegram: no bot, no token, no network beyond ``127.0.0.1``. Synthetic updates
only; the voice recordings are the synthetic voice fixtures and the recogniser is ``simulated``.

1. **Transport.** Long polling of the fake Bot API at ``http://127.0.0.1:<port>`` (``getUpdates``, ``getFile``, a file
   download and ``sendMessage``), over ``http.client`` so no proxy setting or other environment variable is read. Any
   other base URL is refused before anything connects, and every connection's peer address is checked to be
   ``127.0.0.1`` before a request is sent (``check_peer``). The paths carry no token (``/test-bot/<method>``); the
   adapter has no token, reads none and sends no ``Authorization`` header.
2. **Who.** Direct messages only (a private chat whose id is the sender's id), from a numeric Telegram user id
   enrolled for an active person on channel ``telegram-test`` (``voice_channel_enrolments``, enrolled by the operator
   on the host, R-115). The display name, user name and language are never read. A bot, a group, an unknown id, a
   revoked enrolment or an inactive person is refused before anything is downloaded, audited ``telegram.update.refused``
   with a reason code and the update id, and nothing is sent back to that chat.
3. **Mapping in.** A text message becomes an ``InboundAgentEvent`` (event id ``tg-<update id>``, the update id as the
   channel message id, session id ``tg-chat-<chat id>``, the enrolled person as principal) and is answered by
   ``simulator.handle``, the chat simulator's own path (R-90, R-91, R-100). A voice message becomes an
   ``InboundVoiceMessage`` with the same ids (the original downloaded from the fake, at most 1 MiB) and goes to
   ``voice.receive`` (R-115): its transcript is ``unverified`` and nothing is answered until the speaker confirms or
   corrects it (R-108 A, R-116); a voice answer's ``InboundAgentEvent`` is built only then (``voice_answers.py``).
4. **Mapping back.** The written response (``answered``, ``no_authorised_source``), or a fixed notice (``held``;
   a refused voice original; recognition unavailable; a message type not handled), or the unverified transcript with
   its label, the clarification questions and the approval notice (a voice receipt), as plain-text ``sendMessage``
   calls in parts of at most 4,096 characters, split at line ends without losing a character. A ``refused``
   response sends nothing. No speech is sent: the synthesiser is ``simulated`` and produces no audio (R-106 B).
5. **Update ids are idempotent.** The database work of one update is committed before anything is sent, and the
   update is acknowledged (the next ``getUpdates`` offset) only after its replies were sent. An update delivered
   again (an unacknowledged one after a restart, or a repeat) is replayed by the idempotency records of the chat
   simulator and the voice channel: the stored response or receipt is sent again and no second work item is made.
   Nothing is retried: a failed call stops the poll, and the update stays unacknowledged.
6. **Never an approval.** A Telegram message is answered as a question or received as a voice message; no import here
   reaches a documents, workflow, skills, auth, API or business service (the import guard in the tests).
"""
from __future__ import annotations

import http.client
import json
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..answers import service as A
from ..evidence.contract import AUDIO_MAX_BYTES, AUDIO_TYPES, EvidenceStore
from ..models import AgentChannelEvent, User, VoiceEvent
from ..providers.speech import SpeechRecognizer
from ..services.common import log
from . import voice as VOICE
from .contract import MAX_TEXT, MAX_VOICE_MS, InboundAgentEvent, PrincipalRef
from .simulator import handle

ADAPTER_MODE = "test"                         # CLAUDE.md: simulated | test | live; this adapter is never live
CHANNEL_TELEGRAM_TEST = "telegram-test"
LOOPBACK = "127.0.0.1"
# The only base URL accepted: matched as a whole string, no URL parser involved.
BASE_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?")
API_PREFIX = "/test-bot"                      # the fake Bot API's paths; no token in any of them
MAX_MESSAGE = 4096                            # characters per sendMessage (the limit Telegram states; not verified)
MAX_BATCH = 100
MAX_RESPONSE_BYTES = 1024 * 1024              # a getUpdates or getFile answer
TIMEOUT_S = 10.0
MAX_UPDATE_ID = 2 ** 53
TELEGRAM_USER_ID = re.compile(r"[1-9][0-9]{0,19}")
FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
FILE_PATH = re.compile(r"(?:[A-Za-z0-9_-]{1,64}/){0,3}[A-Za-z0-9_-]{1,64}(?:\.[A-Za-z0-9]{1,8})?")
REFUSED_ACTION = "telegram.update.refused"

# what an enrolled sender is told when nothing else can be sent (never sent to anyone else)
HELD_NOTICE = ("The answer was held by the consistency check, so nothing was released. Please ask again in other "
               "words.")
TEXT_NOT_ACCEPTED = f"This message was not accepted: a text message must be 1 to {MAX_TEXT} characters."
AUDIO_NOT_ACCEPTED = "This voice message was not accepted; nothing was stored."
RECOGNITION_UNAVAILABLE = ("Speech recognition is unavailable, so this voice message was not stored. Please send it "
                           "again later.")
NOT_HANDLED = "Only text and voice messages that you send yourself are handled here."


class NotLoopback(ValueError):
    """A base URL or a connection that is not ``127.0.0.1``: refused before any request is sent."""


class BotApiError(RuntimeError):
    """The fake Bot API answered something the adapter does not accept; the poll stops, nothing is acknowledged."""


def loopback_port(base_url: str) -> int:
    """The port of ``http://127.0.0.1:<port>``; anything else (another host or address, ``localhost``, IPv6, HTTPS,
    user information, a path, a query) is refused."""
    found = BASE_URL.fullmatch(base_url) if isinstance(base_url, str) else None
    if found is None or int(found.group(1)) > 65535:
        raise NotLoopback(f"the test adapter talks to http://{LOOPBACK}:<port> only")
    return int(found.group(1))


def check_peer(sock: socket.socket) -> None:
    """Every connection is to 127.0.0.1: checked on the connected socket, before a request is sent."""
    peer = sock.getpeername()
    if not (isinstance(peer, tuple) and peer and peer[0] == LOOPBACK):
        raise NotLoopback(f"connected to {peer!r}, not {LOOPBACK}")


class FakeBotApi:
    """The HTTP client for the local fake Bot API. One connection per call, no redirects followed, no proxy."""

    def __init__(self, base_url: str):
        self.port = loopback_port(base_url)

    def _send(self, method: str, path: str, body: bytes | None, limit: int) -> bytes:
        """The body of a 200 answer, read up to ``limit + 1`` bytes (so a caller can tell it was too long)."""
        conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=TIMEOUT_S)
        try:
            conn.connect()
            assert conn.sock is not None
            check_peer(conn.sock)
            headers = {"Content-Type": "application/json"} if body is not None else {}
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            data = r.read(limit + 1)
        finally:
            conn.close()
        if r.status != 200:
            raise BotApiError(f"{path}: HTTP {r.status}")
        return data

    def call(self, name: str, params: dict) -> Any:
        data = self._send("POST", f"{API_PREFIX}/{name}", json.dumps(params).encode("utf-8"), MAX_RESPONSE_BYTES)
        if len(data) > MAX_RESPONSE_BYTES:
            raise BotApiError(f"{name}: more than {MAX_RESPONSE_BYTES} bytes")
        try:
            body = json.loads(data)
        except ValueError:
            raise BotApiError(f"{name}: not JSON") from None
        if not isinstance(body, dict) or body.get("ok") is not True or "result" not in body:
            raise BotApiError(f"{name}: not ok")
        return body["result"]

    def download(self, file_path: str) -> bytes | None:
        """The file's bytes, or ``None`` when it is larger than a voice original may be (R-115)."""
        if not FILE_PATH.fullmatch(file_path) or ".." in file_path:
            raise BotApiError("getFile: file_path refused")
        data = self._send("GET", f"{API_PREFIX}/file/{file_path}", None, AUDIO_MAX_BYTES)
        return None if len(data) > AUDIO_MAX_BYTES else data


def split_for_telegram(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    """Parts of at most ``limit`` characters whose concatenation is ``text`` exactly: each part ends at the last line
    end that fits (kept in that part), or at the limit when a line is longer."""
    parts: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit) + 1
        cut = cut if cut > 0 else limit
        parts.append(rest[:cut])
        rest = rest[cut:]
    if rest or not parts:
        parts.append(rest)
    return parts


def receipt_text(receipt: dict) -> str:
    """The voice receipt as the speaker reads it in the chat: the label, the transcript, the clarification questions
    and the approval notice; nothing is answered yet."""
    t = receipt["transcript"]
    lines = [f"{t['label']} (not yet confirmed by you):", f"“{t['text']}”"]
    items = receipt["clarification"]["items"]
    if items:
        lines += ["", "Please check before confirming:"] + [f"- {it['question']}" for it in items]
    lines += ["", "Nothing is answered until you confirm or correct this transcript. Voice reference: "
              f"{receipt['event_id']}."]
    if receipt.get("approval_notice"):
        lines += ["", receipt["approval_notice"]]
    return "\n".join(lines)


@dataclass
class Outcome:
    update_id: int
    # answered | no_authorised_source | held (text); awaiting_confirmation (voice); refused; unavailable (voice)
    status: str
    kind: str | None = None                       # text | voice; None when refused before the content was read
    reason: str | None = None                     # the refusal's reason code
    event_id: str | None = None
    chat_id: int | None = None
    replies: list[str] = field(default_factory=list)

    def body(self, sent: int) -> dict:
        return {"update_id": self.update_id, "event_id": self.event_id, "kind": self.kind, "status": self.status,
                "reason": self.reason, "messages_sent": sent, "channel": CHANNEL_TELEGRAM_TEST,
                "integration_mode": ADAPTER_MODE}


def _int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class TelegramTestAdapter:
    """Construct with the fake Bot API's base URL only; there is no token parameter. ``poll_once`` fetches one batch
    of updates and handles each in its own transaction."""
    channel = CHANNEL_TELEGRAM_TEST
    integration_mode = ADAPTER_MODE

    def __init__(self, base_url: str):
        self.api = FakeBotApi(base_url)
        self.offset: int | None = None

    def poll_once(self, maker: sessionmaker, *, store: EvidenceStore | None, recognizer: SpeechRecognizer | None,
                  today: Callable[[], date]) -> list[dict]:
        params: dict[str, Any] = {"timeout": 0, "limit": MAX_BATCH, "allowed_updates": ["message"]}
        if self.offset is not None:
            params["offset"] = self.offset
        updates = self.api.call("getUpdates", params)
        if not isinstance(updates, list) or len(updates) > MAX_BATCH or not all(
                isinstance(u, dict) and _int(u.get("update_id")) and 0 <= u["update_id"] < MAX_UPDATE_ID
                for u in updates):
            raise BotApiError("getUpdates: not a list of updates with update ids")
        results = []
        for update in updates:
            with maker() as s:
                s.info["channel"] = CHANNEL_TELEGRAM_TEST
                out = self.handle_update(s, update, store=store, recognizer=recognizer, on=today())
                s.commit()                                  # the work is committed before anything is sent (R-120)
            sent = 0
            for reply in out.replies:
                for part in split_for_telegram(reply):
                    self.api.call("sendMessage", {"chat_id": out.chat_id, "text": part})
                    sent += 1
            self.offset = update["update_id"] + 1           # acknowledged only once its replies were sent
            results.append(out.body(sent))
        return results

    # ---------- one update ----------

    def _refuse(self, s: Session, out: Outcome, reason: str, reply: str | None = None) -> Outcome:
        log(s, None, REFUSED_ACTION, "telegram_update", None, reason=reason, update_id=out.update_id,
            channel=CHANNEL_TELEGRAM_TEST)
        out.status, out.reason = "refused", reason
        if reply is not None:                               # only ever to an enrolled sender's own chat
            out.replies.append(reply)
        return out

    def handle_update(self, s: Session, update: dict, *, store: EvidenceStore | None,
                      recognizer: SpeechRecognizer | None, on: date) -> Outcome:
        out = Outcome(update_id=update["update_id"], status="refused")
        msg = update.get("message")
        if not isinstance(msg, dict):
            return self._refuse(s, out, "unsupported_update")
        sender, chat = msg.get("from"), msg.get("chat")
        if not (isinstance(sender, dict) and _int(sender.get("id"))
                and TELEGRAM_USER_ID.fullmatch(str(sender["id"]))):
            return self._refuse(s, out, "no_sender")
        if sender.get("is_bot") is not False:
            return self._refuse(s, out, "bot_sender")
        if not (isinstance(chat, dict) and chat.get("type") == "private" and _int(chat.get("id"))
                and chat["id"] == sender["id"] and "sender_chat" not in msg):
            return self._refuse(s, out, "not_private")
        user_id = str(sender["id"])
        enrolment = VOICE.active_enrolment(s, user_id, CHANNEL_TELEGRAM_TEST)
        person = s.get(User, enrolment.person_id) if enrolment is not None else None
        if enrolment is None or person is None:
            return self._refuse(s, out, "not_enrolled")
        if not person.active:
            return self._refuse(s, out, "inactive_principal")
        # from here on the sender is enrolled, so a fixed notice may go back to their own chat
        out.chat_id = chat["id"]
        out.event_id = f"tg-{out.update_id}"
        if any(k in msg for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date",
                                  "via_bot")):
            return self._refuse(s, out, "forwarded", NOT_HANDLED)
        if not (_int(msg.get("date")) and msg["date"] >= 0):
            return self._refuse(s, out, "bad_message", NOT_HANDLED)
        has_text, has_voice = "text" in msg, "voice" in msg
        content = {"text", "voice", "photo", "document", "audio", "video", "video_note", "sticker", "animation",
                   "caption", "contact", "location", "poll"} & set(msg)
        if content not in ({"text"}, {"voice"}):
            return self._refuse(s, out, "unsupported_message", NOT_HANDLED)
        received_at = datetime.fromtimestamp(msg["date"], tz=UTC)
        session_id = f"tg-chat-{chat['id']}"
        if has_text and not has_voice:
            return self._text(s, out, msg["text"], person, session_id, received_at, store, on)
        return self._voice(s, out, msg["voice"], user_id, session_id, received_at, store, recognizer)

    def _text(self, s: Session, out: Outcome, text: object, person: User, session_id: str, received_at: datetime,
              store: EvidenceStore | None, on: date) -> Outcome:
        out.kind = "text"
        if not (isinstance(text, str) and 1 <= len(text) <= MAX_TEXT):
            return self._refuse(s, out, "text_refused", TEXT_NOT_ACCEPTED)
        if s.scalar(select(VoiceEvent.id).where(VoiceEvent.channel == CHANNEL_TELEGRAM_TEST,
                                                VoiceEvent.channel_message_id == str(out.update_id))) is not None:
            return self._refuse(s, out, "event_conflict")    # this update id is already a voice message
        event = InboundAgentEvent(event_id=f"tg-{out.update_id}", channel=CHANNEL_TELEGRAM_TEST,
                                  channel_message_id=str(out.update_id), session_id=session_id,
                                  principal_ref=PrincipalRef(person.id), received_at=received_at, text=text)
        resp = handle(s, event, A.default_adapter(s), on=on, store=store)
        out.status = resp.policy_status
        if resp.policy_status in ("answered", "no_authorised_source"):
            out.replies.append(resp.written_response)
        elif resp.policy_status == "held":
            out.replies.append(HELD_NOTICE)
        return out                                          # refused: audited by the simulator, nothing sent

    def _voice(self, s: Session, out: Outcome, voice: object, user_id: str, session_id: str, received_at: datetime,
               store: EvidenceStore | None, recognizer: SpeechRecognizer | None) -> Outcome:
        out.kind = "voice"
        if not (isinstance(voice, dict) and isinstance(voice.get("file_id"), str)
                and FILE_ID.fullmatch(voice["file_id"]) and _int(voice.get("duration"))
                and 1 <= voice["duration"] * 1000 <= MAX_VOICE_MS):
            return self._refuse(s, out, "bad_message", NOT_HANDLED)
        if voice.get("mime_type") not in AUDIO_TYPES or (
                "file_size" in voice and not (_int(voice["file_size"]) and 0 < voice["file_size"] <= AUDIO_MAX_BYTES)):
            return self._refuse(s, out, "audio_refused", AUDIO_NOT_ACCEPTED)
        stored = s.scalar(select(VoiceEvent.id).where(VoiceEvent.channel == CHANNEL_TELEGRAM_TEST,
                                                      VoiceEvent.event_id == out.event_id))
        answered_as_text = s.scalar(select(AgentChannelEvent.id).where(
            AgentChannelEvent.channel == CHANNEL_TELEGRAM_TEST, AgentChannelEvent.event_id == out.event_id))
        if stored is None and answered_as_text is not None:
            return self._refuse(s, out, "event_conflict")    # this update id is already a text message
        info = self.api.call("getFile", {"file_id": voice["file_id"]})
        if not (isinstance(info, dict) and isinstance(info.get("file_path"), str)):
            raise BotApiError("getFile: no file_path")
        audio = self.api.download(info["file_path"])
        if audio is None:
            return self._refuse(s, out, "audio_refused", AUDIO_NOT_ACCEPTED)
        message = VOICE.InboundVoiceMessage(
            event_id=out.event_id or "", channel_message_id=str(out.update_id), session_id=session_id,
            channel_user_id=user_id, received_at=received_at, audio=audio, audio_mime=voice["mime_type"],
            duration_ms=voice["duration"] * 1000, display_name=None, channel=CHANNEL_TELEGRAM_TEST)
        try:
            receipt = VOICE.receive(s, message, store, recognizer)
        except VOICE.AudioRefused:
            return self._refuse(s, out, "audio_refused", AUDIO_NOT_ACCEPTED)
        except VOICE.VoiceUnavailable as e:
            out = self._refuse(s, out, e.reason, RECOGNITION_UNAVAILABLE)
            out.status = "unavailable"
            return out
        out.status = receipt["status"]
        if receipt["status"] == VOICE.AWAITING_CONFIRMATION:
            out.replies.append(receipt_text(receipt))
        return out                                          # refused: audited by the voice channel, nothing sent
