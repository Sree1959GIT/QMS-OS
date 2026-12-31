"""The access to the live test mailbox (MVP-4 slice 14c, part 2; R-131, R-171): the second setting, the key, the
sign-in, its renewal and its end. **Mode ``test``: nothing here calls Google or connects outside this computer.** Both
of Google's hosts are HTTPS stand-ins on 127.0.0.1, the browser is a function, every token, code and secret is invented,
addresses are under ``example.com``, messages are the synthetic fixtures.

As in ``test_mail_live.py``, whose stand-in for the mail these tests share, only the tests can point the connections
there: they replace ``socket.create_connection`` and the root certificates.

Sections: the setting; the key; the sign-in; what is refused; the renewal; the end; check-google; the commands; what
leaks; kept mutations. The upload messages are in ``test_mail_upload_set.py``."""
from __future__ import annotations

import ast
import base64
import getpass
import hashlib
import http.client
import inspect
import json
import logging
import secrets
import socket
import sys
import threading
import time
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest
from connection_support import CHIEF, IT, ORG, OTHER
from gmail_fake import FakeGmail, error
from sqlalchemy import select
from test_mail_live import (
    BOX,
    DIFFERENT,
    HOST,
    HOSTS,
    LIVE,
    _start,
    certificates,  # noqa: F401 - a fixture
    live,  # noqa: F401 - a fixture; it takes ``way`` from this module
    named,  # noqa: F401 - a fixture
)
from test_mail_sync import FORBIDDEN_QMS, MINE, OWNER, _imports
from test_model_approval import _changed

from qms_os.connectors import gate
from qms_os.connectors import service as CS
from qms_os.connectors.authority import ENTITY
from qms_os.db import Base
from qms_os.mail import __main__ as CLI
from qms_os.mail import gmail_live as GL
from qms_os.mail import google_access as GA
from qms_os.mail import google_sign_in as GS
from qms_os.mail import keystore as KS
from qms_os.mail import live as LV
from qms_os.mail import live_access as LA
from qms_os.mail import provider as MP
from qms_os.policy import Mode
from qms_os.providers.registry import ProviderConfigError
from qms_os.services import mail_sync as MS

API = Path(__file__).resolve().parents[1]
SIGN_IN_HOST, NAME = HOSTS[1], LIVE["secret_ref"]
CLIENT, SECRET = "invented-client-id.apps.example", "invented-client-secret-of-the-test"
WIDER = f"{GA.SCOPE} https://mail.google.com/"


# ---------- the stand-ins ----------

class FakeSignIn:
    """Google's sign-in service as far as it is used: ``/token`` and ``/revoke`` over HTTPS on 127.0.0.1. It knows the
    challenge of every code, as the page that gave it would."""

    def __init__(self, tls):
        self.codes: dict[str, dict] = {}
        self.alive: set[str] = set()                     # the refresh tokens that still work
        self.given: list[str] = []                       # every access token
        self.requests: list[tuple[str, str, dict, dict]] = []            # method, target, headers, form
        self.scope: str | None = GA.SCOPE
        self.lasting, self.expires_in = True, 3599
        self.answer = lambda path, form: None            # takes over a request
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _any(self):
                data = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                form = dict(parse_qsl(data))
                fake.requests.append((self.command, self.path, dict(self.headers), form))
                status, body = fake.answer(self.path, form) or fake._answer(self.path, form)
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                if status in (301, 302, 307):
                    self.send_header("Location", f"https://{SIGN_IN_HOST}/elsewhere")
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = tls.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        self.server.handle_error = lambda *a: None
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def forms(self, path: str) -> list[dict]:
        return [form for _, target, _, form in self.requests if target == path]

    def _answer(self, path: str, form: dict) -> tuple[int, bytes]:
        def say(status: int, **body) -> tuple[int, bytes]:
            return status, json.dumps(body).encode()
        if path == "/revoke":
            known = form["token"] in self.alive or form["token"] in self.given
            self.alive.discard(form["token"])
            return say(200) if known else say(400, error="invalid_token")
        if (form.get("client_id"), form.get("client_secret")) != (CLIENT, SECRET):
            return say(401, error="invalid_client")
        self.given.append(f"invented-access-{len(self.given)}-{secrets.token_hex(8)}")
        body = {"access_token": self.given[-1], "expires_in": self.expires_in, "token_type": "Bearer"}
        if self.scope is not None:
            body["scope"] = self.scope
        if form["grant_type"] == "refresh_token":
            return say(200, **body) if form["refresh_token"] in self.alive else say(400, error="invalid_grant")
        asked = self.codes.pop(form["code"], None)       # a code works once
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        if asked is None or (asked["code_challenge"], asked["redirect_uri"]) != (challenge, form["redirect_uri"]):
            return say(400, error="invalid_grant")
        if self.lasting:
            body["refresh_token"] = f"invented-refresh-{secrets.token_hex(8)}"
            self.alive.add(body["refresh_token"])
        return say(200, **body)


