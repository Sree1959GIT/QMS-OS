"""The mail provider interface and the ``simulated`` fixture provider (MVP-4 slice 3; ADR 0011 (c); R-128 A, R-143).

A ``MailProvider`` lists the changes in one mailbox since a cursor, lists the whole mailbox (for a resync after a
cursor expires), fetches one message's raw bytes by its stable message id and revision, and reports its health.
Cursors and page tokens are opaque strings the provider issues; the sync service (``services/mail_sync.py``) stores
the cursor and never looks inside it.

Only the ``simulated`` fixture provider exists. It runs in this process, reads no mailbox and opens no network
connection (test): every message it serves is a synthetic original of ``qms_os.mail.fixtures``, under ``.example``
addresses only. Its change log, the same for every mailbox it is asked about, is fixed in ``FIXTURE_CHANGES``. On
purpose it can (tests and the demo server only):
- **duplicate**: the change log itself delivers one change twice, in two different pages (case M1);
- **replay**: ``replay_from(position)`` makes the next call answer from an earlier position whatever cursor it is
  given, as a provider that delivers again what it already delivered (case M2);
- **expire cursors**: ``expire_cursors()`` makes every cursor issued so far expired (case M3); a cursor it cannot
  read is expired too;
- **be down**: ``outage`` makes ``health`` false and every call raise ``ProviderUnavailable``;
- **stall**: ``stall_after`` makes the fetch after that many fetches block, so a server process can be stopped in
  the middle of a sync (the restart test, R-119).

The mail provider registry takes the simulated provider and, since slice 14b, the Gmail adapter in mode ``test``, which
talks to a local fake only (``mail/gmail.py``; R-157, R-161). Since part 1 of slice 14c it also takes the one in mode
``live`` (``mail/gmail_live.py``; R-170), but only together with the one address it is for. ``default_mail_registry``
never offers that one; since part 2 ``mail/live.py`` does, when a second setting asks for it (R-171).

``QMS_SIMULATED_MAIL_FAULTS`` (R-143), read once when a demo or test server starts: ``outage`` and/or
``stall-after-N`` (N from 0 to 99), comma-separated; any other value, or the variable set in operational mode, is a
start-up error. Nothing here reads mail text: a change names a message id, a revision and a folder, and the bytes are
handed to the sync service as data (R-108, R-129)."""
from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from ..providers.contract import EgressClass, IntegrationMode, ProviderSpec
from ..providers.registry import ProviderConfigError
from . import fixtures as F

SIMULATED_MAIL_ID = "sim-mail"
SIMULATED_MAIL_VERSION = "fixture-mailbox/1"
MAIL_READ = "mail-read"
GMAIL_ID = "gmail"
READ_SCOPES = {SIMULATED_MAIL_ID: MAIL_READ, GMAIL_ID: "gmail.readonly"}       # each provider's one, read-only scope
SIMULATED_MAIL = ProviderSpec(SIMULATED_MAIL_ID, MAIL_READ, EgressClass.LOCAL, IntegrationMode.SIMULATED)
GMAIL_TEST = ProviderSpec(GMAIL_ID, READ_SCOPES[GMAIL_ID], EgressClass.LOCAL, IntegrationMode.TEST)
# reading the mail, and renewing the access to it (part 2 of slice 14c); in the order an approval stores them
LIVE_HOSTS = ("gmail.googleapis.com", "oauth2.googleapis.com")
GMAIL_LIVE = ProviderSpec(GMAIL_ID, READ_SCOPES[GMAIL_ID], EgressClass.THIRD_PARTY_CLOUD, IntegrationMode.LIVE,
                          hosts=LIVE_HOSTS)
FAULTS_ENV = "QMS_SIMULATED_MAIL_FAULTS"
FAULT_OUTAGE = "outage"
_STALL = re.compile(r"stall-after-([0-9]{1,2})")
PAGE_SIZE = 3
STALL_SECONDS = 600.0
_CURSOR = re.compile(r"fxc1\.([0-9]{1,6})\.([0-9]{1,6})")
_PAGE = re.compile(r"fxp1\.([0-9]{1,6})")


