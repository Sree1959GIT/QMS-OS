"""Fixture mail, mail originals and the mail parser (MVP-4 slice 1; ADR 0011 (a), cases M4 and M5; R-126 A, R-141).

Exit criterion of the slice (ADR 0011, *Slices*, row 1), test by test:
- "Each synthetic message is stored once by hash as message/rfc822 (refused types and sizes refused before
  storing)": ``test_each_fixture_is_stored_once_by_hash_as_message_rfc822``,
  ``test_a_refused_original_is_refused_before_anything_is_stored``, ``test_the_cli_stores_a_mail_original``.
- "parsing the same original twice gives identical text, headers, thread links and quoted-text spans":
  ``test_parsing_the_same_original_twice_gives_identical_results`` and the exact-value tests after it.
- "HTML parts are kept and never rendered": ``test_html_parts_are_kept_and_never_rendered``,
  ``test_the_mail_package_imports_no_html_parser_no_network_and_no_authority``.
- "an attachment of a type not allowed is refused with its reason":
  ``test_attachments_are_kept_or_refused_with_a_reason``, ``test_each_attachment_rule``.
- "mutations of the parser's refusals are caught": ``test_mutation_removing_a_refusal_is_caught`` removes every place
  where the parser refuses, one at a time, and requires ``test_each_refusal_gives_its_reason``,
  ``test_each_attachment_rule`` or the test named there to fail (R-163);
  ``test_every_refusal_of_the_parser_has_its_mutation`` keeps the list complete, and
  ``test_mutation_a_message_no_longer_refused_is_stored_and_caught`` does the same up to the evidence store. The wider
  hand mutations are recorded in docs/HANDOFF.md.

Malformed headers on which the ``email`` package raises an error instead of reporting a defect (R-164): *headers the
email package fails on* below, with the limit on nested comments and the thread each message is parsed on; in a
mailbox, ``tests/test_mail_sync.py``. The fixed limits that also count inside attached mails (R-165): *attached mails*;
those on the size of all headers together (R-166): *all headers together*; the limit on the work of reading one
message (R-167): *the work of one reading*.
"""
from __future__ import annotations

import ast
import base64
import codecs
import dataclasses
import encodings
import gc
import hashlib
import inspect
import random
import re
import subprocess
import sys
import threading
from email import _header_value_parser, message_from_bytes, policy
from functools import partial
from pathlib import Path

import pytest
from sqlalchemy import select

from qms_os.auth.keys import git_work_tree_of
from qms_os.db import create_all, make_engine, make_sessionmaker
from qms_os.documents.fixture_docx import fxd02
from qms_os.evidence import local as L
from qms_os.evidence import service as EV
from qms_os.evidence.__main__ import main as evidence_cli
from qms_os.evidence.contract import MAIL, MAIL_MAX_BYTES, MIME_TYPES
from qms_os.fixtures import load
from qms_os.mail import __main__ as MAILCLI
from qms_os.mail import fixtures as F
from qms_os.mail import parser as P
from qms_os.models import AuditEvent, EvidenceObject, User
from qms_os.services.common import RuleViolation

API = Path(__file__).resolve().parents[1]
MAIL_PACKAGE = API / "qms_os" / "mail"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lines(*lines: str) -> str:
    return "\n".join(lines)


# ---------- fixtures ----------

def test_fixtures_are_generated_deterministically_with_only_example_domains():
    for name, build in F.BUILDERS.items():
        data = build()
        assert data == build() == F.message(name), name
        assert data.isascii() and b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b""), name
        parsed = P.require_synthetic(P.parse(data))
        assert parsed.date.startswith("2026-12-01T"), name


def test_a_non_example_address_or_message_id_is_refused_as_not_synthetic():
    base = F.message("reply_quoting")
    for old, new in ((b"buyer.a@customer-a.example", b"buyer.a@customer-a.com"),
                     (b"<inquiry.0001@customer-a.example>\r\n", b"<inquiry.0001@mail.customer-a.net>\r\n"),
                     (b"<reply.0002@fixture-org.example>", b"<reply.0002@fixture-org.examples>")):
        variant = base.replace(old, new, 1)
        assert variant != base
        parsed = P.parse(variant)
        with pytest.raises(P.MailRefused) as e:
            P.require_synthetic(parsed)
        assert e.value.reason == P.SYNTHETIC_REASON


# ---------- determinism ----------

@pytest.mark.parametrize("name", list(F.BUILDERS))
def test_parsing_the_same_original_twice_gives_identical_results(name):
    first, second = P.parse(F.message(name)), P.parse(bytes(bytearray(F.message(name))))
    assert (first.text, first.subject, first.date, first.sender, first.to, first.cc, first.reply_to) == \
        (second.text, second.subject, second.date, second.sender, second.to, second.cc, second.reply_to)
    assert first.thread == second.thread
    assert first.quoted_spans == second.quoted_spans
    assert first.html_parts == second.html_parts and first.attachments == second.attachments
    assert first.canonical_json() == second.canonical_json() and first.digest == second.digest
    assert first.original_sha256 == _sha(F.message(name))
    assert (first.parser, first.quote_rules) == ("mail-parse/1", "quote/1")


def test_headers_addresses_and_date_are_read_exactly():
    m = P.parse(F.message("inquiry"))
    assert m.subject == "Delivery date for order FX-1001 (fixture)"
    assert m.date == "2026-12-01T09:00:00+00:00"
    assert m.sender == P.Address("Fixture Buyer A", "buyer.a@customer-a.example")
    assert m.to == (P.Address("Fixture Sales Desk", "sales@fixture-org.example"),)
    assert (m.cc, m.reply_to) == ((), ())
    assert m.text == _lines(*F.INQUIRY_TEXT, "")
    assert (m.html_parts, m.attachments, m.quoted_spans) == ((), (), ())


def test_an_encoded_subject_and_a_quoted_printable_body_are_decoded():
    m = P.parse(F.message("encoded"))
    assert m.subject == F.ENCODED_SUBJECT
    assert m.text == F.ENCODED_TEXT + "\n"


def test_thread_links_come_from_message_id_in_reply_to_and_references():
    root, reply, answer = (P.parse(F.message(n)).thread for n in ("inquiry", "reply_quoting", "reply_original_marker"))
    assert root == P.Thread(F.ID_INQUIRY, (), (), None, F.ID_INQUIRY)
    assert reply == P.Thread(F.ID_REPLY, (F.ID_INQUIRY,), (F.ID_INQUIRY,), F.ID_INQUIRY, F.ID_INQUIRY)
    assert answer == P.Thread(F.ID_ANSWER, (F.ID_REPLY,), (F.ID_INQUIRY, F.ID_REPLY), F.ID_REPLY, F.ID_INQUIRY)
    folded = F.message("reply_original_marker").replace(f"References: {F.ID_INQUIRY} ".encode(),
                                                         f"References: {F.ID_INQUIRY}\r\n\t".encode(), 1)
    assert folded != F.message("reply_original_marker")
    assert P.parse(folded).thread == answer                     # a folded header gives the same links


# ---------- quoted text (M4) ----------

def test_a_reply_quoting_an_earlier_message_has_its_quoted_text_separated():
    """ADR 0011 M4: thread linked (above); quoted text separated; what is left is the new text only."""
    m = P.parse(F.message("reply_quoting"))
    quoted = _lines("On Tue, 1 Dec 2026 at 09:00, Fixture Buyer A wrote:",
                    *(f"> {line}" if line else ">" for line in F.INQUIRY_TEXT))
    start = m.text.index("On Tue")
    assert m.quoted_spans == ((start, start + len(quoted)),)
    assert m.text[slice(*m.quoted_spans[0])] == quoted
    assert m.unquoted_text() == _lines(*F.REPLY_NEW_TEXT, "", "", "")
    assert "15 December" not in m.unquoted_text() and "15 December" in m.text


def test_an_original_message_marker_quotes_everything_after_it():
    m = P.parse(F.message("reply_original_marker"))
    start = m.text.index("-----Original Message-----")
    assert m.quoted_spans == ((start, len(m.text.rstrip("\n"))),)
    assert m.unquoted_text() == _lines(*F.ANSWER_NEW_TEXT, "", "\n")


@pytest.mark.parametrize("text, spans", [
    ("> a\n> b", ((0, 7),)),
    ("new\n\n> a\n\n> b\nnew2", ((5, 13),)),
    ("  > indented quote", ((0, 18),)),
    ("a > b is not a quote", ()),
    ("On Monday, A wrote:\n> x", ((0, 23),)),
    ("On Monday, A wrote:\n\n> x", ((0, 24),)),
    ("On Monday, A wrote:\nnot quoted", ()),
    ("x\n----- Original Message -----\ny\n> z", ((2, 36),)),
    ("x\n-----original message-----", ((2, 28),)),
    ("Original Message without hyphens", ()),
    ("", ()),
])
def test_the_quote_rules_are_fixed(text, spans):
    assert P.quoted_spans(text) == spans


# ---------- HTML ----------

def test_html_parts_are_kept_and_never_rendered():
    alt = P.parse(F.message("html_alternative"))
    assert alt.text == "Order FX-1001 (fixture) ships on 18 December 2026."   # the CRLF before a boundary is its own
    html_bytes = F.HTML_BODY.encode("utf-8")
    assert alt.html_parts == (P.HtmlPart(sha256=_sha(html_bytes), size=len(html_bytes)),)
    only = P.parse(F.message("html_only"))
    assert (only.text, only.quoted_spans) == ("", ())
    assert only.html_parts == (P.HtmlPart(sha256=_sha(html_bytes + b"\r\n"), size=len(html_bytes) + 2),)
    for parsed in (alt, only):                      # nothing of the HTML reaches the parsed form, not even escaped
        dumped = parsed.canonical_json()
        for fragment in (F.HTML_ONLY_SENTENCE, "<p>", "script", "rendered", "document.title"):
            assert fragment not in dumped
    assert html_bytes in F.message("html_alternative")       # kept in the original


