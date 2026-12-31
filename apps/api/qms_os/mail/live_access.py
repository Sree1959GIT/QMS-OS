"""The commands around the access to the live test mailbox (MVP-4 slice 14c, part 2; R-131, R-155, R-161, R-170, R-171):
``check-google``, ``sign-in`` and ``withdraw`` of ``python -m qms_os.mail``. Run on the host by the operator, in demo
mode and with the settings file only. **Tested against stand-ins on this computer; never tried against Google.**

They decide nothing: ``sign-in`` needs a connection that was approved up the reporting line for exactly this mailbox,
the one read-only scope and the two hosts, and asks for it again before it stores anything. Whether mail is fetched is
decided by ``connectors/gate.py`` at each page, whether or not there is a key.

**Nothing half done.** Once Google has given an access, ``sign-in`` either stores it or ends it at Google. Where that
fails too, the operator is told what to do by hand.

What is written for the operator names the mailbox nowhere, and never a token, a code or the app's secret. The audit
trail says that an access was stored or ended for a version, by the operator on this computer, and no more."""
from __future__ import annotations

import getpass
import http.client
import re
import warnings
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy.orm import Session

from ..connectors import gate
from ..policy import resolve_mode
from ..services.common import log
from . import gmail_live as GL
from . import google_access as GA
from . import google_sign_in as GS
from .keystore import KeyStore, KeyStoreError, system_keys
from .live import LIVE_MAILBOX_ENV, live_mailbox
from .provider import (
    GMAIL_LIVE,
    LIVE_HOSTS,
    AccessDenied,
    CertificateNotTrusted,
    ProviderMalformed,
    ProviderUnavailable,
    WrongMailbox,
)

ENTITY = "connector_version"                          # in the audit trail, as for every event of a connection
Write = Callable[[str], None]
_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{10,200}")
_CLIENT_SECRET = re.compile(r"[A-Za-z0-9_-]{10,200}")
_PROBLEMS = (ProviderUnavailable, ProviderMalformed)
AT_GOOGLE = ("By hand: the mailbox's owner opens their Google account, then Security, then the connections to other "
             "apps, chooses this app and removes its access.")


class Refused(Exception):
    """The command does nothing (more); the text is for the operator."""


def mailbox_of(env: Mapping[str, str]) -> str:
    """The one address, in demo mode with the settings file only."""
    address = live_mailbox(resolve_mode(env.get("QMS_MODE")), env)
    if address is None:
        raise Refused(f"set {LIVE_MAILBOX_ENV} (demo mode only) to the file with the address of the test mailbox")
    return address


