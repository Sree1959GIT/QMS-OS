"""The sign-in at Google for the live test mailbox (MVP-4 slice 14c, part 2; R-131, R-171): Google's flow for a program
on a desktop, with PKCE and ``state``. **Tested with a stand-in for the browser and for Google; never tried against
Google.**

The mailbox's owner signs in and agrees on Google's own page, in the browser; this program sees neither their password
nor that page. The browser brings a code back to a small server here:

- it listens on ``127.0.0.1`` only, on a free port that no other program can share, for ``LIMIT_S`` seconds;
- it takes **one** answer, with exactly the ``state`` of this sign-in. An answer with another ``state``, two values, or
  an error ends the sign-in: nothing is kept. After the first answer it closes, so a second one reaches nobody;
- it writes nothing of what it receives to a log.

The code alone is worth nothing: Google gives the access only with the ``code_verifier``, which never leaves this
process before ``google_access.redeem``."""
from __future__ import annotations

import base64
import hashlib
import hmac
import queue
import re
import secrets
import socket
import socketserver
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler

from .gmail import LOOPBACK, _query
from .google_access import SCOPE

PAGE = "https://accounts.google.com/o/oauth2/v2/auth"             # for the browser; this program never connects to it
LIMIT_S = 300.0
_CODE = re.compile(r"[\x21-\x7e]{1,1024}")
RECEIVED = "QMS OS has received the answer. Close this page and go back to the command window."
REFUSED = "QMS OS did not accept this answer. Go back to the command window."


class SignInRefused(Exception):
    """The sign-in ended without a code; the text says why, in fixed words."""


@dataclass(frozen=True)
class Answer:
    code: str = field(repr=False)
    verifier: str = field(repr=False)
    redirect_uri: str


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)      # Windows: nobody else may listen here too
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def handle_error(self, request: object, client_address: object) -> None:
        """A browser that hangs up is no news, and a trace could name the code."""


def _pairs(query: str) -> list[tuple[str, str]]:
    """The names and values of an address, or nothing when any part of it has a wrong form."""
    out: list[tuple[str, str]] = []
    for part in query.split("&"):
        name, equals, value = part.partition("=")
        if not equals or len(out) == 20 or re.search(r"[^\x21-\x7e]|%(?![0-9A-Fa-f]{2})", part):
            return []
        out.append((name, re.sub("%(..)", lambda m: chr(int(m[1], 16)), value)))
    return out


def _judge(query: str, state: str) -> str | SignInRefused:
    """The code of an answer, or why there is none."""
    pairs = _pairs(query)
    given = dict(pairs)
    if len(given) != len(pairs) or not hmac.compare_digest(given.get("state", "").encode(), state.encode()):
        return SignInRefused("an answer came that does not belong to this sign-in")
    if "error" in given:
        return SignInRefused("Google gave no access: the owner did not agree, or the app is not allowed for this "
                             "mailbox")
    if not _CODE.fullmatch(given.get("code", "")):
        return SignInRefused("the answer held no code")
    return given["code"]


def _handler(state: str, answers: queue.Queue[str | SignInRefused]) -> type[BaseHTTPRequestHandler]:
    first = threading.Lock()                                          # taken once, by the one answer that counts

    class Handler(BaseHTTPRequestHandler):
        timeout = 10                                                  # a connection that says nothing
        server_version, sys_version = "QMS-OS", ""

        def log_message(self, format: str, *args: object) -> None:
            """The address of the request holds the code."""

        def do_GET(self) -> None:
            path, _, query = self.path.partition("?")
            here = f"{LOOPBACK}:{self.server.server_address[1]}"      # type: ignore[index]
            if path != "/" or not query or self.headers.get("Host") != here:
                self._say(404, "Nothing here.")                       # for example the browser's question for an icon
                return
            if not first.acquire(blocking=False):
                self._say(410, REFUSED)
                return
            found = _judge(query, state)
            self._say(200 if isinstance(found, str) else 400, RECEIVED if isinstance(found, str) else REFUSED)
            answers.put(found)

        def _say(self, status: int, text: str) -> None:
            body = text.encode("ascii")
            self.send_response(status)
            for name, value in (("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body))),
                                ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                                ("X-Content-Type-Options", "nosniff"), ("Connection", "close")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
    return Handler


def ask(client_id: str, write: Callable[[str], None], *, open_page: Callable[[str], object] = webbrowser.open,
        limit_s: float = LIMIT_S) -> Answer:
    """Opens Google's page in the browser and waits for its one answer; ``SignInRefused`` without a usable one."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    answers: queue.Queue[str | SignInRefused] = queue.Queue()
    with _Server((LOOPBACK, 0), _handler(state, answers)) as server:
        redirect = f"http://{LOOPBACK}:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            address = f"{PAGE}?" + _query({
                "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
                "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                "access_type": "offline", "prompt": "consent"})
            write("Google's page opens in the browser. The mailbox's owner signs in there and agrees.")
            if not open_page(address):
                write("No page could be opened. Copy this address into a browser on this computer:")
                write(address)
            try:
                found = answers.get(timeout=limit_s)
            except queue.Empty:
                raise SignInRefused("no answer came in time") from None
        finally:
            server.shutdown()
    if isinstance(found, SignInRefused):
        raise found
    return Answer(found, verifier, redirect)
