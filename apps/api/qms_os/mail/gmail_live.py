"""The Gmail adapter in mode ``live`` (MVP-4 slice 14c; ADR 0012 (4); R-131, R-161, R-170, R-171). The application makes
one only when the setting ``QMS_LIVE_MAIL_PROVIDER`` asks for it (``live.py``), off by default. The tests use it against
an HTTPS stand-in on this computer. It was never tried against Google.

What it reads, and how, is the adapter of slice 14b (``gmail.GmailReader``): the same five ``GET`` calls, one mailbox,
labels as places, nothing retried. Different is only the way there:

1. **One host.** HTTPS to ``gmail.googleapis.com`` on port 443, over ``http.client``, which reads no proxy setting. No
   parameter names a host, a port or a certificate. No redirect is followed.
2. **The certificate and the host name are checked** before anything is sent, against the root certificates of the
   operating system. ``ssl.create_default_context`` is not used: it obeys ``SSLKEYLOGFILE``, which would write the keys
   of the connection to a file, and ``SSL_CERT_FILE``, which would add a root certificate. A certificate that is not
   accepted is ``CertificateNotTrusted``, with the fault, and not an outage (R-171).
3. **The access token** comes from the function the adapter is given. It is asked for before each request, after the
   connection was checked; it goes into that one request and is not kept here. If there is none, or it is not one,
   that is ``AccessDenied``, in fixed words. A renewal that failed keeps its kind: an ended access is not an outage.
4. **One mailbox.** The adapter is made for one address and refuses every other before it connects.

The hosts an approval must name are in the adapter's ``spec`` (``provider.LIVE_HOSTS``); ``connectors/gate.py``
compares them. The second one, ``oauth2.googleapis.com``, is for renewing the access (``google_access.py``); this
adapter never connects to it."""
from __future__ import annotations

import http.client
import re
import ssl
import sys
from collections.abc import Callable

from .gmail import PAGE_SIZE, TIMEOUT_S, GmailReader, Reads
from .provider import (
    GMAIL_LIVE,
    AccessDenied,
    CertificateNotTrusted,
    ProviderMalformed,
    ProviderUnavailable,
    WrongMailbox,
)

GMAIL_LIVE_VERSION = "gmail-api-v1/live/1"
HOST = "gmail.googleapis.com"
PORT = 443
NO_ACCESS = "there is no access to the mailbox now"
_ACCESS_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,4096}")        # no space or line end: it goes into a header


def system_roots(context: ssl.SSLContext) -> None:
    """The root certificates of the operating system, wherever the environment points."""
    if sys.platform == "win32":
        roots = b"".join(cert for cert, encoding, trust in ssl.enum_certificates("ROOT")
                         if encoding == "x509_asn"
                         and (trust is True or (trust and ssl.Purpose.SERVER_AUTH.oid in trust)))
        context.load_verify_locations(cadata=roots)
    else:
        paths = ssl.get_default_verify_paths()                     # the compiled-in ones, not those of the environment
        for name, value in (("cafile", paths.openssl_cafile), ("capath", paths.openssl_capath)):
            try:
                context.load_verify_locations(**{name: value})
            except OSError:
                continue                                           # not there: fewer roots, never fewer checks


def checked_context() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)              # checks the certificate and the host name
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    system_roots(context)
    return context


_FAULTS = {62: "the certificate is for another host name", 10: "the certificate has ended",
           9: "the certificate is not valid yet"}
_NO_ROOT = "its certificate leads to no root certificate that this computer trusts"


class Checked(http.client.HTTPSConnection):
    """A connection that says when it was the certificate, and not the network, that ended it."""

    def connect(self) -> None:
        try:
            super().connect()
        except ssl.SSLCertVerificationError as e:
            fault = _FAULTS.get(e.verify_code, _NO_ROOT if e.verify_code in (2, 18, 19, 20, 21)
                                else f"the certificate is not accepted (code {e.verify_code})")
            raise CertificateNotTrusted(fault) from None


class _LiveReads(Reads):
    def __init__(self, token: Callable[[], str]):
        self._token = token
        self._context = checked_context()

    def _connection(self) -> http.client.HTTPConnection:
        return Checked(HOST, PORT, timeout=TIMEOUT_S, context=self._context)

    def _credential(self) -> dict[str, str]:
        token: object = None
        failed: type[ProviderUnavailable | ProviderMalformed] | None = None
        try:
            token = self._token()
        except CertificateNotTrusted as e:
            raise CertificateNotTrusted(e.fault) from None
        except (ProviderUnavailable, ProviderMalformed) as e:
            failed = type(e)                     # its kind, not its words
        except Exception:                        # whatever it says could name the token: nothing of it is kept
            pass
        if failed is not None:
            raise failed(NO_ACCESS)
        if not isinstance(token, str) or not _ACCESS_TOKEN.fullmatch(token):
            raise AccessDenied(NO_ACCESS)
        return {"Authorization": f"Bearer {token}"}


class GmailLiveProvider(GmailReader):
    """For one mailbox, with a function that gives the access token of the moment."""

    version = GMAIL_LIVE_VERSION
    use_key: Callable[[str | None], None] | None = None          # told the name of the key in the approval in use

    def __init__(self, mailbox: str, token: Callable[[], str], *, page_size: int = PAGE_SIZE):
        super().__init__(GMAIL_LIVE, _LiveReads(token), page_size)
        self.mailbox = mailbox

    def confirm_mailbox(self) -> None:
        """``WrongMailbox`` unless the access is for the mailbox this adapter was made for."""
        self._own(self.mailbox)

    def _own(self, mailbox: str) -> str:
        if mailbox != self.mailbox:
            self._listed.places = {}
            raise WrongMailbox("this adapter reads one mailbox only")
        return super()._own(mailbox)
