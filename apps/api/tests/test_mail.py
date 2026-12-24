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
- "mutations of the parser's refusals are caught": ``test_each_refusal_gives_its_reason`` with
  ``test_every_message_refusal_reason_is_exercised`` (each reason has a case, so removing a check fails its case),
  plus the hand mutations recorded in docs/HANDOFF.md.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import subprocess
import sys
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
ALLOWED_QMS_GMAIL = {"qms_os.mail", "qms_os.mail.provider", "qms_os.evidence.contract"}
ALLOWED_STDLIB_GMAIL = {"http.client", "socket"}


def test_the_mail_package_imports_no_html_parser_no_network_and_no_authority():
    """HTML is never parsed or rendered; nothing opens a connection; and nothing in the package can reach a grant,
    approval, release, signature or send (R-108, R-129): its only QMS imports are listed in ``ALLOWED_QMS``."""
    files = sorted(MAIL_PACKAGE.glob("*.py"))
    assert {f.name for f in files} == {"__init__.py", "__main__.py", "facts.py", "fixtures.py", "parser.py",
                                       "provider.py", "gmail.py"}
    for f in files:
        names = _imports(f, "qms_os.mail")
        bad = [n for n in names if any(n == m or n.startswith(m + ".") for m in FORBIDDEN_STDLIB)]
        assert set(bad) == (ALLOWED_STDLIB_GMAIL if f.name == "gmail.py" else set()), f"{f.name}: {bad}"
        qms = {n for n in names if n.startswith("qms_os")} - {"qms_os.mail"}
        allowed_here = {"provider.py": ALLOWED_QMS_PROVIDER, "facts.py": ALLOWED_QMS_FACTS,
                        "gmail.py": ALLOWED_QMS_GMAIL}.get(f.name, ALLOWED_QMS)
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


@pytest.mark.parametrize("headers, payload, reason", [
    (["Content-Type: text/markdown", 'Content-Disposition: attachment; filename="notes.txt"'], b"x",
     "name_not_allowed"),
    (["Content-Type: text/plain", "Content-Disposition: attachment"], b"x", "name_not_allowed"),
    (["Content-Type: text/plain", 'Content-Disposition: attachment; filename="a/b.txt"'], b"x", "name_not_allowed"),
    (["Content-Type: image/png", 'Content-Disposition: attachment; filename="a.png"'], b"\x89PNG", "type_not_allowed"),
    (["Content-Type: application/octet-stream", 'Content-Disposition: attachment; filename="a.txt"'], b"x",
     "type_not_allowed"),
    (["Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "Content-Transfer-Encoding: base64", 'Content-Disposition: attachment; filename="a.docx"'],
     base64.b64encode(b"PK not a real package"), "content_refused"),
    (["Content-Type: text/plain", "Content-Transfer-Encoding: base64",
      'Content-Disposition: attachment; filename="a.txt"'], base64.b64encode(b"a\x00b"), "content_refused"),
    (["Content-Type: text/plain", 'Content-Disposition: attachment; filename="a.TXT"'], b"plain", None),
    (["Content-Type: text/plain; name=\"inline.txt\""], b"named inline text is an attachment", None),
])
def test_each_attachment_rule(headers, payload, reason):
    (a,) = P.parse(_with_attachment(headers, payload)).attachments
    assert (a.kept, a.reason) == (reason is None, reason)


# ---------- refusals of the whole message ----------

def _inquiry(old: bytes, new: bytes) -> bytes:
    data = F.message("inquiry")
    assert data.count(old) >= 1
    return data.replace(old, new, 1)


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
    "a date without a time zone": (lambda: _inquiry(b"+0000", b"-0000"), "bad_date"),
    "multipart/signed": (lambda: _multipart("signed", _part(1) + b"--=_b--\r\n"), "unsupported_multipart"),
    "too many parts": (lambda: _multipart("mixed", b"".join(_part(n) for n in range(P.MAX_PARTS)) + b"--=_b--\r\n"),
                       "too_many_parts"),
    "nested too deep": (lambda: _nested(P.MAX_DEPTH + 1), "too_deep"),
    "binary transfer encoding": (lambda: _inquiry(b"Content-Transfer-Encoding: 7bit",
                                                  b"Content-Transfer-Encoding: binary"),
                                 "unsupported_transfer_encoding"),
    "a Latin-1 body": (lambda: _inquiry(b"charset=utf-8", b"charset=iso-8859-1"), "unsupported_charset"),
    "a body that is not UTF-8": (lambda: _inquiry(b"Hello Sales", b"H\xffllo Sales"), "undecodable_text"),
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
