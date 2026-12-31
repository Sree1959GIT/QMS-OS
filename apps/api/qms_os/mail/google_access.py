"""The access to the live test mailbox at Google (MVP-4 slice 14c, part 2; R-131, R-170, R-171): getting it with a code,
renewing it and ending it. **Tested against a stand-in on this computer only; never tried against Google.**

1. **One host**, ``oauth2.googleapis.com``, over the same checked connection as the mail itself
   (``gmail_live.Checked``): HTTPS on port 443, certificate and host name checked against the roots of the operating
   system, no proxy or other setting of the environment, no redirect. Two calls, both ``POST``: ``/token`` and
   ``/revoke``. Secrets go into the body, never into an address.
2. **``Key``** is what is kept: the mailbox it is for, the app's id and secret, and Google's refresh token. It lies in
   ``keystore.py`` only, under the ``secret_ref`` of the approved connection.
3. **``Access``** gives the live adapter the access token of the moment. The name of the entry comes from the approval
   in use (``use_key``), for the thread that asks. The entry is read for each request, so a deleted one ends the
   access at once. The access token is kept in memory only, until a minute before it ends, and only for the very entry
   it came from.
4. **What a refusal means.** ``invalid_grant`` and its like are ``AccessDenied``: the access has ended, and only a new
   sign-in helps. A network fault, a server error or a certificate that is not trusted is not, and says so.

No error of this module repeats what the server sent or what the entry holds."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from typing import Any

from . import gmail_live as GL
from .gmail import TIMEOUT_S, _query
from .keystore import KeyStore, KeyStoreError
from .provider import AccessDenied, ProviderMalformed, ProviderUnavailable, RateLimited

HOST = "oauth2.googleapis.com"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MAX_ANSWER_BYTES = 64 * 1024
EARLIER_S = 60                                        # an access token is renewed this long before it ends
LONGEST_S = 24 * 3600
_SECRET = re.compile(r"[\x21-\x7e]{1,1024}")
_ENDED = frozenset({"invalid_grant", "invalid_client", "deleted_client", "disabled_client", "unauthorized_client",
                    "access_denied", "admin_policy_enforced", "org_internal"})
SILENT = "Google's sign-in service does not answer"
MALFORMED = "Google's sign-in service gave an answer that is not accepted"


@dataclass(frozen=True)
class Key:
    """The long-lived access to one mailbox. Its text form names nothing of it."""
    mailbox: str = field(repr=False)
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)

    def pack(self) -> bytes:
        return json.dumps({f.name: getattr(self, f.name) for f in fields(self)}, separators=(",", ":")).encode()

    @staticmethod
    def unpack(data: bytes) -> Key | None:
        """None for an entry that is not one of these, for example another program's of the same name."""
        try:
            found = json.loads(data)
        except (ValueError, RecursionError):
            return None
        names = [f.name for f in fields(Key)]
        if not isinstance(found, dict) or sorted(found) != sorted(names) \
                or not all(isinstance(v, str) and _SECRET.fullmatch(v) for v in found.values()):
            return None
        return Key(**found)


@dataclass(frozen=True)
class Granted:
    """What Google gave for a code."""
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    scope: str | None


def _post(path: str, form: dict[str, str | int]) -> tuple[int, dict[str, Any]]:
    conn = GL.Checked(HOST, GL.PORT, timeout=TIMEOUT_S, context=GL.checked_context())
    try:
        conn.request("POST", path, _query(form).encode("ascii"),
                     {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        r = conn.getresponse()
        data = r.read(MAX_ANSWER_BYTES + 1)
    except (OSError, http.client.HTTPException):
        raise ProviderUnavailable(SILENT) from None
    finally:
        conn.close()
    try:
        body = json.loads(data) if len(data) <= MAX_ANSWER_BYTES else None
    except (ValueError, RecursionError):
        body = None
    return r.status, body if isinstance(body, dict) else {}


def _token(form: dict[str, str | int]) -> dict[str, Any]:
    status, body = _post("/token", form)
    if status == 200:
        return body
    if status == 429:
        raise RateLimited("Google's sign-in service asks to wait")
    if status >= 500:
        raise ProviderUnavailable(SILENT)
    if status in (400, 401, 403) and body.get("error") in _ENDED:
        raise AccessDenied(GL.NO_ACCESS)
    raise ProviderMalformed(MALFORMED)


def _secret(body: dict[str, Any], name: str) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not _SECRET.fullmatch(value):
        raise ProviderMalformed(MALFORMED)
    return value


def redeem(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> Granted:
    """The access for the code Google's page sent back, once."""
    body = _token({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                   "client_secret": client_secret, "code_verifier": verifier, "redirect_uri": redirect_uri})
    scope = body.get("scope")
    return Granted(_secret(body, "access_token"), _secret(body, "refresh_token") if "refresh_token" in body else None,
                   scope if isinstance(scope, str) else None)


def end(token: str) -> bool:
    """Ends the access at Google. True when it ended now, False when Google knew it no longer; anything else, also a
    network fault, is an error: the access may still be there."""
    status, body = _post("/revoke", {"token": token})
    if status == 200:
        return True
    if status == 400 and body.get("error") == "invalid_token":
        return False
    raise ProviderUnavailable("Google did not confirm that the access has ended")


class Access:
    """Gives the access token of the moment for one mailbox (``GmailLiveProvider``'s ``token``)."""

    def __init__(self, mailbox: str, keys: KeyStore, clock: Callable[[], float] = time.monotonic):
        self._mailbox, self._keys, self._clock = mailbox, keys, clock
        self._thread = threading.local()
        self._lock = threading.Lock()
        self._kept: tuple[bytes, str, float] | None = None       # the entry it came from, the token, when it ends

    def use_key(self, name: str | None) -> None:
        """The entry the approval in use names, for this thread; None: there is no approval."""
        self._thread.name = name

    def __call__(self) -> str:
        name: str | None = getattr(self._thread, "name", None)
        try:
            data = self._keys.read(name) if name is not None else None
        except KeyStoreError:
            raise ProviderUnavailable("the key of the mailbox cannot be read now") from None
        key = Key.unpack(data) if data is not None else None
        if data is None or key is None or key.mailbox != self._mailbox:
            raise AccessDenied(GL.NO_ACCESS)
        entry = hashlib.sha256(data).digest()
        with self._lock:                                         # one renewal at a time
            if self._kept is None or self._kept[0] != entry or self._clock() >= self._kept[2]:
                self._kept = None
                self._kept = (entry, *self._renew(key))
            return self._kept[1]

    def _renew(self, key: Key) -> tuple[str, float]:
        asked = self._clock()
        body = _token({"grant_type": "refresh_token", "refresh_token": key.refresh_token, "client_id": key.client_id,
                       "client_secret": key.client_secret})
        token, lasts = _secret(body, "access_token"), body.get("expires_in")
        if type(lasts) is not int or not 0 < lasts <= LONGEST_S:
            raise ProviderMalformed(MALFORMED)
        if body.get("scope", SCOPE) != SCOPE:                    # wider than what was approved
            raise AccessDenied(GL.NO_ACCESS)
        return token, asked + lasts - EARLIER_S