class ProviderUnavailable(Exception):
    """The provider is down (an outage): nothing was listed or fetched. ``reason`` is what a sync records."""
    reason = "provider_unavailable"


class RateLimited(ProviderUnavailable):
    """The provider asks to wait; nothing is retried by itself."""
    reason = "provider_rate_limited"


class AccessDenied(ProviderUnavailable):
    """The provider refuses access, for example because the consent was withdrawn."""
    reason = "provider_denied"


class CertificateNotTrusted(ProviderUnavailable):
    """The computer at the other end could not prove who it is, so nothing was sent to it. ``fault`` says why, in fixed
    words (R-171)."""
    reason = "provider_certificate"

    def __init__(self, fault: str):
        super().__init__(f"the certificate was refused: {fault}")
        self.fault = fault


class ProviderMalformed(Exception):
    """The provider answered something the adapter does not accept."""
    reason = "provider_malformed"


class WrongMailbox(ProviderMalformed):
    """The provider answers for another mailbox than the one asked for."""
    reason = "provider_other_mailbox"


class CursorExpired(Exception):
    """The cursor can no longer be used; the caller must list the whole mailbox again."""


class NoCursor(CursorExpired):
    """There is no cursor yet and this provider cannot start without one: the first sync lists the whole mailbox."""


class MessageUnavailable(Exception):
    """The provider has no such message id and revision."""