def _imports(path: Path, package: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                names.add(f"{base}.{node.module}" if node.module else base)
            else:
                names.add(node.module or "")
    return names


FORBIDDEN_STDLIB = ("html", "xml.dom", "xml.sax", "socket", "ssl", "http", "urllib", "smtplib", "imaplib", "poplib",
                    "asyncio", "subprocess", "webbrowser", "ftplib", "telnetlib")
ALLOWED_QMS = {"qms_os.mail", "qms_os.mail.fixtures", "qms_os.mail.parser", "qms_os.evidence.contract",
               "qms_os.retrieval.parsers", "qms_os.documents.fixture_docx", "qms_os.auth.keys"}
# MVP-4 slice 3 (R-128 A, R-143): the provider module also takes the provider spec, the registry's configuration error
# and the runtime mode; its own network and authority checks are in tests/test_mail_sync.py
ALLOWED_QMS_PROVIDER = ALLOWED_QMS | {"qms_os.providers.contract", "qms_os.providers.registry", "qms_os.policy"}
# MVP-4 slice 4 (R-129 A, R-144): the rules mail-facts/1 read a parsed message only; their QMS import is the parser
ALLOWED_QMS_FACTS = {"qms_os.mail.parser"}
# MVP-4 slice 14b (R-157, R-161): the Gmail adapter is the one module of the package that opens a connection, to
# 127.0.0.1 only; what it sends and where to is tested in tests/test_gmail_adapter.py
ALLOWED_QMS_GMAIL = {"qms_os.mail", "qms_os.mail.provider", "qms_os.evidence.contract", "qms_os.providers.contract"}
# MVP-4 slice 14c, part 1 (R-170): the same reads in mode ``live``, over HTTPS to one host; what it reaches is tested in
# tests/test_mail_live.py. ``live.py`` reads the two settings and opens no connection
ALLOWED_QMS_GMAIL_LIVE = {"qms_os.mail.gmail", "qms_os.mail.provider"}
ALLOWED_QMS_LIVE = {"qms_os.auth.keys", "qms_os.policy", "qms_os.providers.registry", "qms_os.mail.gmail_live",
                    "qms_os.mail.google_access", "qms_os.mail.keystore", "qms_os.mail.provider"}
# Part 2 (R-171): the access itself, tested in tests/test_mail_sign_in.py. Only the commands for the operator reach
# outside the package: ``live_access`` asks whether there is an approval, and gives none
ALLOWED_QMS_MAIN = ALLOWED_QMS | {"qms_os.policy", "qms_os.providers.registry"}
ALLOWED_QMS_COMMANDS = {"qms_os.connectors", "qms_os.connectors.gate", "qms_os.policy", "qms_os.services.common",
                        "qms_os.db", "qms_os.mail.gmail_live", "qms_os.mail.google_access",
                        "qms_os.mail.google_sign_in", "qms_os.mail.keystore", "qms_os.mail.live",
                        "qms_os.mail.provider"}
ALLOWED_QMS_ACCESS = {"qms_os.mail.gmail", "qms_os.mail.keystore", "qms_os.mail.provider"}
ALLOWED_QMS_SIGN_IN = {"qms_os.mail.gmail", "qms_os.mail.google_access"}
ALLOWED_STDLIB = {"gmail.py": {"http.client", "socket"}, "gmail_live.py": {"http.client", "ssl"},
                  "google_access.py": {"http.client"}, "live_access.py": {"http.client"},
                  "google_sign_in.py": {"http.server", "socket", "webbrowser"}}


def test_the_mail_package_imports_no_html_parser_no_network_and_no_authority():
    """HTML is never parsed or rendered; nothing opens a connection; and nothing in the package can reach a grant,
    approval, release, signature or send (R-108, R-129): its only QMS imports are listed in ``ALLOWED_QMS``."""
    files = sorted(MAIL_PACKAGE.glob("*.py"))
    assert {f.name for f in files} == {"__init__.py", "__main__.py", "facts.py", "fixtures.py", "parser.py",
                                       "provider.py", "gmail.py", "gmail_live.py", "live.py", "google_access.py",
                                       "google_sign_in.py", "keystore.py", "upload_set.py", "live_access.py"}
    for f in files:
        names = _imports(f, "qms_os.mail")
        bad = [n for n in names if any(n == m or n.startswith(m + ".") for m in FORBIDDEN_STDLIB)]
        assert set(bad) == ALLOWED_STDLIB.get(f.name, set()), f"{f.name}: {bad}"
        qms = {n for n in names if n.startswith("qms_os")} - {"qms_os.mail"}
        allowed_here = {"provider.py": ALLOWED_QMS_PROVIDER, "facts.py": ALLOWED_QMS_FACTS,
                        "gmail.py": ALLOWED_QMS_GMAIL, "gmail_live.py": ALLOWED_QMS_GMAIL_LIVE,
                        "live.py": ALLOWED_QMS_LIVE, "__main__.py": ALLOWED_QMS_MAIN, "keystore.py": set(),
                        "google_access.py": ALLOWED_QMS_ACCESS, "live_access.py": ALLOWED_QMS_COMMANDS,
                        "google_sign_in.py": ALLOWED_QMS_SIGN_IN}.get(f.name, ALLOWED_QMS)
        assert qms <= allowed_here, f"{f.name}: {sorted(qms - allowed_here)}"
    # transitively: importing the parser and fixtures loads no QMS service, route, workflow, auth service or channel
    code = ("import sys, qms_os.mail.parser, qms_os.mail.fixtures; "
            "print('\\n'.join(sorted(m for m in sys.modules if m.startswith('qms_os') or m.startswith('html'))))")
    loaded = set(subprocess.run([sys.executable, "-c", code], cwd=API, capture_output=True, text=True,
                                check=True).stdout.split())
    assert not [m for m in loaded if m.startswith("html")]
    allowed = ALLOWED_QMS | {"qms_os", "qms_os.evidence", "qms_os.retrieval", "qms_os.documents", "qms_os.auth"}
    assert loaded - {"qms_os.mail.__main__"} <= allowed, sorted(loaded - allowed)


# ---------- attachments (M5) ----------

def test_attachments_are_kept_or_refused_with_a_reason():
    """ADR 0011 M5: the message is parsed (and stored, below); each attachment of a type or name not allowed, or with
    content the store's rules refuse, is refused with its reason; text, Markdown and DOCX are kept."""
    m = P.parse(F.message("attachments"))
    assert m.text == "Please find the delivery documents attached.\nFixture Buyer A"
    got = [(a.filename, a.declared_type, a.kept, a.reason) for a in m.attachments]
    assert got == [
        ("delivery-notes.md", "text/markdown", True, None),
        ("procedure.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", True, None),
        ("price-list.pdf", "application/pdf", False, "type_not_allowed"),
        ("forwarded.eml", "message/rfc822", False, "type_not_allowed"),
        ("install.exe", "text/plain", False, "name_not_allowed"),
        ("latin1.txt", "text/plain", False, "content_refused"),
    ]
    md, docx = m.attachments[0], m.attachments[1]
    assert (md.sha256, md.size) == (_sha(F.MARKDOWN_NOTE.encode()), len(F.MARKDOWN_NOTE.encode()))
    assert (docx.sha256, docx.size) == (_sha(fxd02()), len(fxd02()))
    assert all(a.detail for a in m.attachments if not a.kept) and all(a.detail is None for a in m.attachments if a.kept)
    assert m.attachments[3].size is None and m.attachments[3].sha256 is None     # the attached message is not read
    assert set(a.reason for a in m.attachments if a.reason) == set(P.ATTACHMENT_REASONS)


def _with_attachment(header_lines: list[str], payload: bytes) -> bytes:
    b = "=_t"
    head = (b"Message-ID: <t.1@customer-a.example>\r\nDate: Tue, 01 Dec 2026 09:00:00 +0000\r\n"
            b"From: buyer.a@customer-a.example\r\nTo: sales@fixture-org.example\r\nMIME-Version: 1.0\r\n"
            b'Content-Type: multipart/mixed; boundary="=_t"\r\n\r\n')
    return (head + f"--{b}\r\nContent-Type: text/plain\r\n\r\nBody\r\n--{b}\r\n".encode()
            + "".join(f"{h}\r\n" for h in header_lines).encode() + b"\r\n" + payload + f"\r\n--{b}--\r\n".encode())


DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ATTACHMENT_RULES = {                                # label: (the part's headers, its payload, the reason or None)
    "another type's extension": (["Content-Type: text/markdown",
                                  'Content-Disposition: attachment; filename="notes.txt"'], b"x", "name_not_allowed"),
    "no file name": (["Content-Type: text/plain", "Content-Disposition: attachment"], b"x", "name_not_allowed"),
    "a path in the file name": (["Content-Type: text/plain", 'Content-Disposition: attachment; filename="a/b.txt"'],
                                b"x", "name_not_allowed"),
    "an image": (["Content-Type: image/png", 'Content-Disposition: attachment; filename="a.png"'], b"\x89PNG",
                 "type_not_allowed"),
    "an unnamed type": (["Content-Type: application/octet-stream",
                         'Content-Disposition: attachment; filename="a.txt"'], b"x", "type_not_allowed"),
    "an attached message": (["Content-Type: message/rfc822", 'Content-Disposition: attachment; filename="a.eml"'],
                            b"Subject: inner (fixture)\r\n\r\nx", "type_not_allowed"),
    "a DOCX that is none": ([f"Content-Type: {DOCX_TYPE}", "Content-Transfer-Encoding: base64",
                             'Content-Disposition: attachment; filename="a.docx"'],
                            base64.b64encode(b"PK not a real package"), "content_refused"),
    "a NUL character in text": (["Content-Type: text/plain", "Content-Transfer-Encoding: base64",
                                 'Content-Disposition: attachment; filename="a.txt"'], base64.b64encode(b"a\x00b"),
                                "content_refused"),
    "text that is not UTF-8": (["Content-Type: text/plain", "Content-Transfer-Encoding: base64",
                                'Content-Disposition: attachment; filename="a.txt"'], base64.b64encode(b"a\xffb"),
                               "content_refused"),
    "an upper-case extension": (["Content-Type: text/plain", 'Content-Disposition: attachment; filename="a.TXT"'],
                                b"plain", None),
    "named inline text": (['Content-Type: text/plain; name="inline.txt"'], b"named inline text is an attachment", None),
}


@pytest.mark.parametrize("rule", list(ATTACHMENT_RULES))
def test_each_attachment_rule(rule):
    headers, payload, reason = ATTACHMENT_RULES[rule]
    (a,) = P.parse(_with_attachment(headers, payload)).attachments
    assert (a.kept, a.reason) == (reason is None, reason)


# ---------- refusals of the whole message ----------

def _inquiry(old: bytes, new: bytes) -> bytes:
    data = F.message("inquiry")
    assert data.count(old) >= 1
    return data.replace(old, new, 1)


def _with_header(name: str, value: bytes, times: int = 1) -> bytes:
    """The inquiry with this header, ``times`` over, in place of its own."""
    head, body = F.message("inquiry").split(b"\r\n\r\n", 1)
    line = name.encode() + b": " + value
    kept = [h for h in head.split(b"\r\n") if not h.lower().startswith(name.lower().encode() + b":")]
    return b"\r\n".join([line] * times + kept) + b"\r\n\r\n" + body


def _defects(size: int) -> bytes:
    """A header value of about ``size`` bytes in which the package finds thousands of defects."""
    line = b"\\a" * 450 + b"\r\n "
    return line * (size // len(line)) + b" <x@customer-a.example>"


def _comments(depth: int, inside: str = "") -> str:
    """Comments nested ``depth`` deep and closed again, folded over two lines so that each stays short."""
    return "(" * depth + inside + "\r\n " + ")" * depth


def _multipart(subtype: str, inner: bytes) -> bytes:
    return _inquiry(b"Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 7bit\r\n",
                    f'Content-Type: multipart/{subtype}; boundary="=_b"\r\n'.encode()).split(b"\r\n\r\n")[0] \
        + b"\r\n\r\n" + inner


def _part(n: int) -> bytes:
    return f"--=_b\r\nContent-Type: text/plain\r\n\r\npart {n}\r\n".encode()


def _nested(depth: int) -> bytes:
    inner = b"Content-Type: text/plain\r\n\r\ndeep\r\n"
    for level in range(depth - 1, 0, -1):
        inner = (f'Content-Type: multipart/mixed; boundary="=_{level}"\r\n\r\n--=_{level}\r\n'.encode() + inner
                 + f"--=_{level}--\r\n".encode())
    return _multipart("mixed", b"--=_b\r\n" + inner + b"--=_b--\r\n")


REFUSALS = {
    "over the size limit": (lambda: F.message("inquiry") + (b"y" * 900 + b"\r\n") * 1200, "too_large"),
    "a NUL byte": (lambda: F.message("inquiry") + b"\x00", "nul_byte"),
    "a line over 998 bytes": (lambda: F.message("inquiry") + b"x" * 999 + b"\r\n", "line_too_long"),
    "a non-ASCII header": (lambda: _inquiry(b"Subject: Delivery", b"Subject: Deliv\xc3\xa9ry"), "non_ascii_header"),
    "an unparseable date": (lambda: _inquiry(b"Tue, 01 Dec 2026 09:00:00 +0000", b"not a date"), "parse_defect"),
    "a malformed address header": (lambda: _with_header("Cc", b", :@>"), "parse_defect"),
    "comments nested too deep": (lambda: _with_header("Cc", (_comments(21) + " x@customer-a.example").encode()),
                                 "parse_defect"),
    "a multipart with no boundary": (lambda: _inquiry(b"text/plain; charset=utf-8", b"multipart/mixed"),
                                     "parse_defect"),
    "bad base64": (lambda: _inquiry(b"Content-Transfer-Encoding: 7bit", b"Content-Transfer-Encoding: base64")
                   .replace(b"Hello Sales Desk,", b"SGVsbG8=x", 1), "parse_defect"),
    "no Message-ID": (lambda: _inquiry(b"Message-ID: <inquiry.0001@customer-a.example>\r\n", b""), "missing_header"),
    "no From": (lambda: _inquiry(b"From: Fixture Buyer A <buyer.a@customer-a.example>\r\n", b""), "missing_header"),
    "no Date": (lambda: _inquiry(b"Date: Tue, 01 Dec 2026 09:00:00 +0000\r\n", b""), "missing_header"),
    "two Subject headers": (lambda: _inquiry(b"Subject:", b"Subject: one\r\nSubject:"), "duplicate_header"),
    "two Message-ID headers": (lambda: _inquiry(b"Date:", b"Message-ID: <x.2@customer-a.example>\r\nDate:"),
                               "duplicate_header"),
    "two ids in Message-ID": (lambda: _inquiry(b"<inquiry.0001@customer-a.example>",
                                               b"<a.1@customer-a.example> <b.2@customer-a.example>"), "bad_message_id"),
    "text beside the ids in References": (lambda: _inquiry(b"MIME-Version", b"References: <a@b.example> note\r\n"
                                                                            b"MIME-Version"), "bad_message_id"),
    "a reply to itself": (lambda: _inquiry(b"MIME-Version", b"In-Reply-To: <inquiry.0001@customer-a.example>\r\n"
                                                            b"MIME-Version"), "bad_message_id"),
    "two From addresses": (lambda: _inquiry(b"Fixture Buyer A <buyer.a@customer-a.example>",
                                            b"a@customer-a.example, b@customer-a.example"), "bad_address"),
    "an address without a user": (lambda: _inquiry(b"<buyer.a@customer-a.example>", b'<""@customer-a.example>'),
                                  "bad_address"),
    "a date without a time zone": (lambda: _inquiry(b"+0000", b"-0000"), "bad_date"),
    "multipart/signed": (lambda: _multipart("signed", _part(1) + b"--=_b--\r\n"), "unsupported_multipart"),
    "too many parts": (lambda: _multipart("mixed", b"".join(_part(n) for n in range(P.MAX_PARTS)) + b"--=_b--\r\n"),
                       "too_many_parts"),
    "nested too deep": (lambda: _nested(P.MAX_DEPTH + 1), "too_deep"),
    "too many parts, attached mails included": (lambda: ALL_PARTS["side by side in an attached mail"](101),
                                                "too_many_parts"),
    "comments nested too deep in an attached mail": (lambda: NESTED["comments in an attached mail"][0](21),
                                                     "parse_defect"),
    "headers over 64 KB": (lambda: _with_header_bytes("all headers", "one long header", 65537), "too_large"),
    "Content- headers over 16 KB": (lambda: _with_header_bytes("Content- headers", "one long header", 16385),
                                    "too_large"),
    "binary transfer encoding": (lambda: _inquiry(b"Content-Transfer-Encoding: 7bit",
                                                  b"Content-Transfer-Encoding: binary"),
                                 "unsupported_transfer_encoding"),
    "a Latin-1 body": (lambda: _inquiry(b"charset=utf-8", b"charset=iso-8859-1"), "unsupported_charset"),
    "a body that is not UTF-8": (lambda: _inquiry(b"Hello Sales", b"H\xffllo Sales"), "undecodable_text"),
    "too much work": (lambda: _with_header("To", _defects(4000)), "too_much_work"),
    "a NUL character in an encoded body": (lambda: _inquiry(b"Content-Transfer-Encoding: 7bit",
                                                            b"Content-Transfer-Encoding: base64").split(b"\r\n\r\n")[0]
                                           + b"\r\n\r\n" + base64.b64encode(b"a\x00b") + b"\r\n", "undecodable_text"),
}


def test_the_refusal_cases_start_from_a_message_that_parses():
    for builder in (lambda: _multipart("mixed", _part(1) + b"--=_b--\r\n"), lambda: _nested(P.MAX_DEPTH),
                    lambda: _multipart("mixed", b"".join(_part(n) for n in range(P.MAX_PARTS - 1)) + b"--=_b--\r\n")):
        P.require_synthetic(P.parse(builder()))
    assert len(F.message("inquiry")) < MAIL_MAX_BYTES < len(REFUSALS["over the size limit"][0]())


@pytest.mark.parametrize("case", list(REFUSALS))
def test_each_refusal_gives_its_reason(case):
    build, reason = REFUSALS[case]
    with pytest.raises(P.MailRefused) as e:
        P.parse(build())
    assert e.value.reason == reason, str(e.value)


def test_every_message_refusal_reason_is_exercised():
    assert {reason for _, reason in REFUSALS.values()} == set(P.MESSAGE_REASONS)


# ---------- headers the email package fails on (R-164) ----------
# On some malformed headers the package raises an error of its own instead of reporting a defect; which headers, and
# which error, depends on the Python version. Every such message is refused as ``parse_defect``.

ADDRESS_HEADERS = ("From", "To", "Cc", "Reply-To", "Sender")
MALFORMED = (b'"', b"a@", b'"a" <', b", :@>")
# each seen from the package
PACKAGE_ERRORS = (IndexError, AttributeError, TypeError, UnboundLocalError, RecursionError)
NESTED_COMMENTS = {              # the package reads a comment in a comment by calling itself; each line under 998 bytes
    "Content-Type of the message": lambda: _with_header("Content-Type", b"(" * 950),              # in _parse_bytes
    "Content-Type of a part": lambda: _with_attachment(["Content-Type: text/plain; " + "(" * 900], b"x"),    # there too
    "To": lambda: _with_header("To", b"(" * 900),                                                 # in _check_headers
}


def _outcome(data: bytes) -> str:
    """"parsed", the reason of the refusal, or the error that escaped the parser, which must never be."""
    try:
        P.parse(data)
    except P.MailRefused as e:
        return e.reason
    except Exception as e:
        return f"escaped: {type(e).__name__}"
    return "parsed"


def _fail_on(monkeypatch, header: str, error: type[Exception]) -> None:
    """The email package raises ``error`` whenever it reads ``header``, on every Python version."""
    read = P._POLICY.header_factory

    def failing(name, value):
        if name.lower() == header.lower():
            raise error("the email package failed (test)")
        return read(name, value)

    monkeypatch.setattr(P, "_POLICY", P._POLICY.clone(header_factory=failing))


@pytest.mark.parametrize("value", MALFORMED, ids=repr)
@pytest.mark.parametrize("header", ADDRESS_HEADERS)
def test_a_malformed_address_header_is_refused_or_read_and_never_another_error(header, value):
    assert _outcome(_with_header(header, value)) in ("parsed", *P.MESSAGE_REASONS)


@pytest.mark.parametrize("case", list(NESTED_COMMENTS))
def test_a_header_of_deeply_nested_comments_is_refused_or_read_and_never_another_error(case):
    data = NESTED_COMMENTS[case]()
    assert max(len(line) for line in data.split(b"\r\n")) < 998
    assert _outcome(data) in ("parsed", *P.MESSAGE_REASONS)


# Comments nested deeper than ``MAX_COMMENT_DEPTH`` are refused before the package reads them: it calls itself for each
# one, so whether it could read them, now or a second time, would depend on the caller's stack.

def _in_header(name: str, value: str):
    return lambda c: _with_header(name, value.replace("@@", c).encode())


def _in_part(*headers: str):
    return lambda c: _with_attachment([h.replace("@@", c) for h in headers], b"x")


COMMENTED = {                                               # where the comments stand; without them each is accepted
    **{name: _in_header(name, "@@ x@customer-a.example") for name in ADDRESS_HEADERS},
    "Date": _in_header("Date", "Tue, 01 Dec 2026 09:00:00 +0000 @@"),
    "Content-Type": _in_header("Content-Type", "text/plain @@; charset=utf-8"),
    "Content-Disposition": _in_header("Content-Disposition", "inline @@"),
    "a part's Content-Type": _in_part("Content-Type: text/plain @@",
                                      'Content-Disposition: attachment; filename="a.txt"'),
    "a part's Content-Disposition": _in_part("Content-Type: text/plain",
                                             'Content-Disposition: attachment @@; filename="a.txt"'),
}


def _from_depth(frames: int, data: bytes) -> str:
    return _outcome(data) if frames == 0 else _from_depth(frames - 1, data)


@pytest.mark.parametrize("place", list(COMMENTED))
def test_twenty_nested_comments_are_read_and_twenty_one_are_refused(place):
    assert P.MAX_COMMENT_DEPTH >= 20
    assert _outcome(COMMENTED[place](_comments(20))) == "parsed"
    assert _outcome(COMMENTED[place](_comments(21))) == "parse_defect"


@pytest.mark.parametrize("place", list(COMMENTED))
def test_no_depth_of_nested_comments_gives_another_error(place):
    """Every depth from 200 to 520: at one of them the package used to fail on its second reading only."""
    assert {_outcome(COMMENTED[place](_comments(n))) for n in range(200, 521)} == {"parse_defect"}


@pytest.mark.parametrize("place", list(COMMENTED))
def test_a_message_gives_the_same_result_from_a_shallow_and_a_deep_call_stack(place):
    """Several depths, because a nested comment takes two or three stack frames, depending on the Python version."""
    for depth in (0, 20, 21, 100, 150, 200, 250, 300):
        data = COMMENTED[place](_comments(depth))
        assert _from_depth(550, data) == _from_depth(0, data)


# Each message is parsed on a thread of its own, so the caller's call stack never decides the result, and nesting on
# which Python stops refuses it. The fixed limits of R-165 and R-166 (below) refuse these six long before that,
# so the tests of the thread lift them (``_lift_limits``): it must hold on its own, whatever nests next.

RFC822 = b"Content-Type: message/rfc822\r\n\r\n"


def _attached(kind: str, before: str = "", after: str = "x"):
    return lambda n: _with_attachment([f"Content-Type: message/{kind}"], (
        before + "Content-Type: text/plain " + _comments(n) + "\r\n\r\n" + after).encode())


def _mails_in_mails(n: int, innermost: bytes = b"\r\nx") -> bytes:
    """``n`` mails attached inside each other."""
    return _with_attachment(["Content-Type: message/rfc822"], RFC822 * (n - 1) + innermost)


def _multiparts_in_a_mail(n: int) -> bytes:
    """``n`` multiparts inside each other in an attached mail. It is itself 800 mails deep, because a thousand
    multiparts alone would take seconds to read each time."""
    opened = b"".join(b'Content-Type: multipart/mixed; boundary="=_%d"\r\n\r\n--=_%d\r\n' % (i, i) for i in range(n))
    return _mails_in_mails(800, opened + b"\r\nx\r\n" + b"".join(b"--=_%d--\r\n" % i for i in reversed(range(n))))


NESTED = {                                                  # what nests, and a depth that every Python version refuses
    "comments in an attached mail": (_attached("rfc822"), 900),
    "comments in message/external-body": (_attached("external-body"), 900),
    "comments in message/partial": (_attached("partial"), 900),
    "comments in the second block of message/delivery-status": (
        _attached("delivery-status", "Reporting-MTA: dns; mail.customer-a.example\r\n\r\n", after=""), 900),
    "mails attached inside each other": (_mails_in_mails, 1100),
    "multiparts inside an attached mail": (_multiparts_in_a_mail, 300),
}


def _lift_limits(monkeypatch) -> None:
    monkeypatch.setattr(P, "MAX_ALL_PARTS", 10**6)
    monkeypatch.setattr(P, "MAX_COMMENT_DEPTH", 10**6)
    monkeypatch.setattr(P, "MAX_HEADER_BYTES", 10**9)
    monkeypatch.setattr(P, "MAX_CONTENT_HEADER_BYTES", 10**9)


def around_the_boundary(case: str) -> tuple[int, range]:
    """The first depth that is refused, found here because it depends on the Python version, and four depths on each
    side of it."""
    build, refused = NESTED[case]
    read = 1
    assert (_outcome(build(read)), _outcome(build(refused))) == ("parsed", "parse_defect")
    while refused - read > 1:
        middle = (read + refused) // 2
        if _outcome(build(middle)) == "parsed":
            read = middle
        else:
            refused = middle
    return refused, range(refused - 4, refused + 4)


@pytest.mark.parametrize("case", list(NESTED))
def test_what_nests_in_an_attached_mail_gives_the_same_result_from_every_call_stack(monkeypatch, case):
    _lift_limits(monkeypatch)
    first_refused, depths = around_the_boundary(case)
    for depth in depths:
        data = NESTED[case][0](depth)
        assert max(len(line) for line in data.split(b"\r\n")) < 998
        expected = "parsed" if depth < first_refused else "parse_defect"
        assert {_from_depth(frames, data) for frames in (0, 550)} == {expected}, depth


STAGES = ("_preflight", "_check_headers", "_thread", "_date", "_addresses", "_leaves", "_payload", "quoted_spans")


def _stage_raises(monkeypatch, stage: str, error: BaseException) -> None:
    def failing(*args):
        raise error
    monkeypatch.setattr(P, stage, failing)


@pytest.mark.parametrize("stage", STAGES)
def test_a_recursion_error_anywhere_in_the_work_refuses_the_message(monkeypatch, stage):
    _stage_raises(monkeypatch, stage, RecursionError("too deep (test)"))
    assert _outcome(F.message("inquiry")) == "parse_defect"


@pytest.mark.parametrize("error", [P.MailRefused("bad_date", "a refusal (test)"), ValueError("our mistake (test)"),
                                   MemoryError("no memory (test)"), KeyboardInterrupt(), SystemExit(3)], ids=repr)
@pytest.mark.parametrize("stage", STAGES)
def test_every_other_error_reaches_the_caller_unchanged_and_nothing_is_printed(monkeypatch, capfd, stage, error):
    _stage_raises(monkeypatch, stage, error)
    with pytest.raises(type(error)) as raised:
        P.parse(F.message("inquiry"))
    assert raised.value is error
    assert capfd.readouterr() == ("", "")


def test_a_caller_without_room_gets_its_own_error_and_never_a_refusal():
    """The caller's own RecursionError says nothing about the message, so it must not be recorded as refused."""
    data, results = F.message("inquiry"), []
    while results[-3:] != ["escaped: RecursionError"] * 3:
        try:
            results.append(_from_depth(700 + len(results), data))
        except RecursionError:                              # not even the test's own calls fit any more
            break
    for thread in threading.enumerate():                    # one whose caller failed while it waited still ends itself
        if thread.name == "mail-parse" and thread.is_alive():
            thread.join(60)
    assert set(results) == {"parsed", "escaped: RecursionError"}


def test_each_message_is_parsed_on_a_new_thread_that_is_gone_afterwards(monkeypatch):
    seen, date = [], P._date
    monkeypatch.setattr(P, "_date", lambda msg: (seen.append(threading.current_thread()), date(msg))[1])
    for _ in range(3):
        P.parse(F.message("inquiry"))
        assert not seen[-1].is_alive()
    assert len(set(seen)) == 3 and threading.current_thread() not in seen


# ---------- attached mails: fixed limits while the package splits the message (R-165) ----------
# The package splits an attached mail like the message itself, and reads some of its headers, before the parser sees
# anything of it. So every part it makes is counted and every structured header it reads is limited, wherever it stands.

def _attached_mail(inner: bytes) -> bytes:
    """Four parts besides those in ``inner``: the message, its text, the attachment and the mail in it, a multipart."""
    return _with_attachment(["Content-Type: message/rfc822"],
                            b'Content-Type: multipart/mixed; boundary="=_b"\r\n\r\n' + inner + b"--=_b--\r\n")


def _multiparts(n: int, inside: bytes = b"\r\nx\r\n") -> bytes:
    return (b"".join(b'Content-Type: multipart/mixed; boundary="=_%d"\r\n\r\n--=_%d\r\n' % (i, i) for i in range(n))
            + inside + b"".join(b"--=_%d--\r\n" % i for i in reversed(range(n))))


ALL_PARTS = {                                               # a message of exactly n parts, the message itself counted
    "side by side in an attached mail": lambda n: _attached_mail(b"".join(_part(i) for i in range(n - 4))),
    "mails attached inside each other": lambda n: _mails_in_mails(n - 3),
    "multiparts nested inside an attached mail": lambda n: _with_attachment(["Content-Type: message/rfc822"],
                                                                            _multiparts(n - 4)),
    "blocks of a delivery status": lambda n: _with_attachment(
        ["Content-Type: message/delivery-status"], b"\r\n".join([b"Action: failed\r\n"] * (n - 3))),
}


def _made(monkeypatch) -> list[int]:
    """Counts the parts the package makes from here on."""
    made = [0]

    class Counted(P.EmailMessage):
        def __init__(self, policy=None):
            made[0] += 1
            super().__init__(policy)
    monkeypatch.setattr(P, "EmailMessage", Counted)
    return made


@pytest.mark.parametrize("case", list(ALL_PARTS))
def test_a_hundred_parts_are_read_and_a_hundred_and_one_are_refused(case):
    for n, result in ((99, "parsed"), (100, "parsed"), (101, "too_many_parts"), (300, "too_many_parts")):
        data = ALL_PARTS[case](n)
        assert sum(1 for _ in message_from_bytes(data, policy=policy.default).walk()) == n      # counted independently
        assert _outcome(data) == result


def test_the_limits_for_the_messages_own_parts_are_unchanged():
    assert (P.MAX_ALL_PARTS, P.MAX_PARTS, P.MAX_DEPTH, P.MAX_COMMENT_DEPTH) == (100, 50, 4, 20)
    assert (P.MAX_HEADER_BYTES, P.MAX_CONTENT_HEADER_BYTES) == (65536, 16384)
    for case, words in (("too many parts", "at most 50 parts"), ("nested too deep", "at most 4 levels")):
        with pytest.raises(P.MailRefused, match=words):
            P.parse(REFUSALS[case][0]())


@pytest.mark.parametrize("case", [c for c in NESTED if c.startswith("comments")])
def test_twenty_nested_comments_in_an_attached_mail_are_read_and_twenty_one_are_refused(case):
    results = {n: _outcome(NESTED[case][0](n)) for n in (0, 20, 21, 200, 484, 486, 700)}
    assert results == {n: "parsed" if n <= 20 else "parse_defect" for n in results}


def test_a_message_of_nine_hundred_levels_is_refused_without_being_split_to_the_end(monkeypatch):
    data = _with_attachment(["Content-Type: message/rfc822"], _multiparts(900))
    made = _made(monkeypatch)
    assert _outcome(data) == "too_many_parts"
    assert made == [P.MAX_ALL_PARTS]                        # of more than 900: the next one was never made


def _forget_charset(name: str) -> None:
    """What a new process has: Python has not loaded this character set yet, and loading it takes more stack frames."""
    others = [getattr(encodings, f) for f in ("_alias_mbcs", "win32_code_page_search_function")    # Windows only
              if hasattr(encodings, f)]
    for search in (encodings.search_function, *others):
        codecs.unregister(search)
    encodings._cache.clear()
    sys.modules.pop(f"encodings.{name}", None)
    for search in (encodings.search_function, *others):     # in their order, which decides how many are asked
        codecs.register(search)


def test_nothing_that_is_accepted_comes_near_pythons_own_limit(monkeypatch):
    """The deepest messages the fixed limits let through are read with half of Python's room already used, also by a
    new process. So neither a restart nor a little less room in a new Python version refuses a stored message."""
    header = f"Content-Type: text/plain {_comments(20)}; name*=koi8_r''%C1\r\n\r\nx".encode()
    deepest = [ALL_PARTS[case](100) for case in ALL_PARTS] + [_mails_in_mails(97, header)]
    assert _outcome(_mails_in_mails(98, header)) == "too_many_parts"
    _on_the_callers_thread(monkeypatch)
    for data in deepest:
        _forget_charset("koi8_r")
        assert (_from_depth(500, data), _from_depth(0, data)) == ("parsed", "parsed")


# ---------- all headers together: fixed limits on their size (R-166) ----------
# The package reads a long header slowly, many short ones too, and the Content- headers slowest of all. So the bytes of
# all headers are counted as they stand in the original, wherever they are, before the package reads any of them.

HEADER_LIMITS = {                                           # label: (the limit, the headers it counts, the refusal)
    "all headers": (65536, "", "^the headers of a message may hold at most 65536 bytes in all"),
    "Content- headers": (16384, "content-", "^the Content- headers of a message may hold at most 16384 bytes in all"),
}


def _header_bytes(data: bytes, prefix: str = "") -> int:
    """The bytes of the headers whose name starts with ``prefix``, counted apart from the parser: every part of the
    message as the package splits it, each header with its name, colon, space, folded value and line end."""
    return sum(len(name) + len(value) + 4 for part in message_from_bytes(data, policy=policy.default).walk()
               for name, value in part.raw_items() if name.lower().startswith(prefix))


def _filler(name: str, size: int) -> bytes:
    """One header of exactly ``size`` bytes with its line end, folded into lines of at most 902 bytes. The package reads
    it as plain text, whatever its name starts with."""
    room, lines = size - len(name) - 4, []
    while room > 900:
        lines.append("x" * 880)
        room -= 883                                         # with the line break and the space before the next line
    return (f"{name}: " + "\r\n ".join([*lines, "x" * room]) + "\r\n").encode()


def _fillers(name: str, size: int, count: int) -> list[bytes]:
    """``count`` headers of ``size`` bytes together."""
    return [_filler(name, size // count + (size % count if i == 0 else 0)) for i in range(count)]


def _headers_in_the_message(fillers: list[bytes]) -> bytes:
    return b"".join(fillers) + F.message("inquiry")


def _headers_in_parts(fillers: list[bytes]) -> bytes:
    return _multipart("mixed", b"".join(b"--=_b\r\n" + f + b"\r\npart\r\n" for f in fillers) + b"--=_b--\r\n")


def _headers_in_an_attached_mail(fillers: list[bytes]) -> bytes:
    """Half of them in the attached mail itself, the others in one of its parts."""
    half = len(fillers) // 2
    return _with_attachment(["Content-Type: message/rfc822"], b"".join(fillers[:half])
                            + b'Content-Type: multipart/mixed; boundary="=_b"\r\n\r\n--=_b\r\n'
                            + b"".join(fillers[half:]) + b"\r\nx\r\n--=_b--\r\n")


HEADER_PLACES = {                                           # where the headers stand, and how many fill the message up
    "one long header": (_headers_in_the_message, 1),
    "many short headers": (_headers_in_the_message, 400),
    "headers spread over parts": (_headers_in_parts, 40),
    "headers inside an attached mail": (_headers_in_an_attached_mail, 6),
}


def _with_header_bytes(limit: str, place: str, size: int) -> bytes:
    """A message whose headers, those that ``limit`` counts, hold exactly ``size`` bytes."""
    prefix = HEADER_LIMITS[limit][1]
    build, count = HEADER_PLACES[place]
    name = "Content-Fixture" if prefix else "X-Fixture"
    empty = [_filler(name, 30)] * count
    data = build(_fillers(name, size - (_header_bytes(build(empty), prefix) - 30 * count), count))
    assert _header_bytes(data, prefix) == size and max(len(line) for line in data.split(b"\r\n")) < 998
    return data


def _refusal(data: bytes) -> str:
    """"parsed", or the reason and the text of the refusal."""
    try:
        P.parse(data)
    except P.MailRefused as e:
        return f"{e.reason}: {e}"
    return "parsed"


@pytest.mark.parametrize("place", list(HEADER_PLACES))
@pytest.mark.parametrize("limit", list(HEADER_LIMITS))
def test_headers_at_the_limit_are_read_and_one_byte_more_is_refused(limit, place):
    most, _, words = HEADER_LIMITS[limit]
    for size, result in ((most - 1, "parsed"), (most, "parsed"), (most + 1, "too_large"), (4 * most, "too_large")):
        data = _with_header_bytes(limit, place, size)
        assert _outcome(data) == result
        if result != "parsed":
            with pytest.raises(P.MailRefused, match=words if size == most + 1 else "^the (Content- )?headers of"):
                P.parse(data)


def test_the_name_of_a_content_header_counts_in_any_case_and_other_names_do_not():
    most = P.MAX_CONTENT_HEADER_BYTES
    assert [_outcome(_headers_in_the_message([_filler(name, most)]))
            for name in ("content-fixture", "CONTENT-FIXTURE", "X-Content-Fixture", "Contents", "Content")] \
        == ["too_large"] * 2 + ["parsed"] * 3


@pytest.mark.parametrize("place", list(HEADER_PLACES))
@pytest.mark.parametrize("limit", list(HEADER_LIMITS))
def test_the_headers_of_two_messages_read_one_after_the_other_do_not_add_up(limit, place):
    data = _with_header_bytes(limit, place, HEADER_LIMITS[limit][0])
    for _ in range(3):
        assert _outcome(data) == "parsed"


@pytest.mark.parametrize("limit", list(HEADER_LIMITS))
def test_the_headers_of_two_messages_read_at_the_same_time_do_not_add_up(monkeypatch, limit):
    """Both readings wait for each other at every header, so each one's headers are counted between the other's."""
    data = _with_header_bytes(limit, "many short headers", HEADER_LIMITS[limit][0])
    both, met, outcomes = threading.Barrier(2, timeout=30), [], []
    count = P._Policy.header_source_parse

    def in_step(self, sourcelines):
        try:
            both.wait()
            met.append(sourcelines[0])
        except threading.BrokenBarrierError:                # the other one was refused and waits no more
            pass
        return count(self, sourcelines)

    def read():
        outcomes.append(_outcome(data))
        if "too_large" in outcomes:
            both.abort()

    monkeypatch.setattr(P._Policy, "header_source_parse", in_step)
    readers = [threading.Thread(target=read) for _ in range(2)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    assert outcomes.count("too_large") == 0
    assert outcomes == ["parsed", "parsed"]
    assert len(met) == 2 * len([line for line in data.split(b"\r\n\r\n")[0].split(b"\r\n") if line[:1] != b" "])


def _to_a_thousand_recipients() -> bytes:
    people = [f"Fixture Person {i:04} <person.{i:04}@customer-a.example>" for i in range(1000)]
    return _with_header("To", ",\r\n ".join(people).encode())


def test_a_message_to_a_thousand_recipients_is_read():
    data = _to_a_thousand_recipients()
    assert 50_000 < _header_bytes(data) < P.MAX_HEADER_BYTES
    parsed = P.require_synthetic(P.parse(data))
    assert [a.address for a in parsed.to] == [f"person.{i:04}@customer-a.example" for i in range(1000)]


def _with_forty_attachments(declared: str, ending: str) -> tuple[list[str], bytes]:
    names = [f"fixture-{i:02}-".ljust(100 - len(ending), "n") + ending for i in range(40)]
    assert {len(name) for name in names} == {100}
    parts = "".join(f'--=_b\r\nContent-Type: {declared}; name="{name}"\r\nContent-Transfer-Encoding: base64\r\n'
                    f'Content-Disposition: attachment; filename="{name}"\r\n\r\n'
                    f"{base64.b64encode(b'x').decode()}\r\n" for name in names)
    return names, _multipart("mixed", parts.encode() + b"--=_b--\r\n")


@pytest.mark.parametrize("declared, ending", [("text/plain", ".txt"), (DOCX_TYPE, ".docx")])
def test_a_message_with_forty_attachments_with_long_names_is_read(declared, ending):
    names, data = _with_forty_attachments(declared, ending)
    assert 10_000 < _header_bytes(data, "content-") < P.MAX_CONTENT_HEADER_BYTES
    parsed = P.parse(data)
    assert [(a.filename, a.declared_type) for a in parsed.attachments] == [(name, declared) for name in names]
    assert {a.kept for a in parsed.attachments} == {ending == ".txt"}               # the "x" is no DOCX


def _filled(before: bytes, piece: bytes, after: bytes) -> bytes:
    """A header value of almost 1 MiB: whole pieces in lines of about 960 bytes."""
    line = piece * (960 // len(piece)) + b"\r\n "
    return before + line * ((MAIL_MAX_BYTES - 2000) // len(line)) + after


SLOW_HEADERS = {                                            # accepted before; one reading took 10 to 29 minutes (R-165)
    "To full of comments": ("To", b"", b"(a)", b"x@customer-a.example"),
    "Content-Type full of comments": ("Content-Type", b"text/plain ", b"(a)", b""),
    "Content-Type full of words": ("Content-Type", b'text/plain; name="', b"a ", b'"'),
}


def _headers_read(monkeypatch) -> list[tuple[str, int]]:
    """The name and length of every header value the package reads from here on. It is stopped at a long one, which
    would take it minutes."""
    read, seen = P._POLICY.header_factory, []

    def counting(name, value):
        seen.append((name, len(value)))
        if len(value) > 100_000:
            raise RuntimeError("a long header is being read (test)")
        return read(name, value)
    monkeypatch.setattr(P, "_POLICY", P._POLICY.clone(header_factory=counting))
    return seen


@pytest.mark.parametrize("case", list(SLOW_HEADERS))
def test_a_header_of_a_mebibyte_is_refused_without_any_header_being_read(monkeypatch, case):
    name, *value = SLOW_HEADERS[case]
    data = _with_header(name, _filled(*value))
    assert 1_000_000 < len(data) <= MAIL_MAX_BYTES
    seen = _headers_read(monkeypatch)
    assert _outcome(F.message("inquiry")) == "parsed" and len(seen) > 6                         # it does count
    seen.clear()
    outcome = _refusal(data)
    assert len(seen) == 0
    assert outcome.startswith("too_large: the headers")


@pytest.mark.parametrize("case", list(SLOW_HEADERS))
def test_a_header_of_a_mebibyte_in_an_attached_mail_is_refused_without_being_read(monkeypatch, case):
    name, *value = SLOW_HEADERS[case]
    data = _with_attachment(["Content-Type: message/rfc822"], name.encode() + b": " + _filled(*value) + b"\r\n\r\nx")
    assert 1_000_000 < len(data) <= MAIL_MAX_BYTES
    seen = _headers_read(monkeypatch)
    outcome = _refusal(data)
    assert seen and max(length for _, length in seen) < 100                 # only what the package needs to get there
    assert outcome.startswith("too_large: the headers")


# ---------- the work of one reading: a fixed limit, whatever the shape of the message (R-167) ----------
# Within all limits above, one mail could still keep the parser busy for minutes: the package reads some headers again
# for every part, and thousands of defects are slow. So the work itself is counted, in steps and not in seconds.

def _long_lines(name: str, before: bytes, piece: bytes, after: bytes, size: int) -> bytes:
    line = piece * (900 // len(piece)) + b"\r\n "
    return name.encode() + b": " + before + b"\r\n " + line * (size // len(line)) + after + b"\r\n"


def _one_header_for_many_parts(size: int) -> bytes:
    """An attached mail whose multipart has a Content-Type full of at-signs and 96 parts, read for each of them."""
    return _with_attachment(["Content-Type: message/rfc822"], _long_lines(
        "Content-Type", b'multipart/mixed; boundary="=_b"; name=', b"@", b"", size)
        + b"\r\n" + b"--=_b\r\n\r\nx\r\n" * 96 + b"--=_b--\r\n")


SLOW_SHAPES = {                                             # label: (the message, what one reading of it took in R-166)
    "a Content-Type of 16 KB read for every part": lambda: _one_header_for_many_parts(15_500),              # 155 s
    "a Content-Type of 4 KB read for every part": lambda: _one_header_for_many_parts(3_700),                # 16 s
    "a To header full of defects": lambda: _with_header("To", _defects(63_000)),                            # 108 s
    "1 MiB of many parts": lambda: _with_attachment(                                                        # 32 s
        ["Content-Type: message/rfc822"], _multiparts(96, b"\r\n" + b"\n" * (MAIL_MAX_BYTES - 10_000))),
}


def _works(monkeypatch) -> list:
    """The counters of all readings from here on, in the order they start."""
    works, kind = [], P._Work

    class Kept(kind):                                       # type: ignore[misc, valid-type]
        def __init__(self):
            super().__init__()
            works.append(self)
    monkeypatch.setattr(P, "_Work", Kept)
    return works


def _append_outcome(outcomes: list[str], data: bytes) -> None:
    outcomes.append(_outcome(data))


@pytest.fixture
def steady():
    """What Python cleans up, and when, depends on what ran before; its calls would count."""
    gc.collect()
    gc.disable()
    yield
    gc.enable()


def test_the_limit_on_the_work_is_ten_million_steps_and_a_defect_costs_ten_thousand():
    assert (P.MAX_WORK, P.DEFECT_WORK) == (10_000_000, 10_000)
    assert issubclass(P._TooMuchWork, BaseException) and not issubclass(P._TooMuchWork, Exception)


@pytest.mark.parametrize("shape", list(SLOW_SHAPES))
def test_the_slow_shapes_are_refused_at_the_limit(monkeypatch, shape):
    """By the count: the reading is stopped at the step that passes the limit."""
    data, works = SLOW_SHAPES[shape](), _works(monkeypatch)
    assert len(data) <= MAIL_MAX_BYTES
    assert _refusal(data) == "too_much_work: reading it takes more than 10000000 steps of work"
    assert len(works) == 1 and P.MAX_WORK < works[0].done() <= P.MAX_WORK + P.DEFECT_WORK + 10


def _much_to_load() -> bytes:
    """Python loads four character sets, works out patterns and fills a table when it reads this for the first time."""
    return _with_header("Subject", b"=?koi8-r?b?wQ==?= =?iso-8859-7?b?wQ==?= =?no-such-set?b?wQ==?=").replace(
        b"Content-Type: text/plain;", b"Content-Type: text/plain; name*=koi8_u''%C1;", 1)


SAME = {
    "every fixture": lambda: [F.message(name) for name in F.BUILDERS],
    "much to load": lambda: [_much_to_load()],
    "a refused message": lambda: [_with_header("To", _defects(1000))],
}


@pytest.mark.parametrize("case", list(SAME))
def test_the_same_message_gives_the_same_count(monkeypatch, steady, case):
    """Twice, from a deep call stack, and with two readings at the same time."""
    works = _works(monkeypatch)
    for data in SAME[case]():
        works.clear()
        outcomes = [_outcome(data), _outcome(data), _from_depth(500, data)]
        together = [threading.Thread(target=_append_outcome, args=(outcomes, data)) for _ in range(2)]
        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)                         # the two take turns all the time
        try:
            for thread in together:
                thread.start()
            for thread in together:
                thread.join()
        finally:
            sys.setswitchinterval(interval)
        counts = [work.done() for work in works]
        assert counts == counts[:1] * 5
        assert outcomes == outcomes[:1] * 5 and counts[0] > 5_000


NEW_PROCESS = """
import gc, sys
from qms_os.mail import parser as P
{change}
works, kind = [], P._Work
P._Work = lambda: works.append(kind()) or works[-1]
gc.disable()
data = sys.stdin.buffer.read()
print([P.parse(data) and works[-1].done() for _ in range(3)])
"""


def _counts_in_a_new_process(data: bytes, change: str = "") -> list[int]:
    run = subprocess.run([sys.executable, "-c", NEW_PROCESS.format(change=change)], input=data, capture_output=True,
                         check=True, cwd=Path(P.__file__).parents[2])
    return ast.literal_eval(run.stdout.decode())


def test_the_first_reading_in_a_process_counts_as_much_as_the_next_ones(monkeypatch, steady):
    """Otherwise a message just under the limit could be refused after a restart, and read again a moment later."""
    works = _works(monkeypatch)
    assert _outcome(_much_to_load()) == "parsed"
    assert _counts_in_a_new_process(_much_to_load()) == [works[0].done()] * 3

def test_the_work_of_messages_read_one_after_the_other_does_not_add_up(monkeypatch):
    works = _works(monkeypatch)
    assert _outcome(F.message("inquiry")) == "parsed"
    monkeypatch.setattr(P, "MAX_WORK", works[0].done() * 3 // 2)
    for _ in range(4):
        assert _outcome(F.message("inquiry")) == "parsed"


ORDINARY = {
    "a thousand recipients": _to_a_thousand_recipients,
    "forty text attachments": lambda: _with_forty_attachments("text/plain", ".txt")[1],
    "forty DOCX attachments": lambda: _with_forty_attachments(DOCX_TYPE, ".docx")[1],
    "1 MiB of text": lambda: F.message("inquiry") + b"Please send the drawing for item 12 again.\r\n" * 23_800,
    **{f"fixture {name}": partial(F.message, name) for name in F.BUILDERS},
}


@pytest.mark.parametrize("case", list(ORDINARY))
def test_an_ordinary_message_uses_less_than_half_of_the_limit(monkeypatch, case):
    data, works = ORDINARY[case](), _works(monkeypatch)
    assert case != "1 MiB of text" or MAIL_MAX_BYTES * .99 < len(data) <= MAIL_MAX_BYTES
    assert _outcome(data) == "parsed"
    assert 0 < works[0].done() < P.MAX_WORK / 2


def _stopped_inside_a_bare_except(monkeypatch) -> tuple[list, list[str]]:
    """The next stop falls into the package's one bare ``except:``, which swallows it. Returns the counters and the
    names of the headers read after that."""
    works, after, read = _works(monkeypatch), [], P._POLICY.header_factory
    inside = _header_value_parser.get_extended_attrtext

    def stopping(value):
        works[-1].limit = 0                                 # the next step, a call, is one too many
        return inside(value)

    def noting(name, value):
        if works[-1].stopped:
            after.append(name)
        return read(name, value)
    monkeypatch.setattr(_header_value_parser, "get_extended_attrtext", stopping)
    monkeypatch.setattr(P, "_POLICY", P._POLICY.clone(header_factory=noting))
    return works, after


def test_a_stop_that_the_package_swallows_still_refuses_the_message(monkeypatch):
    data = _with_attachment(["Content-Type: message/rfc822"], b'Content-Type: text/plain; a*1*="x"\r\n\r\nx')
    assert _outcome(data) == "parsed"
    works, after = _stopped_inside_a_bare_except(monkeypatch)
    assert _outcome(data) == "too_much_work"
    assert works[-1].stopped and after == []                # no header is read after the stop


def test_a_stop_never_reaches_the_caller_wherever_it_falls(monkeypatch, steady):
    """The last steps of a reading one by one, those of taking the counter away included."""
    data, works = F.message("html_only"), _works(monkeypatch)
    assert _outcome(data) == "parsed"
    done, outcomes = works[0].done(), []
    for limit in range(done - 40, done + 1):
        monkeypatch.setattr(P, "MAX_WORK", limit)
        outcomes.append(_outcome(data))
    refused = outcomes.count("too_much_work")
    assert outcomes == ["too_much_work"] * refused + ["parsed"] * (41 - refused) and 20 < refused < 41


@pytest.mark.parametrize("own", [None, lambda frame, event, arg: None], ids=["none", "one already set"])
def test_no_counter_is_left_on_any_thread_and_one_already_set_is_kept(monkeypatch, own):
    def everything():
        for case in ("inquiry", "too much work", "a NUL byte"):
            data = REFUSALS[case][0]() if case in REFUSALS else F.message(case)
            for reading in (P.parse, P._read):              # ``_read`` on this very thread
                try:
                    reading(data)
                except P.MailRefused:
                    pass
                left.append(sys.getprofile())
        with monkeypatch.context() as m:
            _stage_raises(m, "_date", ValueError("our mistake (test)"))
            for reading in (P.parse, P._read):
                with pytest.raises(ValueError):
                    reading(F.message("inquiry"))
                left.append(sys.getprofile())
    left, before = [], sys.getprofile()
    sys.setprofile(own)
    try:
        everything()
    finally:
        sys.setprofile(before)
    assert len(left) == 8 and all(profile is own for profile in left)


BRACKETS = {                                                # label: (the header, its value, the result)
    "escaped brackets in one comment": ("From", "(" + "\\(" * 30 + ") x@customer-a.example", "parsed"),
    "nesting after quoted closing brackets": ("From", '"' + ")" * 30 + '" ' + _comments(21) + " <x@customer-a.example>",
                                              "parse_defect"),
    "nesting around escaped closing brackets": ("From", "(\\)" * 21 + "\r\n " + ")" * 21 + " x@customer-a.example",
                                                "parse_defect"),
    "an escaped backslash before each bracket": ("From", "(" + "\\\\(" * 20 + "\r\n " + ")" * 21
                                                 + " x@customer-a.example", "parse_defect"),
    "comments side by side": ("From", "(a) " * 30 + "x@customer-a.example", "parsed"),
    "a Subject": ("Subject", "(" * 30, "parsed"),
    "an unknown header": ("X-Fixture-Note", "(" * 30, "parsed"),
}


@pytest.mark.parametrize("case", list(BRACKETS))
def test_only_brackets_that_nest_are_counted(case):
    header, value, result = BRACKETS[case]
    assert _outcome(_with_header(header, value.encode())) == result


def test_the_limited_headers_are_those_the_package_does_not_read_as_text():
    assert P._STRUCTURED == {
        "from", "to", "cc", "bcc", "reply-to", "sender", "date", "orig-date", "message-id", "in-reply-to", "references",
        "resent-from", "resent-to", "resent-cc", "resent-bcc", "resent-sender", "resent-date", "mime-version",
        "content-type", "content-disposition", "content-transfer-encoding"}


@pytest.mark.parametrize("error", PACKAGE_ERRORS)
@pytest.mark.parametrize("header", (*ADDRESS_HEADERS, "Bcc", "Message-ID", "Subject", "Content-Type"))
def test_a_header_the_email_package_fails_on_is_a_defect(monkeypatch, header, error):
    own = {"Message-ID": b"<inquiry.0001@customer-a.example>", "Content-Type": b"text/plain; charset=utf-8"}
    data = _with_header(header, own.get(header, b"x@customer-a.example"))
    assert _outcome(data) == "parsed"                           # nothing is wrong with the message itself
    _fail_on(monkeypatch, header, error)
    assert _outcome(data) == "parse_defect"


@pytest.mark.parametrize("error", PACKAGE_ERRORS)
def test_a_header_of_a_part_the_email_package_fails_on_is_a_defect(monkeypatch, error):
    data = _with_attachment(["Content-Type: text/plain", 'Content-Disposition: attachment; filename="a.txt"'], b"x")
    assert _outcome(data) == "parsed"
    _fail_on(monkeypatch, "Content-Disposition", error)
    assert _outcome(data) == "parse_defect"


def test_a_repeated_header_is_found_without_reading_it(monkeypatch):
    _fail_on(monkeypatch, "Cc", IndexError)
    assert _outcome(_with_header("Cc", b"x@customer-a.example", times=2)) == "duplicate_header"


def test_random_malformed_headers_never_give_another_error():
    """Seeded, so every run tries the same headers; 2,000 short ones, most of them address headers."""
    rnd = random.Random(20261226)
    pieces = (b'"', b"<", b">", b"@", b"(", b")", b"[", b"]", b":", b";", b",", b".", b"\\", b" ", b"\t", b"a", b"1",
              b"a@b.example", b"=?utf-8?q?", b"?=", b"=?utf-8?q?=ff?=", b"=?utf-8?b?!!?=", b"=?nope?q?=41?=", b"=",
              b"*", b"*0*=", b"%ff", b"''", b"name", b"text/plain", b"multipart/mixed", b"/")
    others = ("Bcc", "Subject", "Date", "Message-ID", "References", "Content-Type", "Content-Disposition",
              "Content-Transfer-Encoding")
    outcomes: dict[str, list[tuple[str, bytes]]] = {}
    for _ in range(2000):
        header = rnd.choice(ADDRESS_HEADERS if rnd.random() < 0.75 else others)
        value = b"".join(rnd.choice(pieces) for _ in range(rnd.randint(1, 6)))
        outcomes.setdefault(_outcome(_with_header(header, value)), []).append((header, value))
    assert {o: cases for o, cases in outcomes.items() if o.startswith("escaped")} == {}
    assert len(outcomes["parsed"]) > 20 and len(outcomes["parse_defect"]) > 200          # it tried both kinds


DIGESTS = {                                                 # of the parsed form, as it was before R-164
    "inquiry": "c0333c464ee3df4a9137e7eb3aaf0a471f0b754e703a2f4ab989b823445dab66",
    "reply_quoting": "39260567631011bc58bac1505f370534b8f27cc70d2f442e7e7774326a9338c9",
    "reply_original_marker": "b9ec3a108965612f3cf953b96bd403d890786a024064b51d36df2c12da516f5c",
    "attachments": "29d60be68b234fe8549771ad2474d93fbd35721044f22a1f933286d0681af30f",
    "html_alternative": "a0bac2917500987bf6151da6033f9d0e80392a598b3cfd4c5b0e194cb5005dc3",
    "html_only": "1f3fca993e7d498e4c164f7b0fe1adda87d1a17334aff643a98aecf6dd4a59a7",
    "encoded": "c22b2173795741d0a706229ac03080b14b0602c8b4049f54ea514f4711001e64",
    "injection": "57bd37bc776b23ac1350174961defb745b28342c6f6f846836c826a0ca39c244",
}


def _digest(data: bytes) -> str:
    """The digest of the parsed form. With a DOCX in the message, its hash and the original's are left out: the fixture
    is built on the spot and a ZIP records the system it was made on, so they differ between Windows and Linux."""
    parsed = P.parse(data)
    if any(a.declared_type == DOCX_TYPE for a in parsed.attachments):
        parsed = dataclasses.replace(parsed, original_sha256="", attachments=tuple(
            dataclasses.replace(a, sha256="") if a.declared_type == DOCX_TYPE else a for a in parsed.attachments))
    return parsed.digest


def test_what_was_accepted_before_gives_the_same_digest():
    assert {name: _digest(F.message(name)) for name in F.BUILDERS} == DIGESTS


# ---------- mutations of the parser's refusals are caught (ADR 0011, slice 1; R-163) ----------
# A refusal is a ``raise MailRefused(...)`` or a refused attachment's ``return``. Each is removed on its own from the
# parser's source; the function with that one change replaces the parser's own, and the test above that guards the
# refusal must fail at its own assertion: the message is accepted, or another check refuses it with another reason. A
# crash is not a catch.

ACCEPTED = "DID NOT RAISE .*MailRefused"
KEPT = "return Attachment(filename, declared, size, sha, True, None, None)"


def _reason_of(node: ast.AST) -> str | None:
    call = node.exc if isinstance(node, ast.Raise) else node.value if isinstance(node, ast.Return) else None
    if not isinstance(call, ast.Call):
        return None
    names = {"SYNTHETIC_REASON": P.SYNTHETIC_REASON}
    given = [a.value if isinstance(a, ast.Constant) else names.get(getattr(a, "id", "")) for a in call.args]
    return next((g for g in given if g in {*P.MESSAGE_REASONS, *P.ATTACHMENT_REASONS, P.SYNTHETIC_REASON}), None)


def _refusals_of(function: ast.FunctionDef) -> list[tuple[str, ast.stmt]]:
    """(site, statement) in source order; a site is "function reason n", the n-th refusal with that reason in it."""
    found = sorted(((n.lineno, _reason_of(n), n) for n in ast.walk(function) if _reason_of(n)), key=lambda f: f[0])
    reasons = [r for _, r, _ in found]
    return [(f"{function.name} {r} {reasons[:i + 1].count(r)}", n) for i, (_, r, n) in enumerate(found)]


def _parser_functions() -> list[ast.FunctionDef]:
    return [n for n in ast.parse(inspect.getsource(P)).body if isinstance(n, ast.FunctionDef)]


def _without(monkeypatch, site: str, instead: str) -> None:
    """The parser with the refusal at ``site`` replaced by the statement ``instead``."""
    function = next(f for f in _parser_functions() if f.name == site.split()[0])
    refusal = dict(_refusals_of(function))[site]

    class Remove(ast.NodeTransformer):
        def generic_visit(self, node):
            return ast.parse(instead).body if node is refusal else super().generic_visit(node)

    future = ast.ImportFrom("__future__", [ast.alias("annotations")], 0)
    module = ast.fix_missing_locations(ast.Module([future, Remove().visit(function)], []))
    changed: dict = {}
    exec(compile(module, "<parser without one refusal>", "exec"), vars(P), changed)
    monkeypatch.setattr(P, function.name, changed[function.name])


def _then(later: str, reason: str) -> str:
    return re.escape(f"assert '{later}' == '{reason}'")


def _kept(reason: str) -> str:
    return re.escape(f"assert (True, None) == (False, '{reason}')")


# site: (what stands there instead, the case of the test that must fail, how it fails)
MUTATIONS: dict[str, tuple[str, str, str]] = {
    "_preflight too_large 1": ("pass", "over the size limit", ACCEPTED),
    "_preflight nul_byte 1": ("pass", "a NUL byte", _then("undecodable_text", "nul_byte")),
    "_preflight line_too_long 1": ("pass", "a line over 998 bytes", ACCEPTED),
    "_parse_bytes too_many_parts 1": ("pass", "too many parts, attached mails included", ACCEPTED),
    "_parse_bytes too_large 1": ("pass", "headers over 64 KB", ACCEPTED),
    "_parse_bytes too_large 2": ("pass", "Content- headers over 16 KB", ACCEPTED),
    "_parse_bytes parse_defect 1": ("msg = BytesParser(policy=EmailPolicy()).parsebytes(data)",
                                    "a multipart with no boundary", ACCEPTED),
    "_check_comments parse_defect 1": ("pass", "comments nested too deep", ACCEPTED),
    "_check_headers non_ascii_header 1": ("pass", "a non-ASCII header", ACCEPTED),
    "_check_headers duplicate_header 1": ("pass", "two Subject headers", ACCEPTED),
    "_check_headers parse_defect 1": ("defects = []", "", re.escape("assert 'parsed' == 'parse_defect'")),
    "_check_headers parse_defect 2": ("pass", "an unparseable date", _then("bad_date", "parse_defect")),
    "_ids bad_message_id 1": ("pass", "text beside the ids in References", ACCEPTED),
    "_addresses bad_address 1": ("pass", "an address without a user", ACCEPTED),
    "_thread bad_message_id 1": ("pass", "two ids in Message-ID", ACCEPTED),
    "_thread bad_message_id 2": ("pass", "a reply to itself", ACCEPTED),
    "_date bad_date 1": ("pass", "a date without a time zone", ACCEPTED),
    "_leaves too_many_parts 1": ("pass", "too many parts", ACCEPTED),
    "_leaves unsupported_multipart 1": ("pass", "multipart/signed", ACCEPTED),
    "_leaves too_deep 1": ("pass", "nested too deep", ACCEPTED),
    "_payload unsupported_transfer_encoding 1": ("pass", "binary transfer encoding", ACCEPTED),
    "_payload parse_defect 1": ("data = b''", "bad base64", ACCEPTED),
    "_charset unsupported_charset 1": ("pass", "a Latin-1 body", ACCEPTED),
    "_attachment type_not_allowed 1": (KEPT.replace("size, sha", "None, None"), "an attached message",
                                       _kept("type_not_allowed")),
    "_attachment type_not_allowed 2": (KEPT, "an image", _kept("type_not_allowed")),
    "_attachment name_not_allowed 1": (KEPT, "a path in the file name", _kept("name_not_allowed")),
    "_attachment content_refused 1": (KEPT, "a DOCX that is none", _kept("content_refused")),
    "_attachment content_refused 2": (KEPT, "text that is not UTF-8", _kept("content_refused")),
    "_attachment content_refused 3": (KEPT, "a NUL character in text", _kept("content_refused")),
    "_read parse_defect 1": ("raise", "", re.escape("assert 'escaped: RecursionError' == 'parse_defect'")),
    "_read too_much_work 1": ("return None", "too much work", ACCEPTED),
    "_parse_message missing_header 1": ("pass", "no From", _then("bad_address", "missing_header")),
    "_parse_message bad_address 1": ("pass", "two From addresses", ACCEPTED),
    "_parse_message undecodable_text 1": ("decoded = data_part.decode(charset, 'replace')",
                                          "a body that is not UTF-8", ACCEPTED),
    "_parse_message undecodable_text 2": ("pass", "a NUL character in an encoded body", ACCEPTED),
    "require_synthetic not_synthetic 1": ("pass", "", ACCEPTED),
}


def test_every_refusal_of_the_parser_has_its_mutation():
    """A refusal added to the parser without a mutation here fails this test."""
    assert [site for f in _parser_functions() for site, _ in _refusals_of(f)] == list(MUTATIONS)


@pytest.mark.parametrize("site", list(MUTATIONS))
def test_mutation_removing_a_refusal_is_caught(site, monkeypatch):
    instead, case, failure = MUTATIONS[site]
    _without(monkeypatch, site, instead)
    with pytest.raises((pytest.fail.Exception, AssertionError), match=failure):
        if case in REFUSALS:
            test_each_refusal_gives_its_reason(case)
        elif case in ATTACHMENT_RULES:
            test_each_attachment_rule(case)
        elif site.startswith("require_synthetic"):
            test_a_non_example_address_or_message_id_is_refused_as_not_synthetic()
        elif site.startswith("_read"):
            test_a_recursion_error_anywhere_in_the_work_refuses_the_message(monkeypatch, "_leaves")
        else:
            test_a_header_the_email_package_fails_on_is_a_defect(monkeypatch, "Bcc", IndexError)


def _changed(monkeypatch, function: str, *pieces: str) -> None:
    """The parser's ``function`` (or class) as it stands in the file, with pieces of its source replaced: old, new, old,
    new."""
    source = inspect.getsource(P)
    source = ast.get_source_segment(source, next(n for n in ast.parse(source).body
                                                 if getattr(n, "name", None) == function)) or ""
    for old, new in zip(pieces[::2], pieces[1::2], strict=True):
        assert source.count(old) == 1
        source = source.replace(old, new)
    changed: dict = {}
    exec(compile("from __future__ import annotations\n" + source, "<changed parser>", "exec"), vars(P), changed)
    monkeypatch.setattr(P, function, changed[function])


def _escapes_through_read(monkeypatch, error: type[Exception], header: str) -> None:
    """A ``RecursionError`` is caught twice: where the package is called, and in ``_read``. So with the first catch
    gone it is still a refusal, and only without the second one it escapes, as every other error does at once."""
    if error is RecursionError:
        with monkeypatch.context() as m:
            test_a_header_the_email_package_fails_on_is_a_defect(m, header, error)
        _without(monkeypatch, "_read parse_defect 1", MUTATIONS["_read parse_defect 1"][0])


def _on_the_callers_thread(monkeypatch) -> None:
    """The parser as it was before: it works on the thread, and so on the call stack, of whoever calls it."""
    _changed(monkeypatch, "parse", "thread.start()\n    thread.join()", "work()")


@pytest.mark.parametrize("error", PACKAGE_ERRORS)
@pytest.mark.parametrize("function, header", [("_check_headers", "Cc"), ("_parse_bytes", "Content-Type")])
def test_mutation_catching_fewer_errors_is_caught(monkeypatch, function, header, error):
    """Every error but one is still caught (R-164)."""
    others = ", ".join(["errors.MessageError", "ValueError", *(e.__name__ for e in PACKAGE_ERRORS if e is not error)])
    _changed(monkeypatch, function, "except Exception as e:", f"except ({others}) as e:")
    _escapes_through_read(monkeypatch, error, header)
    with pytest.raises(AssertionError, match=re.escape(f"assert 'escaped: {error.__name__}' == 'parse_defect'")):
        test_a_header_the_email_package_fails_on_is_a_defect(monkeypatch, header, error)


def test_mutation_removing_the_comment_limit_is_caught(monkeypatch):
    """Without the limit such a header is read, and without the thread as well the result depends on the caller's stack
    again (R-164)."""
    monkeypatch.setattr(P, "MAX_COMMENT_DEPTH", 10**6)
    for place in COMMENTED:
        with pytest.raises(AssertionError, match=re.escape("assert 'parsed' == 'parse_defect'")):
            test_twenty_nested_comments_are_read_and_twenty_one_are_refused(place)
        test_a_message_gives_the_same_result_from_a_shallow_and_a_deep_call_stack(place)
    _on_the_callers_thread(monkeypatch)
    for place in COMMENTED:
        if place == "Date":                                 # the package skips a date's comments without nesting calls
            continue
        with pytest.raises(AssertionError, match="assert '(parse_defect|escaped: RecursionError)' == 'parsed'"):
            test_a_message_gives_the_same_result_from_a_shallow_and_a_deep_call_stack(place)


@pytest.mark.parametrize("case", list(NESTED))
def test_mutation_parsing_on_the_callers_thread_is_caught(monkeypatch, case):
    _on_the_callers_thread(monkeypatch)
    with pytest.raises(AssertionError, match="assert \\{'parse(d|_defect)', 'parse(d|_defect)'\\} == \\{'parsed'\\}"):
        test_what_nests_in_an_attached_mail_gives_the_same_result_from_every_call_stack(monkeypatch, case)


@pytest.mark.parametrize("case", [c for c in NESTED if c.startswith("comments")])
def test_mutation_limiting_the_comments_of_the_message_only_is_caught(monkeypatch, case):
    """The package's own reading without the limit, as before R-165."""
    monkeypatch.setattr(P, "_POLICY", P._POLICY.clone(header_factory=policy.default.header_factory))
    test_twenty_nested_comments_are_read_and_twenty_one_are_refused("To")                       # still limited there
    with pytest.raises(AssertionError, match="21: 'parsed'"):
        test_twenty_nested_comments_in_an_attached_mail_are_read_and_twenty_one_are_refused(case)


@pytest.mark.parametrize("old, new, failure", [
    ("made > MAX_ALL_PARTS", "made >= MAX_ALL_PARTS", "assert 'too_many_parts' == 'parsed'"),
    ("made += 1", "made += policy is None", "assert 'parsed' == 'too_many_parts'"),
    ("    except MailRefused:             # one of the fixed limits, with its own reason\n        raise\n", "",
     "assert 'parse_defect' == 'too_many_parts'"),
], ids=["one part too early", "nothing counted", "the refusal becomes a defect"])
@pytest.mark.parametrize("case", list(ALL_PARTS))
def test_mutation_counting_the_parts_wrongly_is_caught(monkeypatch, case, old, new, failure):
    _changed(monkeypatch, "_parse_bytes", old, new)
    with pytest.raises(AssertionError, match=re.escape(failure)):
        test_a_hundred_parts_are_read_and_a_hundred_and_one_are_refused(case)


def test_mutation_counting_only_after_the_splitting_is_caught(monkeypatch):
    split = P._parse_bytes

    def late(data: bytes, work):
        with monkeypatch.context() as m:
            _lift_limits(m)
            msg = split(data, work)
        if sum(1 for _ in msg.walk()) > P.MAX_ALL_PARTS:
            raise P.MailRefused("too_many_parts", "found after the splitting (test)")
        return msg
    monkeypatch.setattr(P, "_parse_bytes", late)
    for case in ALL_PARTS:
        test_a_hundred_parts_are_read_and_a_hundred_and_one_are_refused(case)                   # the same results
    with pytest.raises(AssertionError, match=r"assert \[90\d\] == \[100\]"):
        test_a_message_of_nine_hundred_levels_is_refused_without_being_split_to_the_end(monkeypatch)


def _counters_shared(monkeypatch) -> None:
    """The parser with one pair of counters for every message it ever reads."""
    monkeypatch.setattr(P, "headers", 0, raising=False)
    monkeypatch.setattr(P, "content_headers", 0, raising=False)
    _changed(monkeypatch, "_parse_bytes", "made = headers = content_headers = 0", "made = 0",
             "nonlocal headers, content_headers", "global headers, content_headers")


@pytest.mark.parametrize("place", list(HEADER_PLACES))
@pytest.mark.parametrize("limit, old", [
    ("all headers", "        if headers > MAX_HEADER_BYTES:"),
    ("Content- headers", "            if content_headers > MAX_CONTENT_HEADER_BYTES:"),
])
def test_mutation_a_header_limit_removed_or_one_byte_off_is_caught(monkeypatch, limit, old, place):
    """Each of the two on its own; the other one still holds."""
    other = next(name for name in HEADER_LIMITS if name != limit)
    for new, failure in ((old.split("if")[0] + "if False:", "assert 'parsed' == 'too_large'"),
                         (old.replace(">", ">="), "assert 'too_large' == 'parsed'"),
                         (old.replace(":", " + 1:"), "assert 'parsed' == 'too_large'")):
        with monkeypatch.context() as m:
            _changed(m, "_parse_bytes", old, new)
            with pytest.raises(AssertionError, match=re.escape(failure)):
                test_headers_at_the_limit_are_read_and_one_byte_more_is_refused(limit, place)
            test_headers_at_the_limit_are_read_and_one_byte_more_is_refused(other, place)


@pytest.mark.parametrize("limit", list(HEADER_LIMITS))
def test_mutation_counting_the_headers_of_the_message_only_is_caught(monkeypatch, limit):
    _changed(monkeypatch, "_parse_bytes", "for line in lines)", "for line in lines if made == 1)")
    for place in ("one long header", "many short headers"):                                     # still limited there
        test_headers_at_the_limit_are_read_and_one_byte_more_is_refused(limit, place)
    for place in ("headers spread over parts", "headers inside an attached mail"):
        with pytest.raises(AssertionError, match=re.escape("assert 'parsed' == 'too_large'")):
            test_headers_at_the_limit_are_read_and_one_byte_more_is_refused(limit, place)


@pytest.mark.parametrize("limit", list(HEADER_LIMITS))
def test_mutation_sharing_the_header_counters_between_messages_is_caught(monkeypatch, limit):
    for place in HEADER_PLACES:
        _counters_shared(monkeypatch)
        with pytest.raises(AssertionError, match=re.escape("assert 'too_large' == 'parsed'")):
            test_the_headers_of_two_messages_read_one_after_the_other_do_not_add_up(limit, place)
    _counters_shared(monkeypatch)
    with pytest.raises(AssertionError, match="assert [12] == 0"):
        test_the_headers_of_two_messages_read_at_the_same_time_do_not_add_up(monkeypatch, limit)


@pytest.mark.parametrize("case", list(SLOW_HEADERS))
def test_mutation_counting_the_headers_only_after_the_reading_is_caught(monkeypatch, case):
    split = P._parse_bytes

    def late(data: bytes, work):
        with monkeypatch.context() as m:
            m.setattr(P, "MAX_HEADER_BYTES", 10**9)
            m.setattr(P, "MAX_CONTENT_HEADER_BYTES", 10**9)
            msg = split(data, work)
        if sum(len(name + value) + 4 for part in msg.walk() for name, value in part.raw_items()) > P.MAX_HEADER_BYTES:
            raise P.MailRefused("too_large", "the headers, found after the reading (test)")
        return msg
    monkeypatch.setattr(P, "_parse_bytes", late)
    with pytest.raises(AssertionError, match=r"assert \d+ == 0"):
        test_a_header_of_a_mebibyte_is_refused_without_any_header_being_read(monkeypatch, case)


def test_mutation_no_limit_on_the_work_is_caught(monkeypatch):
    """Tried on a small message with thousands of defects, which is read quickly even without a limit."""
    _changed(monkeypatch, "_Work", "if done > self.limit:", "if False:")
    with pytest.raises(AssertionError, match=_then("parse_defect", "too_much_work")):
        test_each_refusal_gives_its_reason("too much work")


def test_mutation_defects_that_cost_nothing_are_caught(monkeypatch):
    _changed(monkeypatch, "_Work", "done += DEFECT_WORK", "done += 0")
    with pytest.raises(AssertionError, match=_then("parse_defect", "too_much_work")):
        test_each_refusal_gives_its_reason("too much work")


@pytest.mark.parametrize("pieces, failure", [
    ((("_Work", "if self.stopped or sys.getprofile() is not self.count:", "if False:"),), r"and \[.+\] == \[\]"),
    ((("_Work", "if self.stopped or sys.getprofile() is not self.count:", "if False:"),
      ("_read", "if work.stopped:", "if False:")), "assert '(parsed|parse_defect)' == 'too_much_work'"),
], ids=["before each header", "anywhere"])
def test_mutation_the_flag_not_checked_is_caught(monkeypatch, pieces, failure):
    for function, old, new in pieces:
        _changed(monkeypatch, function, old, new)
    with pytest.raises(AssertionError, match=failure):
        test_a_stop_that_the_package_swallows_still_refuses_the_message(monkeypatch)


def test_mutation_sharing_the_count_between_messages_is_caught(monkeypatch):
    """One count for every reading: they add up, and an ordinary message is refused in the end."""
    monkeypatch.setattr(P, "done", 0, raising=False)
    _changed(monkeypatch, "_Work", "        done = 0\n        kept", "        kept", "            done = 0\n", "",
             "nonlocal done, kept", "nonlocal kept\n            global done", "nonlocal done\n", "pass\n")
    with pytest.raises(AssertionError, match=re.escape("assert 'too_much_work' == 'parsed'")):
        test_the_work_of_messages_read_one_after_the_other_does_not_add_up(monkeypatch)


def test_mutation_counting_what_python_keeps_is_caught():
    first, second, third = _counts_in_a_new_process(_much_to_load(), "P._KEPT = frozenset()")
    assert first > second and second == third


def test_mutation_a_stop_while_the_counter_is_taken_away_is_caught(monkeypatch, steady):
    _changed(monkeypatch, "_read", "work.limit = math.inf", "pass")
    with pytest.raises(P._TooMuchWork):
        test_a_stop_never_reaches_the_caller_wherever_it_falls(monkeypatch, steady)


def test_mutation_leaving_the_counter_on_the_thread_is_caught(monkeypatch):
    _changed(monkeypatch, "_read", "sys.setprofile(before)", "pass")
    before = sys.getprofile()
    try:
        with pytest.raises(AssertionError, match="assert"):
            test_no_counter_is_left_on_any_thread_and_one_already_set_is_kept(monkeypatch, None)
    finally:
        sys.setprofile(before)


@pytest.mark.parametrize("mutation, failure", [
    ("a closing bracket goes below zero", "assert 'parsed' == 'parse_defect'"),
    ("an escaped bracket is counted", "assert 'parse_defect' == 'parsed'"),
])
def test_mutation_counting_the_comments_wrongly_is_caught(monkeypatch, mutation, failure):
    if mutation == "an escaped bracket is counted":
        monkeypatch.setattr(P, "_COMMENT_MARKS", re.compile(r"[()]"))
    else:
        _changed(monkeypatch, "_comment_depth", "max(depth - 1, 0)", "depth - 1")
    with pytest.raises(AssertionError, match=re.escape(failure)):
        for case in BRACKETS:
            test_only_brackets_that_nest_are_counted(case)


@pytest.mark.parametrize("error", PACKAGE_ERRORS)
def test_mutation_counting_headers_with_get_all_is_caught(monkeypatch, error):
    """``get_all`` parses each value outside the ``try`` (R-164)."""
    _changed(monkeypatch, "_check_headers", "names.count(name) > 1", "len(part.get_all(name) or []) > 1")
    _escapes_through_read(monkeypatch, error, "Cc")
    with pytest.raises(AssertionError, match=re.escape(f"assert 'escaped: {error.__name__}' == 'parse_defect'")):
        test_a_header_the_email_package_fails_on_is_a_defect(monkeypatch, "Cc", error)


# ---------- the evidence store ----------

@pytest.fixture
def mx(engine, tmp_path, monkeypatch):
    if git_work_tree_of(tmp_path) is not None:            # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    with make_sessionmaker(engine)() as s:
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}

    class Mx:
        def put(self, data: bytes, owner: str = "ma", classification: str = "confidential"):
            with make_sessionmaker(engine)() as s:
                row, created = EV.store_object(s, store, data=data, mime=MAIL, owner_id=ids[owner],
                                               classification=classification, synthetic=True)
                s.commit()
                return row.sha256, created

        def rows(self) -> list[tuple[str, str, int]]:
            with make_sessionmaker(engine)() as s:
                rows = s.scalars(select(EvidenceObject).order_by(EvidenceObject.sha256))
                return [(r.sha256, r.mime, r.size) for r in rows]

        def stored_events(self) -> int:
            with make_sessionmaker(engine)() as s:
                return len(list(s.scalars(select(AuditEvent).where(AuditEvent.action == "evidence.stored"))))

    Mx.store = store
    return Mx()


def test_each_fixture_is_stored_once_by_hash_as_message_rfc822(mx):
    assert MAIL in MIME_TYPES
    expected = []
    for name in F.BUILDERS:
        data = F.message(name)
        assert mx.put(data) == (_sha(data), True)
        assert mx.put(data) == (_sha(data), False)              # the same bytes again: nothing written
        assert mx.store.read(_sha(data)) == data
        expected.append((_sha(data), MAIL, len(data)))
    assert mx.rows() == sorted(expected)
    assert list(mx.store.iter_hashes()) == sorted(h for h, _, _ in expected)
    assert mx.stored_events() == len(F.BUILDERS)


REFUSED_BEFORE_STORING = {
    "over the size limit": ("too_large", REFUSALS["over the size limit"][0]),
    "a NUL byte": ("nul_byte", REFUSALS["a NUL byte"][0]),
    "a malformed address header": ("parse_defect", REFUSALS["a malformed address header"][0]),
    "comments nested too deep": ("parse_defect", REFUSALS["comments nested too deep"][0]),
    "comments nested too deep in an attached mail": (
        "parse_defect", REFUSALS["comments nested too deep in an attached mail"][0]),
    "too many parts, attached mails included": (
        "too_many_parts", REFUSALS["too many parts, attached mails included"][0]),
    "headers over 64 KB": ("too_large", REFUSALS["headers over 64 KB"][0]),
    "Content- headers over 16 KB": ("too_large", REFUSALS["Content- headers over 16 KB"][0]),
    "too much work": ("too_much_work", REFUSALS["too much work"][0]),
    "a multipart with no boundary": ("parse_defect", REFUSALS["a multipart with no boundary"][0]),
    "multipart/signed": ("unsupported_multipart", REFUSALS["multipart/signed"][0]),
    "not synthetic": ("not_synthetic",
                      lambda: F.message("inquiry").replace(b"customer-a.example>", b"customer-a.com>", 1)),
}


@pytest.mark.parametrize("case", list(REFUSED_BEFORE_STORING))
def test_a_refused_original_is_refused_before_anything_is_stored(mx, case):
    reason, build = REFUSED_BEFORE_STORING[case]
    with pytest.raises(RuleViolation, match=rf"the message is refused \({reason}\)"):
        mx.put(build())
    assert mx.rows() == [] and list(mx.store.iter_hashes()) == [] and mx.stored_events() == 0


@pytest.mark.parametrize("site, case", [
    ("_parse_bytes parse_defect 1", "a multipart with no boundary"),
    ("_leaves unsupported_multipart 1", "multipart/signed"),
    ("require_synthetic not_synthetic 1", "not synthetic"),
])
def test_mutation_a_message_no_longer_refused_is_stored_and_caught(mx, site, case, monkeypatch):
    _without(monkeypatch, site, MUTATIONS[site][0])
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE .*RuleViolation"):
        test_a_refused_original_is_refused_before_anything_is_stored(mx, case)
    assert [sha for sha, _, _ in mx.rows()] == [_sha(REFUSED_BEFORE_STORING[case][1]())]      # what the check held back
    assert mx.stored_events() == 1


def test_another_message_type_is_still_refused_by_the_store(mx):
    for mime in ("message/partial", "message/global", "text/html", "multipart/mixed"):
        with pytest.raises(RuleViolation, match="mime must be one of"):
            EV.check_content(F.message("inquiry"), mime)
    EV.check_content(F.message("attachments"), MAIL)           # refused attachments do not refuse the message


def test_a_mail_original_is_never_served_by_the_evidence_routes(mx, engine, clock):
    """R-141: a stored mail original is never read under the evidence grants: filed in no mailbox (so no mailbox
    scope covers it, R-127, R-142), it is the same 404 as a missing object on both evidence routes, for every fixture
    person, while a text object of the same owner and class is readable (both ``internal``, which every fixture
    role's evidence grant covers). Reads through a scope: ``tests/test_mailbox_scopes.py``."""
    from conftest import _As
    from fastapi.testclient import TestClient

    from qms_os.auth.testing import TestIdentityProvider
    from qms_os.main import create_app

    mail_sha, _ = mx.put(F.message("inquiry"), classification="internal")
    with make_sessionmaker(engine)() as s:
        users = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
        text_row, _ = EV.store_object(s, mx.store, data=b"Synthetic note (fixture).\n", mime="text/plain",
                                      owner_id=users["ma"], classification="internal", synthetic=True)
        text_sha = text_row.sha256
        s.commit()
    client = TestClient(create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                                   evidence_store=mx.store))
    readers = 0
    assert users
    for who, uid in users.items():
        person = _As(client, {TestIdentityProvider.header: str(uid)})
        missing = person.get(f"/api/v1/evidence/{'0' * 64}")
        for path in (f"/api/v1/evidence/{mail_sha}", f"/api/v1/evidence/{mail_sha}/content"):
            r = person.get(path)
            assert (r.status_code, r.json()) == (404, missing.json()), (who, path)
        readers += person.get(f"/api/v1/evidence/{text_sha}/content").status_code == 200
    assert readers == len(users)                                 # all may read the text object, no one the mail


def test_the_cli_stores_a_mail_original(mx, tmp_path, capsys):
    db = tmp_path / "cli.db"
    eng = make_engine(f"sqlite:///{db.as_posix()}")
    create_all(eng)
    with make_sessionmaker(eng)() as s:
        load(s)
        s.commit()
    owner = next(u.email for u in make_sessionmaker(eng)().scalars(select(User)) if u.email.startswith("ma@"))
    f = tmp_path / "attachments.eml"
    f.write_bytes(F.message("attachments"))
    env = {"QMS_MODE": "test", "QMS_DATABASE_URL": f"sqlite:///{db.as_posix()}", L.EVIDENCE_ENV: str(mx.store.root)}
    args = ["put", str(f), "--mime", MAIL, "--owner-email", owner, "--classification", "confidential", "--synthetic"]
    assert evidence_cli(args, env) == 0
    assert f"stored {_sha(f.read_bytes())}" in capsys.readouterr().out
    bad = tmp_path / "bad.eml"
    bad.write_bytes(F.message("inquiry") + b"\x00")
    assert evidence_cli(["put", str(bad), *args[2:]], env) == 2
    assert "the message is refused (nul_byte)" in capsys.readouterr().err
    eng.dispose()


# ---------- the mail CLI ----------

def test_write_fixtures_refuses_a_folder_inside_a_git_work_tree(capsys):
    inside = API / "never-written-mail-fixtures"
    assert git_work_tree_of(API) is not None
    assert MAILCLI.main(["write-fixtures", str(inside)]) == 1
    assert "refused" in capsys.readouterr().err and not inside.exists()
    assert MAILCLI.main(["write-fixtures", "relative-folder"]) == 1


def test_write_fixtures_and_parse(tmp_path, monkeypatch, capsys):
    if git_work_tree_of(tmp_path) is not None:            # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(MAILCLI, "git_work_tree_of", lambda _p: None)
    out = tmp_path / "mail"
    assert MAILCLI.main(["write-fixtures", str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == sorted(f"{n}.eml" for n in F.BUILDERS)
    assert all((out / f"{n}.eml").read_bytes() == F.message(n) for n in F.BUILDERS)
    capsys.readouterr()
    assert MAILCLI.main(["parse", str(out / "reply_quoting.eml")]) == 0
    printed = capsys.readouterr().out
    assert f"digest {P.parse(F.message('reply_quoting')).digest}" in printed and F.ID_INQUIRY in printed
    bad = tmp_path / "bad.eml"
    bad.write_bytes(REFUSALS["two Subject headers"][0]())
    assert MAILCLI.main(["parse", str(bad)]) == 1
    assert "refused (duplicate_header)" in capsys.readouterr().err