class Browser:
    """The owner's browser: opens the page, agrees, and brings the answer back. ``back`` changes what it brings."""

    def __init__(self, signin: FakeSignIn):
        self.signin, self.pages, self.said = signin, [], []
        self.back = lambda query: [query]                # the answers it sends, one after the other
        self.meanwhile = lambda: None                    # what happens while the owner reads the page

    def get(self, url: str, host: str | None = None) -> tuple[int, str]:
        u = urlsplit(url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
        try:
            conn.request("GET", f"{u.path or '/'}?{u.query}" if u.query else u.path or "/",
                         headers={"Host": host} if host else {})
            r = conn.getresponse()
            return r.status, r.read().decode()
        finally:
            conn.close()

    def __call__(self, page: str) -> bool:
        asked = {k: v[0] for k, v in parse_qs(urlsplit(page).query).items()}
        self.pages.append(page)
        self.meanwhile()
        code = f"invented-code-{secrets.token_hex(8)}"
        self.signin.codes[code] = asked
        for query in self.back(f"state={asked['state']}&code={code}&scope={GA.SCOPE}"):
            self.said.append(self.get(f"{asked['redirect_uri']}/?{query}"))
        return True


class MemoryKeys:
    """The key store of the tests; the real one is tested on its own."""

    def __init__(self):
        self.held: dict[str, bytes] = {}
        self.broken = ""

    def read(self, name):
        if self.broken == "read":
            raise KS.KeyStoreError("Windows Credential Manager could not be read")
        return self.held.get(name)

    def write(self, name, secret):
        if self.broken == "write":
            raise KS.KeyStoreError("Windows Credential Manager did not store the key")
        self.held[name] = secret

    def delete(self, name):
        return self.held.pop(name, None) is not None


@pytest.fixture
def way(monkeypatch, certificates):  # noqa: F811
    """Google's two hosts lead to the stand-ins; the browser may reach this computer; every other connection is refused
    and noted."""
    w = SimpleNamespace(port=None, signin=None, wanted=[])
    real = socket.create_connection

    def connect(address, *a, **k):
        if address[0] == "127.0.0.1":
            return real(address, *a, **k)
        w.wanted.append(address)
        port = {(HOST, 443): w.port, (SIGN_IN_HOST, 443): w.signin}.get(address)
        assert port is not None, "a connection outside this computer was asked for"
        return real(("127.0.0.1", port), *a, **k)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(GL, "system_roots", lambda c: c.load_verify_locations(cadata=certificates.root))
    return w


@pytest.fixture
def google(live, way, certificates, monkeypatch):  # noqa: F811
    """An approved live connection that is not in use yet, both stand-ins, a browser and an empty key store."""
    g = SimpleNamespace(live=live, cx=live.cx, way=way, mail=live.fake, keys=MemoryKeys(), written=[], asked=[],
                        now=1000.0)
    g.signin = FakeSignIn(certificates.contexts["another name"])     # it is for oauth2.googleapis.com
    way.signin = g.signin.port
    g.browser = Browser(g.signin)
    g.typed = [CLIENT, SECRET]
    g.version = live.cx.propose(**LIVE)
    live.cx.done("approve", g.version)

    def read_secret(prompt: str) -> str:
        g.asked.append(prompt)
        return g.typed[len(g.asked) - 1]

    def ask(client_id, write, **k):
        return GS.ask(client_id, write, open_page=g.browser, **k)

    def sign_in() -> int:
        return LA.sign_in(live.cx.db, BOX, g.keys, read_secret=read_secret, write=g.written.append, ask=ask)

    def refused(words: str) -> None:
        with pytest.raises((LA.Refused, KS.KeyStoreError)) as e:
            sign_in()
        g.written.append(str(e.value))
        assert words in str(e.value), str(e.value)

    def use() -> None:
        """The connection in use, the live provider with this key store, and an active scope with one message."""
        assert live.cx.activate(g.version).status_code == 200
        g.access = GA.Access(BOX, g.keys, clock=lambda: g.now)
        g.provider = GL.GmailLiveProvider(BOX, g.access)
        g.provider.use_key = g.access.use_key
        live.ms.app.state.mail = MP.MailProviderRegistry([g.provider], live_mailbox=BOX)
        live.deliver("inquiry")
        g.sid = live.sid = live.ms.activate(mailbox=BOX)
    g.sign_in, g.refused, g.use = sign_in, refused, use
    g.withdraw = lambda: LA.withdraw(live.cx.db, BOX, g.keys, write=g.written.append)
    g.events = lambda: [e for e in live.cx.events("access_stored", "access_ended")]
    g.renewals = lambda: [f for f in g.signin.forms("/token") if f["grant_type"] == "refresh_token"]
    yield g
    g.signin.close()


@pytest.fixture
def signed(google):
    """Signed in, in use, with an active scope and one message in the inbox."""
    assert google.sign_in() == 0
    google.use()
    return google


def _nothing_kept(g) -> None:
    """No key, no record, and at Google no access that still works."""
    assert (g.keys.held, g.events(), g.signin.alive) == ({}, [], set())


# ---------- the second setting ----------

def _on(env: dict[str, str], value: str = "on") -> dict[str, str]:
    return {**env, LV.LIVE_PROVIDER_ENV: value}


@pytest.fixture
def windows(monkeypatch):
    """The key store as on Windows, on every system the tests run on; it notes what it is asked."""
    keys = MemoryKeys()
    monkeypatch.setattr(LV, "system_keys", lambda: keys)
    return keys


def test_the_live_provider_is_offered_only_when_the_second_setting_is_on(engine, named, windows, way):  # noqa: F811
    env = named(BOX)
    for off in (env, _on(env, "off")):
        assert _start(engine, off).state.mail.provider().spec == MP.SIMULATED_MAIL
    app = _start(engine, _on(env))
    assert app.state.mail.provider().spec == MP.GMAIL_LIVE and app.state.mail.ids() == ["gmail"]
    assert (app.state.live_mailbox, app.state.mail.live_mailbox) == (BOX, BOX)
    assert way.wanted == []                                          # starting opens no connection


@pytest.mark.parametrize("mode", [Mode.TEST, Mode.OPERATIONAL])
@pytest.mark.parametrize("value", ["on", "off", ""])
def test_the_second_setting_is_refused_outside_demo_mode(windows, mode, value):
    with pytest.raises(ProviderConfigError, match="demo mode only"):
        LV.live_registry(mode, {LV.LIVE_PROVIDER_ENV: value}, BOX)


@pytest.mark.parametrize("value", ["", "1", "true", "ON", "On", " on", "on ", "yes"])
def test_the_second_setting_is_on_or_off_and_nothing_else(windows, value):
    with pytest.raises(ProviderConfigError, match="must be on or off"):
        LV.live_registry(Mode.DEMO, {LV.LIVE_PROVIDER_ENV: value}, BOX)


def test_the_second_setting_needs_the_first_and_no_simulated_fault(engine, named, windows, monkeypatch):  # noqa: F811
    from qms_os import main
    monkeypatch.setattr(main, "prepare_schema", lambda _e: pytest.fail("the database was touched first"))
    with pytest.raises(ProviderConfigError, match=f"needs {LV.LIVE_MAILBOX_ENV}"):
        _start(engine, _on({}))
    with pytest.raises(ProviderConfigError, match="not for a live one"):
        _start(engine, {**_on(named(BOX)), MP.FAULTS_ENV: "outage"})


def test_another_system_than_windows_is_refused_at_start(engine, named, monkeypatch):  # noqa: F811
    monkeypatch.setattr(KS, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(ProviderConfigError, match="this is not Windows"):
        _start(engine, _on(named(BOX)))


# ---------- the key ----------

def test_credential_manager_keeps_an_invented_entry_for_this_user_on_this_computer():
    """The real one, with an invented entry that is deleted again. On another system the same call is refused."""
    if sys.platform != "win32":
        with pytest.raises(KS.KeyStoreError, match="this is not Windows"):
            KS.system_keys()
        return
    keys, name = KS.system_keys(), f"qms-os-test-{secrets.token_hex(8)}"
    assert (keys.read(name), keys.delete(name)) == (None, False)
    try:
        for secret in (GA.Key(BOX, CLIENT, SECRET, "invented-refresh").pack(), b"\x00\xff" * 1280, b"x"):
            keys.write(name, secret)
            assert keys.read(name) == secret
        found = KS.ctypes.POINTER(KS._Credential)()
        assert KS._api.CredReadW(name, 1, 0, KS.ctypes.byref(found))
        assert (found.contents.Type, found.contents.Persist) == (1, 2)       # generic; this computer only
        KS._api.CredFree(found)
        with pytest.raises(KS.KeyStoreError, match="too long"):
            keys.write(name, b"x" * (KS.MAX_BYTES + 1))
        assert keys.read(name) == b"x"
    finally:
        assert keys.delete(name)
    assert keys.read(name) is None


def test_every_other_system_is_refused(monkeypatch):
    for platform in ("linux", "darwin", "cygwin"):
        monkeypatch.setattr(KS, "sys", SimpleNamespace(platform=platform))
        with pytest.raises(KS.KeyStoreError, match="this is not Windows"):
            KS.system_keys()


def test_a_key_names_nothing_of_itself_and_takes_no_other_entry():
    key = GA.Key(BOX, CLIENT, SECRET, "invented-refresh")
    assert GA.Key.unpack(key.pack()) == key and len(key.pack()) < KS.MAX_BYTES
    for shown in (repr(key), str(key), repr(GA.Granted("a-token", "b-token", GA.SCOPE)),
                  repr(GS.Answer("c", "v", "r"))):
        for leak in (BOX, CLIENT, SECRET, "invented-refresh", "a-token", "b-token", "'c'", "'v'"):
            assert leak not in shown
    whole = json.loads(key.pack())
    for other in (b"", b"\xff", b"[]", b"null", b"another program's", json.dumps(whole | {"more": "x"}).encode(),
                  json.dumps({k: v for k, v in whole.items() if k != "mailbox"}).encode(),
                  json.dumps(whole | {"client_id": 7}).encode(), json.dumps(whole | {"refresh_token": ""}).encode(),
                  json.dumps(whole | {"refresh_token": "a\r\nb"}).encode(), b"[" * 100_000):
        assert GA.Key.unpack(other) is None


# ---------- the sign-in ----------

def test_the_owner_signs_in_and_the_mail_is_fetched_with_that_access(google):
    assert google.sign_in() == 0
    [refresh] = google.signin.alive
    assert {k: GA.Key.unpack(v) for k, v in google.keys.held.items()} == {NAME: GA.Key(BOX, CLIENT, SECRET, refresh)}
    assert set(google.way.wanted) == {(HOST, 443), (SIGN_IN_HOST, 443)}
    [event] = google.events()
    assert (event.action, event.actor_id, event.actor_kind, event.channel) == (
        "connector_version.access_stored", None, "operator", "cli")
    assert event.detail == {"connector": "mail", "version": 1, "digest": google.version["digest"]}
    google.use()
    assert google.live.sync(google.sid)["stored"] == 1
    sent = {h["Authorization"] for _, _, h in google.mail.requests}
    assert sent == {f"Bearer {t}" for t in google.signin.given[:2]}  # the sign-in's own question, then one renewal


def test_the_page_is_asked_for_exactly_what_was_approved(google):
    google.sign_in()
    [page] = google.browser.pages
    url, asked = urlsplit(page), dict(parse_qsl(urlsplit(page).query))
    assert (url.scheme, url.netloc, url.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert len(asked.pop("state")) >= 43 and len(asked.pop("code_challenge")) == 43
    redirect = asked.pop("redirect_uri")
    assert urlsplit(redirect).hostname == "127.0.0.1" and redirect.startswith("http://127.0.0.1:")
    assert asked == {"client_id": CLIENT, "response_type": "code", "access_type": "offline", "prompt": "consent",
                     "scope": "https://www.googleapis.com/auth/gmail.readonly", "code_challenge_method": "S256"}
    assert SECRET not in page
    [form] = google.signin.forms("/token")
    assert set(form) == {"grant_type", "code", "client_id", "client_secret", "code_verifier", "redirect_uri"}
    assert 43 <= len(form["code_verifier"]) <= 128 and form["code_verifier"] not in page
    assert [t for _, t, _, _ in google.signin.requests] == ["/token"]        # nothing secret in an address


def test_every_sign_in_has_its_own_state_and_verifier(google):
    for _ in range(2):
        google.asked.clear()
        assert google.sign_in() == 0
        assert google.withdraw() == 0
    first, second = (dict(parse_qsl(urlsplit(p).query)) for p in google.browser.pages)
    assert first["state"] != second["state"] and first["code_challenge"] != second["code_challenge"]


def test_the_answer_is_taken_on_127_0_0_1_only_and_only_as_such(google):
    """No other address listens, a request that is not the answer changes nothing, and nothing but GET is taken."""
    said = []

    def look() -> None:
        here = dict(parse_qsl(urlsplit(google.browser.pages[-1]).query))["redirect_uri"]
        port = urlsplit(here).port
        others = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
        for address in (*others, "127.0.0.2"):
            with socket.socket() as s:
                s.settimeout(1)
                assert s.connect_ex((address, port)) != 0, "another address listens"
        with socket.socket() as s, pytest.raises(OSError):           # and nobody else can listen on this one
            s.bind(("127.0.0.1", port))
        said.extend([google.browser.get(f"{here}/favicon.ico"), google.browser.get(f"{here}/"),
                     google.browser.get(f"{here}/?state=x&code=y", host="evil.example"),
                     google.browser.get(f"{here}/other?state=x&code=y")])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/?state=x&code=y", b"", {"Host": f"127.0.0.1:{port}"})
        said.append((conn.getresponse().status, ""))
        conn.close()
    google.browser.meanwhile = look
    assert google.sign_in() == 0
    assert [s for s, _ in said] == [404, 404, 404, 404, 501] and [s for s, _ in google.browser.said] == [200]


# ---------- what the sign-in refuses ----------

NOT_APPROVED = {
    "none": lambda g: g.cx.revoke(g.version),
    "only proposed": lambda g: g.cx.propose(**LIVE) and g.cx.revoke(g.version),
    "paused": lambda g: g.cx.account(CHIEF, False),
    "lapsed": lambda g: setattr(g.live.now, "at", g.live.now.at.replace(day=20)),
    "one for mode test": lambda g: g.live.approve(mode="test", mailbox="intake@fixture-org.example",
                                                  egress_hosts=["imap.fixture-mail.example"]),
}


@pytest.mark.parametrize("what", NOT_APPROVED)
def test_without_an_approved_connection_nobody_is_even_asked(google, what):
    NOT_APPROVED[what](google)
    google.refused("there is no approved connection for exactly this mailbox")
    assert (google.asked, google.way.wanted, google.browser.pages) == ([], [], [])
    _nothing_kept(google)


@pytest.mark.parametrize("what", DIFFERENT)
def test_the_approval_must_name_exactly_this_access(google, monkeypatch, what):
    """No proposal can say something else (test_mail_live.py); the sign-in does not rely on that."""
    with google.cx.db() as s:
        v = CS.approved(s, "mail")
        v.config_json = json.dumps(json.loads(v.config_json) | DIFFERENT[what])
        s.expunge(v)
    monkeypatch.setattr(gate, "approved", lambda _s, _c: v)
    google.refused("there is no approved connection for exactly this mailbox")
    assert (google.asked, google.way.wanted) == ([], [])


@pytest.mark.parametrize("held", [b"another program's", GA.Key(BOX, CLIENT, SECRET, "invented-refresh").pack()])
def test_an_entry_that_is_there_is_never_overwritten(google, held):
    google.keys.held[NAME] = held
    google.refused("already has an entry named gmail-test-secret")
    assert google.keys.held == {NAME: held} and google.asked == [] and google.way.wanted == []


@pytest.mark.parametrize("typed", [["", SECRET], [CLIENT, ""], [CLIENT + " x", SECRET], [CLIENT, "a\u00e9" * 10],
                                   ["short", SECRET], [CLIENT, "x" * 300]])
def test_what_is_typed_must_look_like_an_app(google, typed):
    google.typed = typed
    google.refused("does not look like the client id and client secret")
    assert google.browser.pages == [] and google.way.wanted == []
    assert not [t for t in typed if len(t) > 5 and t in " ".join(google.written)]


def _state(query: str) -> str:
    return dict(parse_qsl(query))["state"]


ANSWERS = {
    "wrong state": (lambda q: [q.replace("state=", "state=x")], "does not belong to this sign-in"),
    "no state": (lambda q: ["code=invented-code"], "does not belong to this sign-in"),
    "an empty state": (lambda q: ["state=&code=invented-code"], "does not belong to this sign-in"),
    "two states": (lambda q: [f"{q}&state={_state(q)}"], "does not belong to this sign-in"),
    "two codes": (lambda q: [f"{q}&code=other"], "does not belong to this sign-in"),
    "the owner said no": (lambda q: [f"state={_state(q)}&error=access_denied"], "Google gave no access"),
    "an error and a code": (lambda q: [f"{q}&error=x"], "Google gave no access"),
    "no code": (lambda q: [f"state={_state(q)}"], "the answer held no code"),
    "a broken code": (lambda q: [f"state={_state(q)}&code=a%0d%0ab"], "the answer held no code"),
    "a broken escape": (lambda q: [f"{q}&x=%zz"], "does not belong to this sign-in"),
    "too many values": (lambda q: [q + "&x=1" * 20], "does not belong to this sign-in"),
    "not an answer": (lambda q: ["x"], "does not belong to this sign-in"),
}


@pytest.mark.parametrize("what", ANSWERS)
def test_an_answer_that_is_not_right_ends_the_sign_in(google, what):
    google.browser.back, words = ANSWERS[what]
    google.refused(words)
    assert google.browser.said == [(400, GS.REFUSED)]
    assert google.way.wanted == []                                   # no code was sent to Google
    _nothing_kept(google)


def test_an_answer_is_read_as_a_browser_writes_it():
    """Google's codes hold a slash, which may or may not be written as an escape."""
    for code in ("4/0Ab+c", "4%2F0Ab%2Bc", "4%2f0Ab%2bc"):
        assert GS._judge(f"state=s&code={code}&scope=https://www.googleapis.com/auth/gmail.readonly", "s") == "4/0Ab+c"


def test_a_second_answer_reaches_nobody(google):
    google.browser.back = lambda q: [q, q, q.replace("code=", "code=other"), f"state={_state(q)}&error=access_denied"]
    assert google.sign_in() == 0
    assert [s for s, _ in google.browser.said] == [200, 410, 410, 410]
    assert len(google.signin.forms("/token")) == 1 and len(google.signin.alive) == 1
    here = dict(parse_qsl(urlsplit(google.browser.pages[0]).query))["redirect_uri"]
    with pytest.raises(OSError):                                     # and afterwards nobody listens
        google.browser.get(f"{here}/?state=x&code=y")


def test_a_right_answer_after_a_wrong_one_comes_too_late(google):
    google.browser.back = lambda q: ["state=x&code=y", q]
    google.refused("does not belong to this sign-in")
    assert [s for s, _ in google.browser.said] == [400, 410] and google.signin.requests == []


def test_the_sign_in_waits_only_so_long(google, monkeypatch):
    monkeypatch.setattr(GS, "LIMIT_S", 0.3)
    google.browser.back = lambda q: []
    start = time.monotonic()
    with pytest.raises(GS.SignInRefused, match="no answer came in time"):
        GS.ask(CLIENT, google.written.append, open_page=google.browser, limit_s=GS.LIMIT_S)
    assert time.monotonic() - start < 10
    assert inspect.signature(GS.ask).parameters["limit_s"].default == 300.0


def test_the_address_of_the_page_is_shown_only_when_no_browser_opens(google):
    google.sign_in()
    assert not [w for w in google.written if CLIENT in w or "https://" in w]

    def none(page: str) -> bool:
        google.browser(page)
        return False
    GS.ask(CLIENT, google.written.append, open_page=none)
    assert google.written[-1] == google.browser.pages[-1]


GIVEN = {
    "a wider scope": ({"scope": WIDER}, "another access than reading mail only"),
    "another scope": ({"scope": "https://www.googleapis.com/auth/gmail.modify"}, "another access than reading"),
    "no scope named": ({"scope": None}, "another access than reading mail only"),
    "the scope twice": ({"scope": f"{GA.SCOPE} {GA.SCOPE}"}, "another access than reading mail only"),
    "no lasting access": ({"lasting": False}, "no access that lasts"),
}


@pytest.mark.parametrize("what", GIVEN)
def test_an_access_that_is_not_the_approved_one_is_ended_at_once(google, what):
    changes, words = GIVEN[what]
    for name, value in changes.items():
        setattr(google.signin, name, value)
    google.refused(words)
    ended = google.signin.forms("/revoke")
    assert len(ended) == 1, "the access was not ended"
    assert ended[0]["token"].startswith("invented-refresh" if google.signin.lasting else "invented-access")
    assert google.mail.requests == []                                # not even the mailbox was asked for
    _nothing_kept(google)
    assert "The access Google had just given is ended again." in google.written


PROFILES = {
    "another mailbox": (lambda g: setattr(g.mail, "address", "other.box@example.com"), "for another mailbox"),
    "no answer": (lambda g: setattr(g.mail, "answer", lambda p, q: error(500)), "did not say which mailbox"),
    "no address": (lambda g: setattr(g.mail, "answer", lambda p, q: (200, b"{}")), "for another mailbox"),
    "refused": (lambda g: setattr(g.mail, "answer", lambda p, q: error(403)), "did not say which mailbox"),
}


@pytest.mark.parametrize("what", PROFILES)
def test_google_must_name_the_address_of_the_setting(google, what):
    prepare, words = PROFILES[what]
    prepare(google)
    google.refused(words)
    assert [p.split("?")[0] for p in google.mail.paths()] == ["profile"] and len(google.signin.forms("/revoke")) == 1
    _nothing_kept(google)
    assert "other.box" not in " ".join(google.written)


@pytest.mark.parametrize("what", ["ended", "paused", "an entry appeared"])
def test_what_changed_while_the_owner_signed_in_counts(google, what):
    change = {"ended": lambda: google.cx.revoke(google.version), "paused": lambda: google.cx.account(CHIEF, False),
              "an entry appeared": lambda: google.keys.write(NAME, b"another program's")}[what]
    google.browser.meanwhile = change
    google.refused("the entry has changed" if what == "an entry appeared" else "there is no approved connection")
    if what == "an entry appeared":
        assert google.keys.held.pop(NAME) == b"another program's"
    assert len(google.signin.forms("/revoke")) == 1
    _nothing_kept(google)


def test_an_access_that_cannot_be_stored_is_ended_too(google, monkeypatch):
    google.keys.broken = "write"
    google.refused("did not store the key")
    _nothing_kept(google)
    google.keys.broken = ""
    google.asked.clear()
    with google.cx.db() as s:                                        # and when the record of it fails
        kind = type(s)
    monkeypatch.setattr(kind, "commit", lambda self: (_ for _ in ()).throw(RuntimeError("no disk")))
    with pytest.raises(RuntimeError, match="no disk"):
        google.sign_in()
    monkeypatch.undo()
    assert google.keys.held == {} and google.signin.alive == set() and len(google.signin.forms("/revoke")) == 2


def test_when_even_that_fails_the_operator_is_told_what_to_do_by_hand(google):
    google.signin.scope = WIDER
    google.signin.answer = lambda path, form: (500, b"{}") if path == "/revoke" else None
    google.refused("another access than reading mail only")
    told = " ".join(google.written)
    assert "could not be ended" in told and "opens their Google account" in told and google.keys.held == {}


REDEEMED = {
    "the code is refused": ((400, b'{"error":"invalid_grant"}'), "refused the client id, the client secret or"),
    "the app is unknown": ((401, b'{"error":"invalid_client"}'), "refused the client id"),
    "a server error": ((503, b""), "did not answer as expected"), "too many": ((429, b"{}"), "did not answer"),
    "a redirect": ((302, b"{}"), "did not answer as expected"), "no JSON": ((200, b"<html>"), "did not answer"),
    "a list": ((200, b"[]"), "did not answer as expected"), "no token": ((200, b"{}"), "did not answer as expected"),
    "a broken token": ((200, b'{"access_token":"a\\r\\nb"}'), "did not answer as expected"),
    "too much": ((200, b'{"access_token":"a","x":"' + b"y" * 70_000 + b'"}'), "did not answer as expected"),
}


@pytest.mark.parametrize("what", REDEEMED)
def test_an_answer_of_the_sign_in_service_that_is_no_access_keeps_nothing(google, what):
    reply, words = REDEEMED[what]
    google.signin.answer = lambda path, form: reply
    google.refused(words)
    assert google.keys.held == {} and google.events() == [] and len(google.signin.requests) == 1     # one try
    assert "nothing was stored" in google.written[-1] and set(google.way.wanted) == {(SIGN_IN_HOST, 443)}


# ---------- the renewal ----------

def test_the_access_is_renewed_a_minute_before_it_ends_and_kept_in_memory_only(signed):
    held, first = dict(signed.keys.held), len(signed.signin.given)
    signed.live.sync(signed.sid)
    signed.now += 3599 - 61
    signed.live.sync(signed.sid)
    assert len(signed.renewals()) == 1                               # one access token for all of it
    signed.now += 2
    signed.live.sync(signed.sid)
    assert len(signed.renewals()) == 2 and len(signed.signin.given) == first + 2
    assert set(signed.renewals()[0]) == {"grant_type", "refresh_token", "client_id", "client_secret"}
    assert signed.keys.held == held                                  # the entry is only read
    assert {(m, t) for m, t, _, f in signed.signin.requests} == {("POST", "/token")}
    assert signed.mail.requests[-1][2]["Authorization"] == f"Bearer {signed.signin.given[-1]}"


def _words(g, status: int, words: str, reason: str) -> None:
    r = g.live.ms.sync(g.sid)
    assert r.status_code == status, r.text
    assert g.live.reason() == reason
    assert words in r.json()["detail"], r.text


def _status(g) -> dict:
    r = g.live.ms.as_(OWNER).get(f"{MINE}/{g.sid}/sync")
    assert r.status_code == 200
    return r.json()["mail_provider"]


@pytest.mark.parametrize("answer", ["invalid_grant", "invalid_client", "deleted_client", "disabled_client",
                                    "unauthorized_client", "admin_policy_enforced"])
def test_an_ended_access_is_said_as_such(signed, answer):
    signed.live.sync(signed.sid)
    signed.now += 7200
    signed.signin.answer = lambda path, form: (400, json.dumps({"error": answer, "error_description": SECRET}).encode())
    asked = len(signed.mail.requests)
    _words(signed, 503, "the access to the mailbox has ended or is refused, and a new sign-in is needed",
           "provider_denied")
    assert (_status(signed)["status"], _status(signed)["problem"]) == ("down", "provider_denied")
    assert len(signed.mail.requests) == asked and signed.live.records() != {}        # nothing asked, nothing lost


@pytest.mark.parametrize("fault", ["server error", "nobody answers", "too many", "malformed"])
def test_a_network_fault_is_not_an_ended_access(signed, fault):
    replies = {"server error": (503, b""), "too many": (429, b"{}"), "malformed": (200, b"{}")}
    if fault == "nobody answers":
        with socket.socket() as s:                                   # a port nobody listens on
            s.bind(("127.0.0.1", 0))
            signed.way.signin = s.getsockname()[1]
    else:
        signed.signin.answer = lambda path, form: replies[fault]
    _words(signed, 503, "the mail provider is unavailable; nothing was synced", "provider_unavailable")
    assert _status(signed)["status"] == "down" and "problem" not in _status(signed)
    signed.way.signin, signed.signin.answer = signed.signin.port, lambda path, form: None
    assert signed.live.sync(signed.sid)["stored"] == 1               # the same key works again


@pytest.mark.parametrize("where", ["the mail", "the renewal"])
@pytest.mark.parametrize("which, fault", [("another root", "no root certificate"), ("ended", "has ended"),
                                          ("another name", "for another host name")])
def test_a_certificate_that_is_not_trusted_is_said_as_such(signed, certificates, where, which, fault):  # noqa: F811
    kinds = {"another name": "right", "ended": "the sign-in, ended"} if where == "the renewal" else {}
    other = FakeGmail(BOX, certificates.contexts[kinds.get(which, which)])
    try:
        setattr(signed.way, "port" if where == "the mail" else "signin", other.port)
        _words(signed, 503, "the certificate of the mail provider is not trusted on this computer, so nothing was sent "
                            "to it", "provider_certificate")
        assert _status(signed)["problem"] == "provider_certificate"
        signed.access.use_key(NAME)
        with pytest.raises(MP.CertificateNotTrusted) as e:
            signed.provider.changes(BOX, "gh1.1")
        assert fault in e.value.fault and other.requests == []
    finally:
        other.close()


def test_an_ended_access_in_the_middle_keeps_the_committed_pages(signed):
    signed.live.deliver("reply_quoting")
    signed.provider.page_size = 1
    signed.mail.answer = lambda p, q: error(401) if p == "messages" and "pageToken" in q else None
    r = signed.live.ms.sync(signed.sid)
    assert r.status_code == 503 and "a new sign-in is needed; committed pages are kept" in r.json()["detail"]
    assert len(signed.live.records()) == 1


def test_a_renewal_that_gives_more_than_was_approved_is_not_used(signed):
    signed.signin.scope = WIDER
    _words(signed, 503, "a new sign-in is needed", "provider_denied")
    assert signed.live.records() == {}
    signed.signin.scope = None                                       # not named: as before
    assert signed.live.sync(signed.sid)["stored"] == 1


@pytest.mark.parametrize("lasts", [0, -1, "3599", None, True, 10 ** 9, 1.5])
def test_a_renewal_must_say_how_long_it_lasts(signed, lasts):
    signed.signin.expires_in = lasts
    signed.access.use_key(NAME)
    with pytest.raises(MP.ProviderMalformed):
        signed.access()


ENTRIES = {
    "deleted": lambda k: k.held.clear(), "another program's": lambda k: k.held.update({NAME: b"another program's"}),
    "for another mailbox": lambda k: k.held.update(
        {NAME: GA.Key("other.box@example.com", CLIENT, SECRET, "invented-refresh").pack()}),
}


@pytest.mark.parametrize("what", ENTRIES)
def test_without_the_right_entry_the_access_ends_at_once(signed, what):
    signed.live.sync(signed.sid)                                     # an access token is in memory
    asked = len(signed.signin.requests), len(signed.mail.requests)
    ENTRIES[what](signed.keys)
    _words(signed, 503, "a new sign-in is needed", "provider_denied")
    assert (len(signed.signin.requests), len(signed.mail.requests)) == asked


def test_a_new_entry_is_not_served_with_the_old_access_token(signed):
    signed.access.use_key(NAME)
    old = signed.access()
    signed.signin.alive.add("invented-refresh-new")
    signed.keys.held[NAME] = GA.Key(BOX, CLIENT, SECRET, "invented-refresh-new").pack()
    assert signed.access() != old and signed.renewals()[-1]["refresh_token"] == "invented-refresh-new"


def test_a_store_that_cannot_be_read_is_an_outage_and_no_new_sign_in(signed):
    signed.keys.broken = "read"
    _words(signed, 503, "the mail provider is unavailable", "provider_unavailable")


def test_the_name_of_the_key_is_that_of_the_approval_in_use(signed):
    """Not a fixed one: another approval with another name finds no key, and without an approval no key is read."""
    signed.live.sync(signed.sid)
    v = signed.live.approve(secret_ref="another-secret")
    _words(signed, 503, "a new sign-in is needed", "provider_denied")
    signed.cx.revoke(v)
    _words(signed, 503, "no approval in use", "connection_not_in_use")
    done = []
    signed.access.use_key(NAME)
    t = threading.Thread(target=lambda: done.append(pytest.raises(MP.AccessDenied, signed.access)))
    t.start()                                                        # what one request is told holds for no other
    t.join()
    assert len(done) == 1


def test_two_requests_at_once_renew_once(signed):
    def ask() -> None:
        signed.access.use_key(NAME)
        got.append(signed.access())
    got: list[str] = []
    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 8 and len(set(got)) == 1 and len(signed.renewals()) == 1


# ---------- the end of the access ----------

@pytest.mark.parametrize("first", ["in use", "revoked"])
def test_withdraw_ends_the_access_at_google_and_deletes_the_entry(signed, first):
    if first == "revoked":
        signed.cx.revoke(signed.version)
    [refresh] = signed.signin.alive
    assert signed.withdraw() == 0
    assert signed.signin.forms("/revoke") == [{"token": refresh}] and signed.signin.alive == set()
    assert signed.keys.held == {}
    assert signed.written[-2:] == ["The access is ended at Google.", f"The entry {NAME} is deleted."]
    event = signed.events()[-1]
    assert (event.action, event.actor_id, event.actor_kind) == ("connector_version.access_ended", None, "operator")
    assert event.detail == {"connector": "mail", "version": 1, "digest": signed.version["digest"]}
    if first == "in use":
        _words(signed, 503, "a new sign-in is needed", "provider_denied")
    with pytest.raises(LA.Refused, match="no stored access"):
        signed.withdraw()


@pytest.mark.parametrize("fault", ["nobody answers", "server error", "certificate"])
def test_when_google_cannot_be_reached_the_operator_is_told_and_can_try_again(signed, certificates, fault):  # noqa: F811
    held, other = dict(signed.keys.held), None
    if fault == "server error":
        signed.signin.answer = lambda path, form: (500, b"{}")
    elif fault == "certificate":
        other = FakeSignIn(certificates.contexts["another root"])
        signed.way.signin = other.port
    else:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            signed.way.signin = s.getsockname()[1]
    assert signed.withdraw() == 1
    told = signed.written[-1]
    for words in ("could not be reached", "opens their Google account", "Credential Manager", NAME, "Try again later"):
        assert words in told
    assert ("no root certificate" in told) == (fault == "certificate")
    assert signed.keys.held == held and len(signed.events()) == 1
    if other is not None:
        other.close()
        assert other.requests == []
    signed.way.signin, signed.signin.answer = signed.signin.port, lambda path, form: None
    assert signed.withdraw() == 0 and signed.keys.held == {}


def test_an_access_google_no_longer_knows_is_deleted_here(signed):
    signed.signin.alive.clear()
    assert signed.withdraw() == 0
    assert signed.keys.held == {} and "Google had already ended the access." in signed.written


@pytest.mark.parametrize("held", [b"another program's",
                                  GA.Key("other.box@example.com", CLIENT, SECRET, "invented-refresh").pack()])
def test_withdraw_touches_no_other_entry(signed, held):
    signed.keys.held = {NAME: held, "another-name": GA.Key(BOX, CLIENT, SECRET, "x").pack()}
    before = dict(signed.keys.held)
    with pytest.raises(LA.Refused, match="no stored access"):
        signed.withdraw()
    assert signed.keys.held == before and signed.signin.forms("/revoke") == []


# ---------- check-google ----------

def test_check_google_checks_both_hosts_and_sends_nothing(google):
    assert LA.check_google(google.written.append) == 0
    assert google.written == [f"{h}: certificate and host name are in order." for h in HOSTS]
    assert google.way.wanted == [(h, 443) for h in HOSTS]
    assert (google.signin.requests, google.mail.requests, google.asked) == ([], [], [])


@pytest.mark.parametrize("which, fault", [
    ("another root", "leads to no root certificate that this computer trusts"), ("ended", "the certificate has ended"),
    ("another name", "the certificate is for another host name"), ("nobody", "no encrypted connection"),
    ("plain", "no encrypted connection")])
def test_check_google_names_the_fault(google, certificates, which, fault):  # noqa: F811
    other = FakeGmail(BOX, certificates.contexts.get(which))
    if which == "nobody":
        other.close()
    google.way.port = other.port
    try:
        assert LA.check_google(google.written.append) == 1
    finally:
        if which != "nobody":
            other.close()
    assert google.written[0].startswith(f"{HOST}: ") and fault in google.written[0]
    assert google.written[1] == f"{SIGN_IN_HOST}: certificate and host name are in order."
    assert not [r for r in other.requests if r[0] in ("GET", "POST")]


# ---------- the commands ----------

COMMANDS = ("check-google", "sign-in", "withdraw")


@pytest.mark.parametrize("command", COMMANDS)
def test_the_commands_work_in_demo_mode_with_the_settings_file_only(named, way, monkeypatch, capsys, command):  # noqa: F811
    monkeypatch.setattr("qms_os.db.make_engine", lambda *a, **k: pytest.fail("a database was opened first"))
    monkeypatch.setattr(getpass, "getpass", lambda *a, **k: pytest.fail("a secret was asked for first"))
    env = named(BOX)
    for mode in ({}, {"QMS_MODE": "operational"}, {"QMS_MODE": "test"}, {"QMS_MODE": "live"}):
        for name in ("QMS_MODE", LV.LIVE_MAILBOX_ENV):
            monkeypatch.delenv(name, raising=False)
        for k, v in (env | mode).items():
            monkeypatch.setenv(k, v)
        assert CLI.main([command]) == 1
    monkeypatch.setenv("QMS_MODE", "demo")
    monkeypatch.delenv(LV.LIVE_MAILBOX_ENV)
    assert CLI.main([command]) == 1
    out = capsys.readouterr()
    assert "demo mode" in out.err and LV.LIVE_MAILBOX_ENV in out.out and BOX not in out.out + out.err
    assert way.wanted == []


@pytest.mark.parametrize("command", COMMANDS)
def test_the_commands_take_nothing_as_an_argument(command, capsys):
    for more in ([CLIENT], ["--client-secret", "x"], ["--client-id=x"]):
        with pytest.raises(SystemExit) as e:
            CLI.main([command, *more])
        assert e.value.code == 2
    capsys.readouterr()


def test_the_commands_end_to_end_on_the_command_line(google, named, monkeypatch, capsys):  # noqa: F811
    """``run`` as ``python -m qms_os.mail`` calls it: the secrets come from ``getpass`` only."""
    env = {**named(BOX), "QMS_MODE": "demo"}
    typed = iter([CLIENT, SECRET])
    monkeypatch.setattr(getpass, "getpass", lambda prompt: next(typed))
    monkeypatch.setattr(LA, "sign_in", lambda *a, _real=LA.sign_in, **k: _real(
        *a, **k, ask=lambda c, w: GS.ask(c, w, open_page=google.browser)))
    known = {"write": print, "maker": google.cx.db, "keys": google.keys}
    assert [LA.run(c, env, **known) for c in COMMANDS] == [0, 0, 0]
    assert LA.run("withdraw", env, **known) == 1
    out = capsys.readouterr().out
    assert out.endswith("Refused: this Windows user has no stored access to the test mailbox.\n")
    for leak in (BOX, CLIENT, SECRET, "invented"):
        assert leak not in out


def test_the_key_needs_windows_also_for_the_commands(named, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(KS, "sys", SimpleNamespace(platform="linux"))
    env = {**named(BOX), "QMS_MODE": "demo"}
    assert [LA.run(c, env) for c in ("sign-in", "withdraw")] == [1, 1]
    assert capsys.readouterr().out.count("this is not Windows") == 2


def test_a_window_that_shows_what_is_typed_is_refused(monkeypatch):
    def shows(prompt):
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        pytest.fail("the secret was read all the same")
    monkeypatch.setattr(getpass, "getpass", shows)
    with pytest.raises(LA.Refused, match="cannot hide what is typed"):
        LA.typed_secret("x")


def test_the_commands_can_ask_for_an_approval_but_can_give_none():
    names = _imports(API / "qms_os" / "mail" / "live_access.py", "qms_os.mail.live_access")
    forbidden = [f for f in FORBIDDEN_QMS if "connectors" not in f]
    assert not [n for n in names if any(n == f or n.startswith(f + ".") for f in forbidden)]
    assert {n for n in names if n.startswith("qms_os.connectors")} == {"qms_os.connectors", "qms_os.connectors.gate"}
    assert LA.ENTITY == ENTITY
    assert set(vars(gate.Version(1, 1, "", ""))) == {"id", "number", "digest", "key_name"}   # never the version itself
    for module in (GA, GS, KS, LA):
        source = inspect.getsource(module)
        assert not [w for w in ("os.environ", "getenv", "open(", "logging", "print(") if w in source.replace(
            "webbrowser.open,", "")], module


# ---------- what leaks ----------

def _everything_stored(g) -> str:
    with g.cx.db() as s:
        return "\n".join(repr(tuple(row)) for t in Base.metadata.sorted_tables for row in s.execute(select(t)))


def test_no_token_code_or_secret_gets_out(google, certificates, caplog, capfd):  # noqa: F811
    texts: list[str] = []
    with caplog.at_level(logging.DEBUG):
        google.signin.scope = WIDER
        google.refused("another access")
        google.signin.scope = GA.SCOPE
        google.browser.back = ANSWERS["wrong state"][0]
        google.asked.clear()
        google.refused("does not belong")
        google.browser.back = lambda q: [q, q]
        google.asked.clear()
        assert google.sign_in() == 0
        google.use()
        texts.append(google.live.ms.sync(google.sid).text)
        google.now += 7200
        for reply in ((400, json.dumps({"error": "invalid_grant", "error_description": SECRET}).encode()), (500, b"x"),
                      (200, SECRET.encode()), (302, b"{}")):
            google.signin.answer = lambda path, form, r=reply: r
            texts += [google.live.ms.sync(google.sid).text,
                      google.live.ms.as_(OWNER).get(f"{MINE}/{google.sid}/sync").text]
        google.signin.answer = lambda path, form: (500, SECRET.encode())
        assert google.withdraw() == 1
        google.signin.answer = lambda path, form: None
        assert google.withdraw() == 0
        for who in (IT, CHIEF, ORG, OTHER):
            texts += [google.live.ms.as_(who).get(p).text for p in ("/api/v1/connections", "/api/v1/mail-sync/status",
                                                                    "/api/v1/admin/connectors/mail")]
    out = capfd.readouterr()
    secret = [CLIENT, SECRET, *google.signin.given]
    for _, _, _, form in google.signin.requests:
        secret += [form[k] for k in ("code", "code_verifier", "refresh_token", "token") if k in form]
    secret += [dict(parse_qsl(urlsplit(p).query))["state"] for p in google.browser.pages]
    assert len(set(secret)) > 12 and SECRET in secret
    for text in (*texts, *google.written, _everything_stored(google), caplog.text, out.out, out.err):
        for leak in (*secret, "invented-", "Bearer "):
            assert leak not in text
    for text in (*google.written, caplog.text, out.out, out.err):
        assert "live.box" not in text


def test_an_error_that_is_not_caught_names_nothing(signed, certificates):  # noqa: F811
    """What is raised, with everything it was raised from, for each kind of answer."""
    def chain(e: BaseException | None) -> str:
        return "" if e is None else f"{e!r} {e.args}" + chain(e.__cause__ or e.__context__)
    raised, refresh = [], next(iter(signed.signin.alive))
    signed.access.use_key(NAME)
    for reply in ((400, json.dumps({"error": "invalid_grant", "x": SECRET}).encode()), (500, SECRET.encode()),
                  (429, SECRET.encode()), (404, SECRET.encode()), (200, SECRET.encode()),
                  (200, json.dumps({"access_token": SECRET, "expires_in": SECRET}).encode())):
        signed.signin.answer = lambda path, form, r=reply: r
        for ask in (signed.access, lambda: GA.end(refresh),
                    lambda: GA.redeem(CLIENT, SECRET, "a-code", "b-code", "r")):
            try:
                ask()
            except (MP.ProviderUnavailable, MP.ProviderMalformed) as e:
                raised.append(chain(e))
    assert len(raised) > 12
    for text in raised:
        for leak in (SECRET, CLIENT, refresh, "a-code", "b-code", BOX):
            assert leak not in text


# ---------- kept mutations: each check taken out of the source, and the test above that must fail ----------
# The test must fail at its own assertion, in the words given: a crash is not a catch (R-168).

MUTATIONS = {
    "a wider scope is taken": (
        (LA, "_checked"), "granted.scope != GA.SCOPE", "GA.SCOPE not in (granted.scope or '')",
        test_an_access_that_is_not_the_approved_one_is_ended_at_once, {"what": "a wider scope"}, "DID NOT RAISE"),
    "the scope is not looked at": (
        (LA, "_checked"), "granted.scope != GA.SCOPE", "False",
        test_an_access_that_is_not_the_approved_one_is_ended_at_once, {"what": "no scope named"}, "DID NOT RAISE"),
    "a wider scope is taken at a renewal": (
        (GA, "Access"), 'body.get("scope", SCOPE) != SCOPE', "False",
        test_a_renewal_that_gives_more_than_was_approved_is_not_used, {}, "assert 200 == 503"),
    "the address is not compared": (
        (LA, "_checked"), ".confirm_mailbox()", "",
        test_google_must_name_the_address_of_the_setting, {"what": "another mailbox"}, "DID NOT RAISE"),
    "the state is not compared": (
        (GS, "_judge"), 'not hmac.compare_digest(given.get("state", "").encode(), state.encode())', "False",
        test_an_answer_that_is_not_right_ends_the_sign_in, {"what": "wrong state"}, "DID NOT RAISE"),
    "a second answer is taken": (
        (GS, "_handler"), "if not first.acquire(blocking=False):", "if False:",
        test_a_second_answer_reaches_nobody, {}, "assert .*200, 200"),
    "the approval is not asked": (
        (gate, "approved_for"), "v and c and _names(c, spec, mailbox)", "v and c",
        test_the_approval_must_name_exactly_this_access, {"what": "another address"}, "DID NOT RAISE"),
    "a connection that is only proposed is enough": (
        (CS, "approved"), "v.status == APPROVED and v.digest == digest(v)\n                 "
                          "and A.evaluate(s, org, v, at).state in (APPROVED, A.ACTIVE)", "v.status != 'revoked'",
        test_without_an_approved_connection_nobody_is_even_asked, {"what": "only proposed"}, "DID NOT RAISE"),
    "a paused connection is enough": (
        (CS, "approved"), "in (APPROVED, A.ACTIVE)", "in (APPROVED, A.ACTIVE, A.PAUSED)",
        test_without_an_approved_connection_nobody_is_even_asked, {"what": "paused"}, "DID NOT RAISE"),
    "the approval is not asked again": (
        (LA, "sign_in"), "v = _approved(s, mailbox)", "v = gate.live_versions(s, mailbox)[0]",
        test_what_changed_while_the_owner_signed_in_counts, {"what": "ended"}, "DID NOT RAISE"),
    "an access that is not kept is not ended": (
        (LA, "sign_in"), "_end(granted, write)", "pass",
        test_an_access_that_is_not_the_approved_one_is_ended_at_once, {"what": "a wider scope"},
        "the access was not ended"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_mutation_a_check_that_is_missing_is_caught(name, request, monkeypatch):
    (module, what), old, new, test, values, failure = MUTATIONS[name]
    given = values | {p: request.getfixturevalue(p) for p in inspect.signature(test).parameters if p not in values}
    _changed(monkeypatch, module, what, old, new)
    if module is gate:
        monkeypatch.setattr(LA.gate, what, getattr(gate, what))
    if module is GA and "signed" in given:                           # the source of the token is made anew
        g = given["signed"]
        g.access = GA.Access(BOX, g.keys, clock=lambda: g.now)
        g.provider = GL.GmailLiveProvider(BOX, g.access)
        g.provider.use_key = g.access.use_key
        g.live.ms.app.state.mail = MP.MailProviderRegistry([g.provider], live_mailbox=BOX)
    if module is CS:
        monkeypatch.setattr(gate, what, getattr(CS, what))
    with pytest.raises((AssertionError, pytest.fail.Exception), match=failure):
        test(**given)


def test_every_test_here_stays_on_this_computer():
    """The one way out of these tests leads to 127.0.0.1, and Google's page is opened by nobody."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    calls = [ast.unparse(n.args[0]) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "real"]
    assert sorted(calls) == ["('127.0.0.1', port)", "address"]
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and ast.unparse(n) == "webbrowser.open"]


def test_only_two_faults_have_words_of_their_own_and_both_are_known_reasons():
    assert set(MS.PLAIN) == {"provider_denied", "provider_certificate"} and set(MS.PLAIN) <= set(MS.REFUSAL_REASONS)
