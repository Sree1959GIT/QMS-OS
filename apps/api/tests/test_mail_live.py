"""The live setting of the Gmail adapter and its limits (MVP-4 slice 14c, part 1; ADR 0012 (4); R-131, R-170). **Mode
``test``: nothing here reaches a live mailbox or connects outside this computer.** The adapter speaks to an HTTPS
stand-in on 127.0.0.1 (``gmail_fake.py``), whose certificate is made during the test. Tokens are invented, addresses are
under ``example.com``, messages are the synthetic fixtures.

Only these tests can point the adapter there: they replace ``socket.create_connection`` and the root certificates. What
the adapter asks for (host, port, certificate, host name) stays what it is.

Sections: the setting; proposals and scopes; the way out; the approval; what leaks; kept mutations."""
from __future__ import annotations

import ast
import inspect
import json
import logging
import os
import socket
import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from connection_support import CHIEF, CONFIG, IT, ORG, OTHER, Connections, set_clock, set_up
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from gmail_fake import FakeGmail, error
from sqlalchemy import delete, select
from test_gmail_adapter import Post
from test_mail_sync import FORBIDDEN_QMS, MINE, OWNER, _imports, make_ms
from test_mail_sync import ORG as SCOPES
from test_model_approval import _changed

from qms_os import main
from qms_os.connectors import gate
from qms_os.connectors import service as CS
from qms_os.mail import fixtures as F
from qms_os.mail import gmail as G
from qms_os.mail import gmail_live as GL
from qms_os.mail import live as LV
from qms_os.mail import provider as MP
from qms_os.models import AuditEvent, MailSyncBatch, PlatformPermission, User
from qms_os.policy import Mode
from qms_os.providers.contract import EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError

API = Path(__file__).resolve().parents[1]
BOX = "live.box@example.com"
TOKEN = "invented-token-of-the-test.0123456789_abc"
HOST, HOSTS = "gmail.googleapis.com", ["gmail.googleapis.com", "oauth2.googleapis.com"]
LIVE = {"provider": "gmail", "mode": "live", "mailbox": BOX, "scopes": ["gmail.readonly"], "egress_hosts": HOSTS,
        "secret_ref": "gmail-test-secret"}


# ---------- the setting ----------

@pytest.fixture
def named(tmp_path, monkeypatch):
    """Writes the file of the setting and gives the environment that names it."""
    if LV.git_work_tree_of(tmp_path) is not None:                    # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(LV, "git_work_tree_of", lambda _p: None)

    def write(content: bytes | str) -> dict[str, str]:
        path = tmp_path / "live-mailbox.txt"
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return {LV.LIVE_MAILBOX_ENV: str(path)}
    return write


@pytest.mark.parametrize("content", [BOX, BOX + "\n", BOX + "\r\n"])
def test_the_file_holds_one_address(named, content):
    assert LV.live_mailbox(Mode.DEMO, named(content)) == BOX
    assert LV.live_mailbox(Mode.DEMO, {}) is None


def _refused(mode: Mode, env: dict[str, str], *secret: str) -> str:
    with pytest.raises(ProviderConfigError) as e:
        LV.live_mailbox(mode, env)
    shown = f"{e.value} {e.value.args}"
    for word in (*secret, *(v for v in env.values() if len(v) > 3)):
        assert word not in shown
    assert e.value.__suppress_context__ or e.value.__context__ is None
    return str(e.value)


@pytest.mark.parametrize("mode", [Mode.TEST, Mode.OPERATIONAL])
def test_the_setting_is_refused_outside_demo_mode(named, mode):
    assert "demo mode only" in _refused(mode, named(BOX), BOX)
    assert "demo mode only" in _refused(mode, {LV.LIVE_MAILBOX_ENV: ""})     # set at all is enough


@pytest.mark.parametrize("content", [
    f"{BOX}\nother.box@example.com", f"{BOX}\nother.box@example.com\n", f"{BOX}, other.box@example.com",
    f"{BOX} other.box@example.com", f"{BOX};other.box@example.com", f"{BOX}\n\n", f"\n{BOX}", f" {BOX}", f"{BOX} "],
    ids=["two lines", "two lines and an end", "comma", "space", "semicolon", "empty line", "line before",
         "space before", "space after"])
def test_a_second_address_is_refused(named, content):
    assert "exactly one plain" in _refused(Mode.DEMO, named(content), "live.box", "other.box")