def typed_secret(prompt: str) -> str:
    """Typed in without being shown; refused where that is not possible."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt).strip()
        except getpass.GetPassWarning:
            raise Refused("this window cannot hide what is typed: use a normal command window") from None


# ---------- check-google ----------

def check_google(write: Write) -> int:
    """Whether both hosts can be reached with a certificate that is trusted here. Sends nothing, not even a request."""
    bad = 0
    for host in LIVE_HOSTS:
        conn = GL.Checked(host, GL.PORT, timeout=GL.TIMEOUT_S, context=GL.checked_context())
        try:
            conn.connect()
            write(f"{host}: certificate and host name are in order.")
        except CertificateNotTrusted as e:
            bad += 1
            write(f"{host}: refused, {e.fault}.")
        except (OSError, http.client.HTTPException):
            bad += 1
            write(f"{host}: no encrypted connection (network, firewall or name lookup).")
        finally:
            conn.close()
    return 1 if bad else 0


# ---------- sign-in ----------

def _approved(s: Session, mailbox: str) -> gate.Version:
    v = gate.approved_for(s, GMAIL_LIVE, mailbox)
    if v is None:
        raise Refused("there is no approved connection for exactly this mailbox, the scope gmail.readonly and the two "
                      "hosts of Google; it must be approved, not paused and not ended")
    return v


def _end(granted: GA.Granted, write: Write) -> None:
    """Ends an access that is not kept."""
    try:
        GA.end(granted.refresh_token or granted.access_token)
        write("The access Google had just given is ended again.")
    except _PROBLEMS:
        write(f"The access Google had just given could not be ended. {AT_GOOGLE}")


def _checked(granted: GA.Granted, mailbox: str) -> str:
    """The refresh token, once the access is exactly the approved one."""
    if granted.scope != GA.SCOPE:
        raise Refused("Google gave another access than reading mail only")
    if granted.refresh_token is None:
        raise Refused("Google gave no access that lasts")
    try:
        GL.GmailLiveProvider(mailbox, lambda: granted.access_token).confirm_mailbox()
    except WrongMailbox:
        raise Refused("somebody signed in for another mailbox than the one of the settings file") from None
    except _PROBLEMS:
        raise Refused("Google did not say which mailbox this is") from None
    return granted.refresh_token


def sign_in(maker: Any, mailbox: str, keys: KeyStore, *, read_secret: Callable[[str], str], write: Write,
            ask: Callable[..., GS.Answer] = GS.ask) -> int:
    with maker() as s:
        name = _approved(s, mailbox).key_name
    if keys.read(name) is not None:
        raise Refused(f"Windows Credential Manager already has an entry named {name}; end that access first with "
                      "\"withdraw\"")
    client_id = read_secret("Client id of the Google app (not shown): ")
    client_secret = read_secret("Client secret of the Google app (not shown): ")
    if not _CLIENT_ID.fullmatch(client_id) or not _CLIENT_SECRET.fullmatch(client_secret):
        raise Refused("that does not look like the client id and client secret of a Google app; nothing was sent")
    try:
        answer = ask(client_id, write)
    except GS.SignInRefused as e:
        raise Refused(f"{e}; nothing was stored") from None
    try:
        granted = GA.redeem(client_id, client_secret, answer.code, answer.verifier, answer.redirect_uri)
    except _PROBLEMS as e:
        raise Refused(f"{_why(e)}; nothing was stored. If Google's page said that access was given, end it. "
                      f"{AT_GOOGLE}") from None
    stored = False
    try:
        key = GA.Key(mailbox, client_id, client_secret, _checked(granted, mailbox))
        with maker() as s:
            s.info["actor_kind"], s.info["channel"] = "operator", "cli"
            v = _approved(s, mailbox)                            # it may have ended while the owner signed in
            if v.key_name != name or keys.read(name) is not None:
                raise Refused("the connection or the entry has changed meanwhile")
            log(s, None, f"{ENTITY}.access_stored", ENTITY, v.id, connector=gate.MAIL, version=v.number,
                digest=v.digest)
            s.flush()
            keys.write(name, key.pack())
            try:
                s.commit()
                stored = True
            finally:
                if not stored:
                    keys.delete(name)
    finally:
        if not stored:
            _end(granted, write)
    write(f"The access is stored in Windows Credential Manager under {name}, for this Windows user only.")
    return 0


def _why(e: Exception) -> str:
    if isinstance(e, CertificateNotTrusted):
        return f"the connection to Google was refused, {e.fault}"
    if isinstance(e, AccessDenied):
        return "Google refused the client id, the client secret or the code"
    return "Google's sign-in service did not answer as expected"


# ---------- withdraw ----------

def _entries(s: Session, mailbox: str, keys: KeyStore) -> list[tuple[gate.Version, GA.Key]]:
    """The entries of this mailbox, by the names every version for it ever gave: a connection is usually revoked
    before its access is ended."""
    out: dict[str, tuple[gate.Version, GA.Key]] = {}
    for v in gate.live_versions(s, mailbox):
        if v.key_name in out:
            continue
        data = keys.read(v.key_name)
        key = GA.Key.unpack(data) if data is not None else None
        if key is not None and key.mailbox == mailbox:           # never another program's entry of the same name
            out[v.key_name] = (v, key)
    return list(out.values())


def withdraw(maker: Any, mailbox: str, keys: KeyStore, *, write: Write) -> int:
    with maker() as s:
        s.info["actor_kind"], s.info["channel"] = "operator", "cli"
        found = _entries(s, mailbox, keys)
        if not found:
            raise Refused("this Windows user has no stored access to the test mailbox")
        failed = 0
        for v, key in found:
            name = v.key_name
            try:
                now = GA.end(key.refresh_token)
            except _PROBLEMS as e:
                failed += 1
                fault = f" ({e.fault})" if isinstance(e, CertificateNotTrusted) else ""
                write(f"Google could not be reached or did not confirm{fault}: the access may still be there, and the "
                      f"entry {name} is kept. Try again later. {AT_GOOGLE} Then delete the entry {name}: Control "
                      "Panel, Credential Manager, Windows Credentials.")
                continue
            write("The access is ended at Google." if now else "Google had already ended the access.")
            log(s, None, f"{ENTITY}.access_ended", ENTITY, v.id, connector=gate.MAIL, version=v.number,
                digest=v.digest)
            s.flush()
            keys.delete(name)
            s.commit()
            write(f"The entry {name} is deleted.")
    return 1 if failed else 0


# ---------- the command line ----------

def run(command: str, env: Mapping[str, str], *, write: Write = print, maker: Any = None, keys: KeyStore | None = None,
        read_secret: Callable[[str], str] = typed_secret) -> int:
    """``ProviderConfigError`` and ``PolicyConfigError`` are the caller's to show; they never repeat a value."""
    try:
        mailbox = mailbox_of(env)                                # before anything is opened
        if command == "check-google":
            return check_google(write)
        keys = keys if keys is not None else system_keys()
        if maker is None:
            from ..db import make_engine, make_sessionmaker, prepare_schema
            engine = make_engine()
            prepare_schema(engine)
            maker = make_sessionmaker(engine)
        if command == "sign-in":
            return sign_in(maker, mailbox, keys, read_secret=read_secret, write=write)
        return withdraw(maker, mailbox, keys, write=write)
    except (Refused, KeyStoreError) as e:
        write(f"Refused: {e}.")
        return 1
