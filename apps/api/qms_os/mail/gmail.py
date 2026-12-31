"""The Gmail adapter (MVP-4 slice 14b; ADR 0012 (4); R-157, R-161). ``GmailProvider`` is the one in mode ``test``,
against a local fake of the documented Gmail API only. It never talks to Google: no account, no credential, no network
beyond ``127.0.0.1``. ``GmailReader`` is what it shares with the one in mode ``live`` (``gmail_live.py``; R-170): points
2 to 8.

1. **Transport.** ``http://127.0.0.1:<port>`` over ``http.client``, so no proxy setting or other environment variable is
   read. Any other base URL is refused before anything connects, and every connection's peer address is checked before
   a request is sent. No redirect is followed. The adapter has no token, reads none and sends no ``Authorization``.
2. **Read-only.** The client can only send ``GET``, and only to the five reads below: the profile, the labels, the
   history, the list of messages and one message. The scope a real connection would ask for is ``gmail.readonly``.
3. **One mailbox.** Before every listing the profile must name the mailbox that was asked for (``WrongMailbox``).
4. **Cursor.** The mailbox's history id. ``changes`` asks for the history after it; an id that is too old (HTTP 404)
   and no cursor at all are ``CursorExpired``, and the sync lists the whole mailbox (R-128). The cursor after a full
   listing is the history id from before its first page, so what changes meanwhile comes with the next sync.
5. **Folders are label names** (R-142, R-161). A message is in every place its labels name: ``INBOX``, ``SENT`` and the
   owner's own labels, or ``(no label)``. ``Change`` carries them all, and a scope must cover them all. A message in
   the bin, in spam, a draft or a chat is never reported, whatever the scope. Marks such as unread, starred, important
   and the categories are not places.
6. **A label change is not a new revision.** Google documents that a message never changes after it is created, only its
   labels; so every message has the one revision ``1``. A message whose labels changed is reported again, with its
   places as they are now; the sync fetches it if it was never recorded, and moves nothing that was (R-143).
7. **Deleted** messages are not reported; what was stored stays (R-143). A message that is gone, or whose places are no
   longer the listed ones, when it is fetched is ``MessageUnavailable``: the page is not kept, and the next sync asks
   again.
8. **Nothing is retried** here. A rate limit is ``RateLimited``; the next sync goes on from the last committed page.

The shapes of the answers follow Google's documentation as far as this project has read it; nothing was compared with
the real service. No error of this module repeats what the server sent."""
from __future__ import annotations

import base64
import binascii
import http.client
import json
import re
import socket
import threading
from typing import Any

from ..evidence.contract import MAIL_MAX_BYTES
from ..providers.contract import ProviderSpec
from .provider import (
    GMAIL_TEST,
    AccessDenied,
    Change,
    CursorExpired,
    MessageBroken,
    MessageUnavailable,
    NoCursor,
    Page,
    ProviderMalformed,
    ProviderUnavailable,
    RateLimited,
    WrongMailbox,
)