@pytest.mark.parametrize("content", [
    "", "\n", "*@example.com", "live.*@example.com", "live.box@*.example.com", "live.box@*", "example.com",
    "@example.com", "live.box", "live.box@", "live.box@localhost", "Live.Box@example.com", "live.box@Example.com",
    "Live Box <live.box@example.com>", "<live.box@example.com>", "mailto:live.box@example.com", "live..box@example.com",
    ".live@example.com", "live.@example.com", "live.box@example..com", "live.box@-example.com", "live.box@example.com.",
    "live.box@192.0.2.1", "a@b@example.com", "live.box@fixture-org.example", "live.box@b.example", "# comment",
    "l\u00efve.box@example.com", "live.box@ex\u0430mple.com", "a" * 65 + "@example.com", "a@" + "b." * 100 + "com",
    BOX.encode("utf-16"), b"\xef\xbb\xbf" + BOX.encode(), BOX.encode() + b"\0", b"\xff\xfe"])
def test_anything_but_one_plain_address_is_refused(named, content):
    assert "exactly one plain" in _refused(Mode.DEMO, named(content), "live.box", "example.com", "fixture-org")


def test_the_file_must_be_there_and_named_in_full(named, tmp_path):
    named(BOX)
    for value in (str(tmp_path / "none.txt"), str(tmp_path), str(tmp_path / "x\0y")):
        assert "missing or unreadable" in _refused(Mode.DEMO, {LV.LIVE_MAILBOX_ENV: value})
    for value in ("", "live-mailbox.txt", "./live-mailbox.txt"):
        assert "absolute path" in _refused(Mode.DEMO, {LV.LIVE_MAILBOX_ENV: value})


def test_the_file_must_be_outside_the_repository(tmp_path):
    (tmp_path / "tree" / ".git").mkdir(parents=True)
    path = tmp_path / "tree" / "live-mailbox.txt"
    path.write_text(BOX)
    assert "outside every Git work tree" in _refused(Mode.DEMO, {LV.LIVE_MAILBOX_ENV: str(path)}, BOX)


def _start(engine, env: dict[str, str], mode: str = "demo"):
    return main.create_app(engine=engine, mode=mode, auth_key=os.urandom(32), env=env)


def test_the_app_reads_the_file_once_at_start(engine, named, monkeypatch):
    env = named(BOX)
    app = _start(engine, env)
    Path(env[LV.LIVE_MAILBOX_ENV]).write_text("other.box@example.com")
    assert app.state.live_mailbox == BOX
    assert _start(engine, {}).state.live_mailbox is None             # nothing is left over from the other application
    env = named(f"{BOX}\nother.box@example.com")
    monkeypatch.setattr(main, "prepare_schema", lambda _e: pytest.fail("the database was touched first"))
    for mode in ("demo", "test"):
        with pytest.raises(ProviderConfigError) as e:
            _start(engine, env, mode)
        assert "example.com" not in str(e.value)


def test_no_live_provider_is_offered_at_start_also_not_with_the_setting(engine, named):
    """The first setting alone; the second one, off by default, is in tests/test_mail_sign_in.py (R-171)."""
    app = _start(engine, named(BOX))
    assert app.state.live_mailbox == BOX
    assert app.state.mail.provider().spec == MP.SIMULATED_MAIL
    assert app.state.mail.ids() == [MP.SIMULATED_MAIL_ID]
    assert _start(engine, {}).state.mail.provider().spec == MP.SIMULATED_MAIL


def test_only_the_second_setting_and_the_commands_make_the_live_adapter():
    """Since part 2 (R-171): ``live.py`` when the second setting is on, and the sign-in, to ask which mailbox it is."""
    package = API / "qms_os"
    using = {"gmail_live.py", "live.py", "google_access.py", "live_access.py"}
    for path in package.rglob("*.py"):
        name = "qms_os." + ".".join(path.relative_to(package).with_suffix("").parts)
        assert not any(n.startswith("qms_os.mail.gmail_live") for n in _imports(path, name)) or path.name in using, path
        made = path.read_text(encoding="utf-8").count("GmailLiveProvider(") - (path.name == "gmail_live.py")
        assert made == (path.name in ("live.py", "live_access.py")), path