class MessageBroken(Exception):
    """The provider has the message, but not in a form that can be read, now or later; ``reason`` is recorded."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Change:
    """One message revision in one folder, as the provider reports it. No content: the bytes are fetched apart.
    ``also_in`` names the other places the message is in, for a provider whose messages can be in several at once: a
    scope must cover them all (R-161)."""
    message_id: str
    revision: str
    folder: str
    also_in: tuple[str, ...] = ()


@dataclass(frozen=True)
class Page:
    """One page of changes. ``cursor`` is the cursor to keep once this page is committed: for a page of a delta
    listing, the cursor after it; for a page of a full listing, set only on the last page (the cursor after the whole
    mailbox) and ``None`` before it. ``next_page`` is the token of the next page of a full listing, else ``None``.
    ``more`` says whether the provider has more changes now."""
    changes: tuple[Change, ...]
    cursor: str | None
    next_page: str | None
    more: bool


class MailProvider(Protocol):
    spec: ProviderSpec
    version: str

    def health(self) -> bool: ...

    def changes(self, mailbox: str, cursor: str | None) -> Page:
        """The next page of changes after ``cursor`` (``None``: from the start). ``CursorExpired`` when the cursor
        can no longer be used."""

    def full_listing(self, mailbox: str, page_token: str | None) -> Page:
        """One page of every current message revision of the mailbox; the last page carries the new cursor."""

    def fetch(self, mailbox: str, message_id: str, revision: str) -> bytes:
        """The raw RFC 5322 bytes of one message revision."""


def _revised(raw: bytes) -> bytes:
    """A second revision of a message whose bytes differ: the same message with one more fixture header."""
    marker = b"MIME-Version: 1.0\r\n"
    assert raw.count(marker) == 1
    return raw.replace(marker, marker + b"X-Fixture-Revision: 2\r\n")


# The fixture mailbox: (stable message id, revision, folder, the original's builder). In delivery order.
_LOG: tuple[tuple[str, str, str, str], ...] = (
    ("fx-msg-0001", "r1", "Inbox", "inquiry"),
    ("fx-msg-0002", "r1", "Sent", "reply_quoting"),
    ("fx-msg-0003", "r1", "Inbox", "reply_original_marker"),
    ("fx-msg-0003", "r1", "Inbox", "reply_original_marker"),      # M1: the same change delivered again
    ("fx-msg-0004", "r1", "Inbox", "attachments"),
    ("fx-msg-0005", "r1", "Sent", "html_alternative"),
    ("fx-msg-0001", "r2", "Inbox", "inquiry"),                    # a new revision with the same bytes
    ("fx-msg-0006", "r1", "Inbox", "encoded"),
    ("fx-msg-0007", "r1", "Inbox", "injection"),                  # M6's text: stored as data, nothing more
    ("fx-msg-0002", "r2", "Sent", "reply_quoting@revised"),       # a new revision whose bytes differ
)
FIXTURE_CHANGES: tuple[Change, ...] = tuple(Change(m, r, f) for m, r, f, _ in _LOG)
FIXTURE_KEYS = frozenset((m, r) for m, r, _, _ in _LOG)


def fixture_bytes(message_id: str, revision: str) -> bytes:
    for m, r, _, name in _LOG:
        if (m, r) == (message_id, revision):
            base, _, variant = name.partition("@")
            raw = F.message(base)
            return _revised(raw) if variant == "revised" else raw
    raise MessageUnavailable(f"no fixture message {message_id!r} revision {revision!r}")


def _current_revisions() -> tuple[Change, ...]:
    """What a full listing reports: the latest revision of each message, once, by first appearance."""
    latest: dict[str, Change] = {}
    for c in FIXTURE_CHANGES:
        latest[c.message_id] = c
    order = list(dict.fromkeys(c.message_id for c in FIXTURE_CHANGES))
    return tuple(latest[m] for m in order)


class SimulatedMailProvider:
    """The fixture mailbox, for any synthetic mailbox it is asked about; see the module docstring. ``fetches``
    counts fetches; ``calls`` counts listing calls."""

    version = SIMULATED_MAIL_VERSION

    def __init__(self, *, outage: bool = False, stall_after: int | None = None, page_size: int = PAGE_SIZE,
                 changes: tuple[Change, ...] = FIXTURE_CHANGES):
        self.spec = SIMULATED_MAIL
        self.outage = outage
        self.stall_after = stall_after
        self.page_size = page_size
        self.log = changes
        self.epoch = 1
        self.fetches = 0
        self.calls = 0
        self.health_checks = 0
        self._replay: int | None = None
        self._stall = threading.Event()             # never set: a stalled fetch waits until the process stops

    # ----- the switches (tests and the demo server only) -----

    def expire_cursors(self) -> None:
        """Every cursor issued before now is expired (case M3)."""
        self.epoch += 1

    def replay_from(self, position: int) -> None:
        """The next delta call answers from ``position`` whatever cursor it is given (case M2)."""
        self._replay = position

    # ----- the interface -----

    def health(self) -> bool:
        self.health_checks += 1
        return not self.outage

    def _up(self) -> None:
        if self.outage:
            raise ProviderUnavailable("the simulated mail provider is in an outage")

    def _cursor(self, position: int) -> str:
        return f"fxc1.{self.epoch}.{position}"

    def changes(self, mailbox: str, cursor: str | None) -> Page:
        self.calls += 1
        self._up()
        if cursor is None:
            start = 0
        else:
            m = _CURSOR.fullmatch(cursor)
            if m is None or int(m.group(1)) != self.epoch or int(m.group(2)) > len(self.log):
                raise CursorExpired("the cursor has expired")
            start = int(m.group(2))
        if self._replay is not None:
            start, self._replay = min(self._replay, start), None
        end = min(start + self.page_size, len(self.log))
        return Page(self.log[start:end], self._cursor(end), None, end < len(self.log))

    def full_listing(self, mailbox: str, page_token: str | None) -> Page:
        self.calls += 1
        self._up()
        current = _current_revisions() if self.log is FIXTURE_CHANGES else tuple(dict.fromkeys(self.log))
        start = 0
        if page_token is not None:
            m = _PAGE.fullmatch(page_token)
            if m is None or int(m.group(1)) > len(current):
                raise CursorExpired("the page token is not valid")
            start = int(m.group(1))
        end = min(start + self.page_size, len(current))
        if end < len(current):
            return Page(current[start:end], None, f"fxp1.{end}", True)
        return Page(current[start:end], self._cursor(len(self.log)), None, False)

    def fetch(self, mailbox: str, message_id: str, revision: str) -> bytes:
        self._up()
        if self.stall_after is not None and self.fetches >= self.stall_after:
            self._stall.wait(STALL_SECONDS)         # stands for a provider that stops answering mid-sync
            raise ProviderUnavailable("the simulated mail provider stopped answering")
        self.fetches += 1
        if (message_id, revision) not in {(c.message_id, c.revision) for c in self.log}:
            raise MessageUnavailable(f"no message {message_id!r} revision {revision!r}")
        return fixture_bytes(message_id, revision)


def faults(mode, env: Mapping[str, str] | None) -> tuple[bool, int | None]:
    """(outage, stall_after) as ``QMS_SIMULATED_MAIL_FAULTS`` asks (R-143); a start-up error for any other value, or
    for the variable set in operational mode. ``env`` None reads nothing."""
    from ..policy import Mode
    raw = (env or {}).get(FAULTS_ENV)
    if raw is None:
        return False, None
    if mode not in (Mode.DEMO, Mode.TEST):
        raise ProviderConfigError(f"{FAULTS_ENV} is for the simulated mail provider in demo or test mode only")
    outage, stall = False, None
    names = [n.strip() for n in raw.split(",")]
    if len(set(names)) != len(names):
        raise ProviderConfigError(f"{FAULTS_ENV} names a fault twice")
    for n in names:
        m = _STALL.fullmatch(n)
        if n == FAULT_OUTAGE:
            outage = True
        elif m is not None and stall is None:
            stall = int(m.group(1))
        else:
            raise ProviderConfigError(f"{FAULTS_ENV} must be {FAULT_OUTAGE} and/or stall-after-N (N 0 to 99), "
                                      "comma-separated")
    return outage, stall


def problem(p: MailProvider) -> str | None:
    """Why the provider cannot be used now, as a refusal's ``reason``, or None when it answers. A provider that only
    knows yes and no gives the general one."""
    ask = getattr(p, "problem", None)
    if ask is not None:
        return ask()
    return None if p.health() else ProviderUnavailable.reason


def needs_connection(p: MailProvider) -> bool:
    """Whether a provider may be used only through an approved connection (R-161): every one but the fixture provider,
    known by its whole spec, so another provider that calls itself ``simulated`` is no exception."""
    return p.spec != SIMULATED_MAIL


class MailProviderRegistry:
    """At most one mail provider in use: the ``simulated`` one (R-128 A), or the Gmail adapter in mode ``test``, which
    reaches this computer only (R-161). The one in mode ``live`` is taken only for ``live_mailbox``, the address of the
    setting (R-170); the attribute of that name holds it while such a provider is in use, else None."""

    def __init__(self, providers=(), *, live_mailbox: str | None = None):
        self._by_id: dict[str, MailProvider] = {}
        self.live_mailbox: str | None = None
        for p in providers:
            live = (p.spec == GMAIL_LIVE and live_mailbox is not None
                    and getattr(p, "mailbox", None) == live_mailbox)
            if not live and p.spec not in (SIMULATED_MAIL, GMAIL_TEST):
                raise ProviderConfigError(
                    f"mail provider {p.spec.provider_id!r} is {p.spec.integration_mode.value}: only the simulated "
                    "fixture provider, the Gmail adapter against a local fake and, for the one address of the "
                    "setting, the live Gmail adapter are taken (R-161, R-170)")
            if p.spec.provider_id in self._by_id:
                raise ProviderConfigError(f"mail provider {p.spec.provider_id!r} registered twice")
            self._by_id[p.spec.provider_id] = p
            if live:
                self.live_mailbox = live_mailbox

    def provider(self) -> MailProvider | None:
        return next(iter(self._by_id.values()), None) if len(self._by_id) == 1 else None

    def ids(self) -> list[str]:
        return sorted(self._by_id)


def default_mail_registry(mode, env: Mapping[str, str] | None = None) -> MailProviderRegistry:
    """The simulated fixture provider in demo and test mode, with the faults ``env`` asks for (R-143); none in
    operational mode, so every sync is refused. No setting offers the Gmail adapter in mode ``test`` (R-161); the one in
    mode ``live`` has a setting of its own (``live.live_registry``; R-171)."""
    from ..policy import Mode
    outage, stall = faults(mode, env)
    if mode in (Mode.DEMO, Mode.TEST):
        return MailProviderRegistry([SimulatedMailProvider(outage=outage, stall_after=stall)])
    return MailProviderRegistry()