GMAIL_VERSION = "gmail-api-v1/fake/1"
LOOPBACK = "127.0.0.1"
BASE_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?")
API = "/gmail/v1/users/me"
TIMEOUT_S = 10.0
PAGE_SIZE = 50                                 # history records, or messages of a full listing, in one page
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_RAW_BYTES = 4 * (MAIL_MAX_BYTES // 3 + 1) + 64 * 1024      # base64, and the other fields of the answer
MAX_EMPTY_PAGES = 20
REVISION = "1"

NEVER = frozenset({"TRASH", "SPAM", "DRAFT", "CHAT"})
PLACES = ("INBOX", "SENT")
NO_LABEL = "(no label)"
UNNAMED = "(label without a usable name)"      # one that no scope can name (R-142), or that takes a name used here
_OWN = frozenset(n.casefold() for n in (*PLACES, *NEVER, NO_LABEL, UNNAMED))
_FOLDER_BAD = re.compile(r"[\x00-\x1f\x7f]")
FOLDER_MAX = 100

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_HISTORY = re.compile(r"[1-9][0-9]{0,19}")
_TOKEN = re.compile(r"[\x21-\x7e]{1,400}")
_CURSOR = re.compile(r"gh1\.([1-9][0-9]{0,19})")
_PAGE = re.compile(r"gp1\.([1-9][0-9]{0,19})\.([\x21-\x7e]{1,400})")
_RAW = re.compile(r"[A-Za-z0-9_-]*={0,2}")
_MARK = re.compile(r"UNREAD|STARRED|IMPORTANT|CATEGORY_[A-Z]+")       # about a message, not where it is
_RATE = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded"})
Places = tuple[str, ...]


class NotLoopback(ValueError):
    """A base URL or a connection that is not ``127.0.0.1``: refused before any request is sent."""


class _Missing(Exception):
    """HTTP 404: what it means depends on the call."""


class _TooLong(Exception):
    """The answer is longer than the call allows."""


def loopback_port(base_url: str) -> int:
    """The port of ``http://127.0.0.1:<port>``; anything else (another host or address, ``localhost``, IPv6, HTTPS,
    user information, a path, a query) is refused."""
    found = BASE_URL.fullmatch(base_url) if isinstance(base_url, str) else None
    if found is None or int(found.group(1)) > 65535:
        raise NotLoopback(f"the Gmail adapter talks to http://{LOOPBACK}:<port> only")
    return int(found.group(1))


def check_peer(sock: socket.socket) -> None:
    peer = sock.getpeername()
    if not (isinstance(peer, tuple) and peer and peer[0] == LOOPBACK):
        raise NotLoopback(f"the Gmail adapter talks to {LOOPBACK} only")


def _query(values: dict[str, str | int]) -> str:
    def quoted(value: str | int) -> str:                        # ASCII only: the ids and tokens were checked
        return re.sub(r"[^A-Za-z0-9._~-]", lambda m: f"%{ord(m.group()):02X}", str(value))
    return "&".join(f"{name}={quoted(value)}" for name, value in values.items())


def _limited(body: bytes) -> bool:
    """Whether a 403 is a rate limit: Google answers some of them with 403 and a reason."""
    try:
        errors = json.loads(body)["error"]["errors"]
        return any(e["reason"] in _RATE for e in errors)
    except (ValueError, KeyError, TypeError, RecursionError):
        return False


class Reads:
    """The only way out: one ``GET``, a new connection for each. Where to, and what is checked before anything is sent,
    is for the two kinds of it to say."""

    def _connection(self) -> http.client.HTTPConnection:
        raise NotImplementedError

    def _check(self, sock: socket.socket) -> None:
        """Looks at the open connection before anything is sent."""

    def _credential(self) -> dict[str, str]:
        """The header that gives access, asked for when the connection is open and checked."""
        return {}

    def get(self, path: str, limit: int, **query: str | int) -> dict[str, Any]:
        target = f"{API}/{path}" + (f"?{_query(query)}" if query else "")
        try:
            conn = self._connection()
            try:
                conn.connect()
                assert conn.sock is not None
                self._check(conn.sock)
                conn.request("GET", target, headers={"Accept": "application/json"} | self._credential())
                r = conn.getresponse()
                data = r.read(limit + 1)
            finally:
                conn.close()
        except (OSError, http.client.HTTPException):
            raise ProviderUnavailable("the Gmail API does not answer") from None
        self._status(r.status, data)
        if len(data) > limit:
            raise _TooLong
        try:
            body = json.loads(data)
        except (ValueError, RecursionError):
            raise ProviderMalformed("the Gmail API answered something that is not JSON") from None
        if not isinstance(body, dict):
            raise ProviderMalformed("the Gmail API answered something that is not an object")
        return body

    @staticmethod
    def _status(status: int, data: bytes) -> None:
        if status == 200:
            return
        if status == 404:
            raise _Missing
        if status == 429 or (status == 403 and _limited(data)):
            raise RateLimited("the Gmail API asks to wait")
        if status in (401, 403):
            raise AccessDenied("the Gmail API refuses access")
        if status >= 500:
            raise ProviderUnavailable("the Gmail API has an error")
        raise ProviderMalformed(f"the Gmail API answered HTTP {status}")


class _LoopbackReads(Reads):
    """To the local fake, without a credential."""

    def __init__(self, base_url: str):
        self.port = loopback_port(base_url)

    def _connection(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(LOOPBACK, self.port, timeout=TIMEOUT_S)

    def _check(self, sock: socket.socket) -> None:
        check_peer(sock)


def _text(value: Any, pattern: re.Pattern[str], what: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ProviderMalformed(f"the Gmail API gave no valid {what}")
    return value


def _list(body: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """A list of objects; Google leaves an empty one out."""
    found = body.get(name, [])
    if not isinstance(found, list) or not all(isinstance(x, dict) for x in found):
        raise ProviderMalformed(f"the Gmail API gave no valid {name}")
    return found


class GmailReader:
    """What both adapters do with the five reads."""

    version = ""

    def __init__(self, spec: ProviderSpec, api: Reads, page_size: int):
        self.spec = spec
        self.api = api
        self.page_size = page_size
        self._listed = threading.local()       # the places of the last listed page; one sync runs in one thread

    # ----- the interface (``provider.MailProvider``) -----

    def health(self) -> bool:
        return self.problem() is None

    def problem(self) -> str | None:
        """None when the service answers, or the reason why not (``provider.problem``)."""
        try:
            self._get("profile")
        except (ProviderUnavailable, ProviderMalformed) as e:
            return e.reason
        return None

    def changes(self, mailbox: str, cursor: str | None) -> Page:
        self._own(mailbox)
        if cursor is None:
            raise NoCursor("Gmail gives the changes after a history id only")
        found = _CURSOR.fullmatch(cursor)
        if found is None:
            raise CursorExpired("the cursor is not a history id")
        start = last = int(found.group(1))
        records, body = self._records(start)
        ids: dict[str, None] = {}
        for r in records:
            n = int(_text(r.get("id"), _HISTORY, "history id"))
            if n <= last:
                raise ProviderMalformed("the Gmail API gave history out of order")
            last = n
            for kind in ("messagesAdded", "labelsAdded", "labelsRemoved"):
                for item in _list(r, kind):
                    ids[self._message_id(item.get("message"))] = None
        more = "nextPageToken" in body
        if more:
            _text(body["nextPageToken"], _TOKEN, "page token")       # not used: the next page starts after ``last``
        else:
            now = int(_text(body.get("historyId"), _HISTORY, "history id"))
            if now < last:
                raise ProviderMalformed("the Gmail API gave history out of order")
            last = now
        return Page(self._changes(ids), f"gh1.{last}", None, more)

    def full_listing(self, mailbox: str, page_token: str | None) -> Page:
        since = self._own(mailbox)
        query: dict[str, str | int] = {"maxResults": self.page_size, "includeSpamTrash": "false"}
        if page_token is not None:
            found = _PAGE.fullmatch(page_token)
            if found is None:
                raise CursorExpired("the page token is not valid")
            since, query["pageToken"] = found.group(1), found.group(2)
        body = self._get("messages", **query)
        changes = self._changes(dict.fromkeys(self._message_id(m) for m in _list(body, "messages")))
        if "nextPageToken" in body:
            token = _text(body["nextPageToken"], _TOKEN, "page token")
            return Page(changes, None, f"gp1.{since}.{token}", True)
        return Page(changes, f"gh1.{since}", None, False)

    def fetch(self, mailbox: str, message_id: str, revision: str) -> bytes:
        listed: dict[str, Places] = getattr(self._listed, "places", {})
        if message_id not in listed or revision != REVISION:
            raise MessageUnavailable("this message was not in the page just listed")
        try:
            body = self.api.get(f"messages/{message_id}", MAX_RAW_BYTES, format="raw")
        except _Missing:
            raise MessageUnavailable("the message is gone") from None
        except _TooLong:
            raise MessageBroken("too_large") from None
        if body.get("id") != message_id:
            raise ProviderMalformed("the Gmail API gave another message")
        if self._places(body, self._labels()) != listed[message_id]:
            raise MessageUnavailable("the message has moved since it was listed")
        raw = body.get("raw")
        if not isinstance(raw, str) or not _RAW.fullmatch(raw):
            raise MessageBroken("undecodable_original")
        try:
            data = base64.urlsafe_b64decode(raw.rstrip("=") + "=" * (-len(raw.rstrip("=")) % 4))
        except (binascii.Error, ValueError):
            raise MessageBroken("undecodable_original") from None
        if not data:
            raise MessageBroken("undecodable_original")
        return data

    # ----- the calls behind it -----

    def _get(self, path: str, **query: str | int) -> dict[str, Any]:
        try:
            return self.api.get(path, MAX_JSON_BYTES, **query)
        except _Missing:
            raise ProviderMalformed("the Gmail API does not know this call") from None
        except _TooLong:
            raise ProviderMalformed("the Gmail API gave too long an answer") from None

    def _own(self, mailbox: str) -> str:
        """The mailbox's present history id, once it is certain that this is the mailbox asked for."""
        self._listed.places = {}
        body = self._get("profile")
        address = body.get("emailAddress")
        if not isinstance(address, str) or address.lower() != mailbox:
            raise WrongMailbox("the Gmail API answers for another mailbox")
        return _text(body.get("historyId"), _HISTORY, "history id")

    def _records(self, start: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """The next history records after ``start``, passing over pages without any."""
        query: dict[str, str | int] = {"startHistoryId": start, "maxResults": self.page_size}
        for _ in range(MAX_EMPTY_PAGES):
            try:
                body = self.api.get("history", MAX_JSON_BYTES, **query)
            except _Missing:
                raise CursorExpired("the history id is too old") from None
            except _TooLong:
                raise ProviderMalformed("the Gmail API gave too long an answer") from None
            records = _list(body, "history")
            if records or "nextPageToken" not in body:
                return records, body
            query["pageToken"] = _text(body["nextPageToken"], _TOKEN, "page token")
        raise ProviderMalformed("the Gmail API gives only empty pages")

    @staticmethod
    def _message_id(message: Any) -> str:
        return _text(message.get("id") if isinstance(message, dict) else None, _ID, "message id")

    def _labels(self) -> dict[str, str]:
        """Label id to folder name, read each time: the owner may rename a label. System labels by their id."""
        out: dict[str, str] = {}
        for x in _list(self._get("labels"), "labels"):
            key, name = _text(x.get("id"), _TOKEN, "label id"), x.get("name")
            if x.get("type") == "user":
                usable = (isinstance(name, str) and 0 < len(name) <= FOLDER_MAX and name == name.strip()
                          and not _FOLDER_BAD.search(name) and name.casefold() not in _OWN)
                out[key] = str(name) if usable else UNNAMED
        return out

    @staticmethod
    def _places(body: dict[str, Any], labels: dict[str, str]) -> Places:
        """Where the message is, the owner's labels first; empty for one that is never read."""
        ids = body.get("labelIds", [])
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ProviderMalformed("the Gmail API gave no valid labels of a message")
        if NEVER.intersection(ids):
            return ()
        own = sorted({labels[i] for i in ids if i in labels})
        if UNNAMED not in own and any(i not in labels and i not in PLACES and not _MARK.fullmatch(i) for i in ids):
            own.append(UNNAMED)
        return tuple([*own, *(p for p in PLACES if p in ids)]) or (NO_LABEL,)

    def _changes(self, ids: dict[str, None]) -> tuple[Change, ...]:
        """Each message once, with its places as they are now; without its text."""
        if not ids:
            return ()
        labels, out = self._labels(), []
        listed: dict[str, Places] = {}
        for i in ids:
            try:
                body = self.api.get(f"messages/{i}", MAX_JSON_BYTES, format="minimal")
            except _Missing:
                continue                       # deleted meanwhile
            except _TooLong:
                raise ProviderMalformed("the Gmail API gave too long an answer") from None
            if body.get("id") != i:
                raise ProviderMalformed("the Gmail API gave another message")
            places = self._places(body, labels)
            if places:
                listed[i] = places
                out.append(Change(i, REVISION, places[0], places[1:]))
        self._listed.places = listed
        return tuple(out)


class GmailProvider(GmailReader):
    """Construct with the local fake's base URL only; there is no parameter for a credential."""

    version = GMAIL_VERSION

    def __init__(self, base_url: str, *, page_size: int = PAGE_SIZE):
        super().__init__(GMAIL_TEST, _LoopbackReads(base_url), page_size)