def test_the_registry_takes_the_live_adapter_for_the_address_of_the_setting_only():
    p = GL.GmailLiveProvider(BOX, lambda: TOKEN)
    assert MP.MailProviderRegistry([p], live_mailbox=BOX).provider() is p
    for address in (None, "other.box@example.com"):
        with pytest.raises(ProviderConfigError, match="only the simulated"):
            MP.MailProviderRegistry([p], live_mailbox=address)
    for spec in (ProviderSpec("gmail", "gmail.readonly", EgressClass.THIRD_PARTY_CLOUD, IntegrationMode.LIVE),
                 ProviderSpec("gmail", "gmail.readonly", EgressClass.LOCAL, IntegrationMode.LIVE, hosts=MP.LIVE_HOSTS),
                 ProviderSpec("gmail", "gmail.modify", EgressClass.THIRD_PARTY_CLOUD, IntegrationMode.LIVE,
                              hosts=MP.LIVE_HOSTS)):
        p.spec = spec
        with pytest.raises(ProviderConfigError, match="only the simulated"):
            MP.MailProviderRegistry([p], live_mailbox=BOX)


# ---------- the stand-in ----------

def _certificate(name: str | None, signer=None, *, days: int = 1, host: str | None = None):
    """A key and a certificate: a root without ``signer``, else one for ``host`` signed by it."""
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name or "stand-in")])
    issuer, signing = (signer[1].subject, signer[0]) if signer else (subject, key)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
         .not_valid_after(now + timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=signer is None, path_length=None), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signing.public_key()), critical=False))
    if signer is None:
        b = b.add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
    else:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(host or HOST)]), critical=False) \
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    return key, b.sign(signing, hashes.SHA256())


def _pem(certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(scope="module")
def certificates(tmp_path_factory):
    """The stand-in's contexts by name, and the one root the adapter is made to trust."""
    folder = tmp_path_factory.mktemp("certificates")
    root, other = _certificate("Test root"), _certificate("Another test root")

    def context(kind: str, pair) -> ssl.SSLContext:
        path = folder / f"{kind}.pem"
        path.write_text(_pem(pair[1]) + pair[0].private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.load_cert_chain(path)
        return c
    contexts = {"right": context("right", _certificate(None, root)),
                "another root": context("another-root", _certificate(None, other)),
                "ended": context("ended", _certificate(None, root, days=-1)),
                "another name": context("another-name", _certificate(None, root, host="oauth2.googleapis.com")),
                "the sign-in, ended": context("sign-in-ended", _certificate(None, root, days=-1, host=HOSTS[1])),
                "a name below": context("a-name-below", _certificate(None, root, host="x.gmail.googleapis.com"))}
    return SimpleNamespace(contexts=contexts, root=_pem(root[1]), environment=folder, other=_pem(other[1]))


@pytest.fixture
def way(monkeypatch, certificates):
    """The adapter's one connection leads to the stand-in; every other one is refused and noted."""
    w = SimpleNamespace(port=None, wanted=[])
    real = socket.create_connection

    def connect(address, *a, **k):
        w.wanted.append(address)
        assert address == (HOST, 443), "a connection outside this computer was asked for"
        return real(("127.0.0.1", w.port), *a, **k)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(GL, "system_roots", lambda c: c.load_verify_locations(cadata=certificates.root))
    return w


class LivePost(Post):
    """As ``Post``, with the live adapter and the one address of the setting."""

    def __init__(self, ms, fake, connections, now, token):
        self.ms, self.fake, self.cx, self.now, self.token = ms, fake, connections, now, token
        ms.app.state.live_mailbox = BOX                              # as the start does it, in demo mode
        self.paged(G.PAGE_SIZE)

    def paged(self, size: int) -> None:
        self.provider = GL.GmailLiveProvider(BOX, lambda: self.token(), page_size=size)
        self.ms.provider = self.provider
        self.ms.app.state.mail = MP.MailProviderRegistry([self.provider], live_mailbox=BOX)

    def approve(self, **changes) -> dict:
        return super().approve(**{**LIVE, **changes})


@pytest.fixture
def live(engine, clock, tmp_path, monkeypatch, way, certificates):
    ms = make_ms(engine, clock, tmp_path, monkeypatch)
    now = set_clock(monkeypatch)
    with ms.session() as s:                      # ``set_up`` makes the same person org admin
        s.execute(delete(PlatformPermission))
        s.commit()
    connections = Connections(ms, engine, now)
    connections.write(set_up)
    with ms.session() as s:
        s.get(User, ms.users[OWNER]).email = BOX                     # the owner's own address (R-142)
        s.commit()
    fake = FakeGmail(BOX, certificates.contexts["right"])
    way.port = fake.port
    yield LivePost(ms, fake, connections, now, lambda: TOKEN)
    fake.close()


@pytest.fixture
def lit(live):
    """An approved live connection in use, two messages in the inbox and an active scope."""
    live.approve()
    live.deliver("inquiry", "reply_quoting")
    live.sid = live.ms.activate(mailbox=BOX)
    return live


# ---------- proposals and scopes ----------

def test_a_live_proposal_names_exactly_the_one_address_and_the_two_hosts(live):
    v = live.cx.propose(**{**LIVE, "egress_hosts": HOSTS[::-1]})
    assert v["configuration"] == LIVE and v["integration_mode"] == "live"
    assert v["digest"] == CS._digest("mail", v["version"], LIVE)
    assert live.cx.waiting()["decide"][0]["configuration"] == LIVE
    test = live.cx.propose(**CONFIG)
    assert (test["integration_mode"], test["configuration"]) == ("test", CONFIG)


MIXED = {
    "another address": {"mailbox": "other.box@example.com"}, "upper case": {"mailbox": BOX.upper()},
    "a fixture address": {"mailbox": "intake@fixture-org.example"}, "no address": {"mailbox": None},
    "the simulated provider": {"provider": "sim-mail", "scopes": ["mail-read"]},
    "another scope": {"scopes": ["gmail.modify"]}, "a second scope": {"scopes": ["gmail.readonly", "gmail.modify"]},
    "one host missing": {"egress_hosts": HOSTS[:1]}, "the other host missing": {"egress_hosts": HOSTS[1:]},
    "one host added": {"egress_hosts": [*HOSTS, "www.googleapis.com"]},
    "a fixture host added": {"egress_hosts": [*HOSTS, "imap.fixture-mail.example"]},
    "a host twice": {"egress_hosts": [*HOSTS, HOST]}, "no host name": {"egress_hosts": [HOST, 7]},
    "fixture hosts": {"egress_hosts": ["imap.fixture-mail.example"]},
    "mode test": {"mode": "test"}, "mode simulated": {"mode": "simulated"}, "mode LIVE": {"mode": "LIVE"},
    "mode test and a fixture host": {"mode": "test", "egress_hosts": ["imap.fixture-mail.example"]},
    "mode test and a fixture address": {"mode": "test", "mailbox": "intake@fixture-org.example"},
}


@pytest.mark.parametrize("what", MIXED)
def test_live_and_test_values_never_mix_in_one_proposal(live, what):
    r = live.cx.try_propose(**{**LIVE, **MIXED[what]})
    assert r.status_code == 422 and live.cx.latest() == 0
    assert "live.box" not in r.text.lower() and "other.box" not in r.text


def test_without_the_setting_no_live_proposal_and_no_scope_for_the_address(live):
    live.ms.app.state.live_mailbox = None
    r = live.cx.try_propose(**LIVE)
    assert (r.status_code, r.json()["detail"]) == (422, "mode must be test")
    grant = {"owner_id": live.ms.users[OWNER], "mailbox_ref": BOX, "folders": None}
    r = live.ms.as_(ORG).post(SCOPES, grant)
    assert r.status_code == 422 and ".example" in r.json()["detail"] and BOX not in r.text


def test_a_scope_may_name_the_address_and_no_other_outside_example(live):
    def grant(address: str, owner: str = OWNER):
        return live.ms.as_(ORG).post(SCOPES, {"owner_id": live.ms.users[owner], "mailbox_ref": address,
                                              "folders": None})
    assert grant(BOX, "eng_head").status_code == 422                 # still the owner's own address only
    for address in ("other.box@example.com", "*@example.com", "example.com", BOX + "\n", f"{BOX},{BOX}"):
        assert grant(address).status_code == 422
    r = grant(BOX)
    assert r.status_code == 200 and r.json()["mailbox_ref"] == BOX


@pytest.mark.parametrize("provider", ["simulated", "test"])
def test_no_other_provider_serves_the_live_address(lit, way, provider):
    """What the application offers with the setting is the simulated provider: it must not file fixture mail there."""
    other = MP.SimulatedMailProvider() if provider == "simulated" else G.GmailProvider("http://127.0.0.1:1")
    lit.ms.app.state.mail = MP.MailProviderRegistry([other], live_mailbox=BOX)
    r = lit.ms.sync(lit.sid)
    assert r.status_code == 503 and r.json()["detail"] == "no mail provider is configured for this mailbox"
    assert lit.reason() == "provider_not_configured" and lit.records() == {} and way.wanted == []


# ---------- the way out ----------

def test_the_sync_works_as_with_the_test_adapter(lit, way):
    lit.paged(1)
    body = lit.sync(lit.sid)
    assert {k: body[k] for k in ("provider_id", "integration_mode", "kinds", "stored", "more")} == {
        "provider_id": "gmail", "integration_mode": "live", "kinds": ["full"] * 2, "stored": 2, "more": False}
    lit.deliver("encoded")
    assert lit.sync(lit.sid)["stored"] == 1
    assert set(way.wanted) == {(HOST, 443)}
    kinds = {p.split("?")[0].split("/")[0] + p[-10:] * p.endswith("format=raw") for p in lit.fake.paths()}
    assert kinds == {"profile", "labels", "history", "messages", "messagesformat=raw"}
    for method, target, headers in lit.fake.requests:
        assert method == "GET" and target.startswith("/gmail/v1/users/me/")
        assert set(headers) == {"Host", "Accept-Encoding", "Accept", "Authorization"}
        assert (headers["Host"], headers["Authorization"]) == (HOST, f"Bearer {TOKEN}")


def test_a_message_with_an_address_outside_example_stays_refused(lit):
    lit.fake.deliver("m-real", F.message("encoded").replace(b"customer-a.example", b"example.com"), "INBOX")
    body = lit.sync(lit.sid)
    assert (body["stored"], body["refused"]) == (2, 1)
    assert lit.records()["m-real"] == ("INBOX", "refused", "not_synthetic")


@pytest.mark.parametrize("which", ["another root", "ended", "another name", "a name below"])
def test_a_wrong_certificate_or_host_name_is_refused_before_anything_is_sent(lit, way, certificates, which):
    given = []
    lit.token = lambda: given.append(1) or TOKEN
    other = FakeGmail(BOX, certificates.contexts[which])
    way.port = other.port
    try:
        with pytest.raises(MP.ProviderUnavailable):
            lit.provider.changes(BOX, "gh1.100")
        lit.sync(lit.sid, 503)
    finally:
        other.close()
    assert lit.reason() == "provider_certificate" and way.wanted     # not an outage (R-171)
    assert (other.requests, given, lit.records()) == ([], [], {})    # not even the token was asked for


def test_plain_http_is_refused(lit, way):
    plain = FakeGmail(BOX)
    way.port = plain.port
    try:
        lit.sync(lit.sid, 503)
    finally:
        plain.close()
    assert lit.reason() == "provider_unavailable" and lit.records() == {}
    assert TOKEN not in repr(plain.requests)


@pytest.mark.parametrize("status", [301, 302, 307])
def test_a_redirect_is_not_followed(lit, way, status):
    lit.fake.answer = lambda path, query: (status, b"{}") if path == "messages" else None
    lit.sync(lit.sid, 502)
    assert lit.reason() == "provider_malformed" and lit.records() == {}
    assert set(way.wanted) == {(HOST, 443)} and len(way.wanted) == len(lit.fake.requests)


def test_the_environment_changes_neither_the_way_nor_the_trust(lit, way, certificates, monkeypatch):
    keys, roots = certificates.environment / "keys.log", certificates.environment / "roots.pem"
    roots.write_text(certificates.other)
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "HTTP_PROXY"):
        monkeypatch.setenv(name, "http://proxy.example:1")
    monkeypatch.setenv("SSLKEYLOGFILE", str(keys))
    monkeypatch.setenv("SSL_CERT_FILE", str(roots))
    lit.paged(50)                                                    # the context is made anew
    lit.sync(lit.sid)
    assert not keys.exists() and set(way.wanted) == {(HOST, 443)}


def test_the_real_root_certificates_are_those_of_the_system(certificates, monkeypatch):
    """Without the replacement of these tests: a context that checks both, and nothing from the environment."""
    def names(c: ssl.SSLContext) -> set[str]:
        return {json.dumps(x["subject"]) for x in c.get_ca_certs()}
    c = GL.checked_context()
    assert (c.check_hostname, c.verify_mode) == (True, ssl.CERT_REQUIRED)
    assert c.minimum_version >= ssl.TLSVersion.TLSv1_2 and c.keylog_filename is None
    roots = certificates.environment / "roots-2.pem"
    roots.write_text(certificates.other)
    monkeypatch.setenv("SSL_CERT_FILE", str(roots))
    assert names(GL.checked_context()) == names(c) and "Another test root" not in repr(names(c))
    if os.name == "nt":
        assert len(names(c)) > 5


def test_there_is_no_way_to_name_another_host_or_certificate():
    assert list(inspect.signature(GL.GmailLiveProvider).parameters) == ["mailbox", "token", "page_size"]
    assert (GL.HOST, GL.PORT, MP.GMAIL_LIVE.hosts) == (HOST, 443, tuple(HOSTS))
    source = inspect.getsource(GL)
    assert source.count("HTTPSConnection") == 1 and "class Checked(http.client.HTTPSConnection):" in source
    assert source.count("Checked(") == 2 and "return Checked(HOST, PORT," in source
    assert "os.environ" not in source and "getenv" not in source
    names = _imports(API / "qms_os" / "mail" / "gmail_live.py", "qms_os.mail.gmail_live")
    assert not {n.split(".")[0] for n in names} & {"os", "socket", "subprocess", "httpx", "requests", "keyring",
                                                   "urllib", "smtplib", "imaplib", "poplib", "logging"}
    assert not [n for n in names if any(n == f or n.startswith(f + ".") for f in FORBIDDEN_QMS)]


def test_the_test_adapter_still_reaches_this_computer_only_and_sends_no_token():
    with pytest.raises(G.NotLoopback):
        G.GmailProvider(f"https://{HOST}:443")
    fake = FakeGmail(BOX)
    try:
        G.GmailProvider(fake.base_url).full_listing(BOX, None)
    finally:
        fake.close()
    assert fake.requests and not [h for _, _, h in fake.requests if "Authorization" in h]


def test_another_address_is_refused_before_anything_is_asked(lit, way):
    for ask in (lambda: lit.provider.changes("other.box@example.com", "gh1.1"),
                lambda: lit.provider.full_listing("other.box@example.com", None)):
        with pytest.raises(MP.WrongMailbox):
            ask()
    assert way.wanted == []
    lit.fake.address = "other.box@example.com"                       # and when the service answers for another one
    lit.sync(lit.sid, 502)
    assert lit.reason() == "provider_other_mailbox" and lit.records() == {}


# ---------- the token ----------

def _none() -> str:
    raise RuntimeError(f"no access with {TOKEN}")


@pytest.mark.parametrize("token", [_none, lambda: None, lambda: "", lambda: TOKEN.encode(), lambda: f"{TOKEN}\r\nX: y",
                                   lambda: f"{TOKEN} x", lambda: "a" * 4097],
                         ids=["fails", "none", "empty", "bytes", "line end", "space", "too long"])
def test_without_a_usable_token_nothing_is_sent(lit, token):
    lit.token = token
    with pytest.raises(MP.AccessDenied) as e:
        lit.provider.changes(BOX, "gh1.1")
    assert str(e.value) == GL.NO_ACCESS and e.value.__context__ is None
    r = lit.ms.sync(lit.sid)
    assert r.status_code == 503 and TOKEN not in r.text and lit.fake.requests == []


def test_the_token_is_asked_for_each_time_and_kept_nowhere(lit):
    tokens = iter(f"invented-token-{n}" for n in range(1000))
    lit.token = lambda: next(tokens)
    lit.sync(lit.sid)
    sent = [h["Authorization"] for _, _, h in lit.fake.requests]
    assert sent == [f"Bearer invented-token-{n}" for n in range(len(sent))]
    assert "invented-token" not in repr(vars(lit.provider)) + repr(vars(lit.provider.api))


def test_an_ended_access_stops_the_sync_and_keeps_the_committed_pages(lit):
    lit.paged(1)

    def ended(path, query):
        return error(401) if path == "messages" and "pageToken" in query else None
    lit.fake.answer = ended
    r = lit.ms.sync(lit.sid)
    assert r.status_code == 503 and lit.reason() == "provider_denied"
    assert (lit.ms.count(MailSyncBatch), len(lit.records())) == (1, 1)
    asked = len(lit.fake.requests)
    lit.fake.answer = lambda path, query: error(401)
    lit.sync(lit.sid, 503)
    assert len(lit.fake.requests) == asked + 1                       # one refusal, no second try
    lit.fake.answer = lambda path, query: None
    assert lit.sync(lit.sid)["stored"] == 1


# ---------- the approval ----------

def _paused(live) -> None:
    live.approve()
    live.cx.account(CHIEF, False)


NO_APPROVAL = {
    "none": (lambda live: None, gate.NOT_IN_USE), "proposed": (lambda live: live.cx.propose(**LIVE), gate.NOT_IN_USE),
    "paused": (_paused, gate.NOT_IN_USE), "revoked": (lambda live: live.cx.revoke(live.approve()), gate.NOT_IN_USE),
    "one for mode test": (lambda live: live.approve(mode="test", mailbox="intake@fixture-org.example",
                                                    egress_hosts=["imap.fixture-mail.example"]), gate.DIFFERS),
}


@pytest.mark.parametrize("how", NO_APPROVAL)
def test_without_the_approval_in_use_nothing_is_even_asked(live, way, how):
    prepare, reason = NO_APPROVAL[how]
    live.deliver("inquiry")
    prepare(live)
    live.sync(live.ms.activate(mailbox=BOX), 503)
    assert live.reason() == reason
    assert (way.wanted, live.fake.requests, live.records()) == ([], [], {})


DIFFERENT = {
    "one host missing": {"egress_hosts": HOSTS[:1]}, "the other host missing": {"egress_hosts": HOSTS[1:]},
    "one host added": {"egress_hosts": [*HOSTS, "www.googleapis.com"]}, "no host": {"egress_hosts": []},
    "another host": {"egress_hosts": ["gmail.googleapis.com", "www.googleapis.com"]},
    "another address": {"mailbox": "other.box@example.com"}, "another mode": {"mode": "test"},
    "another scope": {"scopes": ["gmail.modify"]}, "another provider": {"provider": "sim-mail"},
}


def _differs(live, monkeypatch, change: dict) -> str | None:
    """What the check says when the approval in use said something else: no proposal can (above), it does not rely on
    that."""
    with live.ms.session() as s:
        v = CS.usable(s, "mail")
        v.config_json = json.dumps(json.loads(v.config_json) | change)
        monkeypatch.setattr(gate, "usable", lambda _s, _c, **_k: v)
        try:
            return gate.refusal(s, live.provider.spec, BOX)
        finally:
            s.rollback()


@pytest.mark.parametrize("what", DIFFERENT)
def test_the_approval_must_name_exactly_what_the_adapter_uses(live, monkeypatch, what):
    live.approve()
    assert _differs(live, monkeypatch, {}) is None
    assert _differs(live, monkeypatch, DIFFERENT[what]) == gate.DIFFERS


def test_the_check_takes_no_live_adapter_that_does_not_say_its_hosts(live, monkeypatch):
    live.approve()
    live.provider.spec = ProviderSpec("gmail", "gmail.readonly", EgressClass.THIRD_PARTY_CLOUD, IntegrationMode.LIVE)
    assert _differs(live, monkeypatch, {}) == gate.DIFFERS


@pytest.mark.parametrize("when", ["before the next page", "before the page is kept"])
def test_the_approval_is_checked_before_every_page_and_at_the_commit(lit, when):
    lit.paged(1)
    listing, pages = lit.provider.full_listing, []

    def revoked(mailbox, token):
        page = listing(mailbox, token)
        pages.append(token)
        if len(pages) == (1 if when == "before the page is kept" else 2):
            lit.cx.account(CHIEF, False)
        return page
    lit.provider.full_listing = revoked
    lit.sync(lit.sid, 503)
    kept = len(pages) - 1                                            # the page on its way is never kept
    assert lit.reason() == gate.NOT_IN_USE and lit.ms.count(MailSyncBatch) == kept
    asked = len(lit.fake.requests)
    lit.sync(lit.sid, 503)
    assert len(lit.fake.requests) == asked


# ---------- what leaks ----------

def test_neither_token_nor_address_gets_out(lit, certificates, way, caplog):
    texts: list[str] = []
    with caplog.at_level(logging.DEBUG):
        texts += [lit.ms.sync(lit.sid).text]                         # it works
        lit.deliver("encoded")
        for answer in (error(401), error(403, TOKEN), (302, b"{}"), (200, TOKEN.encode()), error(500)):
            lit.fake.answer = lambda path, query, a=answer: a if path == "history" else None
            texts += [lit.ms.sync(lit.sid).text]                     # it fails, in several ways
        right, other = way.port, FakeGmail(BOX, certificates.contexts["another name"])
        way.port = other.port
        texts += [lit.ms.sync(lit.sid).text]
        other.close()
        way.port, lit.token = right, _none
        texts += [lit.ms.sync(lit.sid).text]
        for who in (OTHER, ORG, IT, CHIEF):                     # nobody but the owner sees the sync
            texts += [lit.ms.as_(who).post(f"{MINE}/{lit.sid}/sync").text,
                      lit.ms.as_(who).get(f"{MINE}/{lit.sid}/sync").text]
        for path in (SCOPES, "/api/v1/connections", "/api/v1/admin/connectors/mail"):
            texts.append(lit.ms.as_(OTHER).get(path).text)           # not entitled to the scopes and the connection
        texts += [lit.ms.as_(OWNER).get("/api/v1/mail-sync/status").text,
                  lit.cx.try_propose(**{**LIVE, "egress_hosts": HOSTS[:1]}).text]
    with lit.ms.session() as s:
        texts.append(json.dumps([[e.action, e.entity, e.detail] for e in s.scalars(select(AuditEvent))]))
    for text in (*texts, caplog.text):
        for leak in (TOKEN, "Bearer", BOX, "live.box"):
            assert leak not in text, leak


def test_an_error_that_is_not_caught_names_neither(lit, way, certificates):
    """What the adapter raises, with everything it was raised from."""
    def chain(e: BaseException | None) -> str:
        return "" if e is None else f"{e!r} {e.args}" + chain(e.__cause__ or e.__context__)
    raised = []
    for set_to in ("another name", "another root"):
        other = FakeGmail(BOX, certificates.contexts[set_to])
        way.port = other.port
        with pytest.raises(MP.ProviderUnavailable) as e:
            lit.provider.changes(BOX, "gh1.1")
        raised.append(chain(e.value))
        other.close()
    with pytest.raises(MP.WrongMailbox) as w:
        lit.provider.changes("other.box@example.com", "gh1.1")
    raised.append(chain(w.value))
    for text in raised:
        assert TOKEN not in text and "live.box" not in text and "other.box" not in text


# ---------- kept mutations: each check taken out of the source, and the test above that must fail ----------
# The test must fail at its own assertion, in the words given: a crash is not a catch (R-168).

OFFERED = """app.state.live_mailbox = live
    if live is not None:
        from .mail.gmail_live import GmailLiveProvider
        from .mail.provider import MailProviderRegistry
        app.state.mail = MailProviderRegistry([GmailLiveProvider(live, lambda: "x")], live_mailbox=live)"""
MUTATIONS = {
    "the hosts are not compared": (
        (gate, "_hosts_named"), "return named == sorted(spec.hosts)", "return True",
        test_the_approval_must_name_exactly_what_the_adapter_uses, {"what": "one host missing"},
        "assert None == 'connection_differs'"),
    "an added host is not noticed": (
        (gate, "_hosts_named"), "return named == sorted(spec.hosts)", "return set(named) >= set(spec.hosts)",
        test_the_approval_must_name_exactly_what_the_adapter_uses, {"what": "one host added"},
        "assert None == 'connection_differs'"),
    "the certificate is not checked": (
        (GL, "checked_context"), "    system_roots(context)\n",
        "    context.check_hostname = False\n    context.verify_mode = ssl.CERT_NONE\n",
        test_a_wrong_certificate_or_host_name_is_refused_before_anything_is_sent, {"which": "another root"},
        "DID NOT RAISE"),
    "the host name is not checked": (
        (GL, "checked_context"), "    system_roots(context)\n",
        "    system_roots(context)\n    context.check_hostname = False\n",
        test_a_wrong_certificate_or_host_name_is_refused_before_anything_is_sent, {"which": "another name"},
        "DID NOT RAISE"),
    "the setting is accepted outside demo mode": (
        (LV, "live_mailbox"), "mode is not Mode.DEMO", "False",
        test_the_setting_is_refused_outside_demo_mode, {"mode": Mode.OPERATIONAL}, "DID NOT RAISE"),
    "a second address is accepted": (
        (LV, "_only_address"), "_ADDRESS.fullmatch(text)", "_ADDRESS.match(text)",
        test_a_second_address_is_refused, {"content": f"{BOX}\nother.box@example.com"}, "DID NOT RAISE"),
    "a live provider is offered at start": (
        (main, "create_app"), "app.state.live_mailbox = live", OFFERED,
        test_no_live_provider_is_offered_at_start_also_not_with_the_setting, {}, "assert ProviderSpec"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_mutation_a_limit_that_is_missing_is_caught(name, request, monkeypatch):
    (module, what), old, new, test, values, failure = MUTATIONS[name]
    given = values | {p: request.getfixturevalue(p) for p in inspect.signature(test).parameters if p not in values}
    _changed(monkeypatch, module, what, old, new)
    if "lit" in given:                                               # the adapter makes its context when it is made
        given["lit"].paged(50)
    with pytest.raises((AssertionError, pytest.fail.Exception), match=failure):
        test(**given)


def test_every_test_here_stays_on_this_computer():
    """No other module of the tests names Google's hosts as something to connect to: the stand-in is the only peer."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "real"]
    assert len(calls) == 1 and ast.unparse(calls[0].args[0]) == "('127.0.0.1', w.port)"
