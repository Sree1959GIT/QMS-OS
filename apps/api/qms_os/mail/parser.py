"""The mail parser (MVP-4 slice 1; ADR 0011 (a); R-126 A, R-141): one RFC 5322 original in, one ``ParsedMail`` out.

Standard library only: ``email.parser.BytesParser`` with ``email.policy.default`` set to raise on every defect. The
same bytes always give the same result (``ParsedMail.digest``), so the parsed form can be rebuilt from the stored
original at any time and is never the authority: the original is (``original_sha256``). Each message is parsed on a
thread of its own (``parse``), so the caller's call stack never decides the result (R-164).

What is read:
- **Headers**: ``Message-ID``, ``Date`` and ``From`` (required, one each), ``To``, ``Cc``, ``Reply-To``, ``Subject``,
  ``In-Reply-To`` and ``References``; addresses as display name and address; the date in UTC.
- **Thread links**: the message id, the ids in ``In-Reply-To`` and ``References``, the parent (the first
  ``In-Reply-To`` id, else the last ``References`` id) and the root (the first ``References`` id, else the parent, else
  the message itself).
- **Text**: every inline ``text/plain`` part, in order, decoded with its charset, joined by one line feed, with LF
  line endings and NFC (as ``qms_os.retrieval.parsers.normalise``).
- **Quoted text**: half-open character spans of the text, by the fixed rules ``quote/1`` (``quoted_spans``).
- **HTML**: every inline ``text/html`` part is kept in the original and recorded by its SHA-256 and size only. It is
  never decoded, rendered or converted to text in MVP-4 (R-126 A; HTML-to-text is option C, not chosen).
- **Attachments**: every other leaf part. Kept when its declared type is text, Markdown or DOCX, its file name ends in
  that type's extension and its content passes the evidence store's content rules for that type (UTF-8 without NUL;
  ``docx_preflight``); otherwise refused with a reason (``ATTACHMENT_REASONS``). A refused attachment does not refuse
  the message (ADR 0011, M5). Attachments stay inside the original; none is stored on its own in slice 1 (R-141).

What refuses the whole message before anything is stored (``MailRefused``, ``MESSAGE_REASONS``): over
``MAIL_MAX_BYTES``; a NUL byte; a line over 998 bytes; a non-ASCII byte in any header; any defect the ``email``
package reports (including a missing multipart boundary and bad base64) and any error it raises while reading a header
(R-164: on some malformed headers it fails instead of reporting a defect); comments nested deeper than
``MAX_COMMENT_DEPTH`` in a structured header, those the package reads in an attached mail included (R-165); anything
nested so deep that Python stops (``RecursionError``); a missing or repeated single header; a
malformed message id, address or date; a multipart type other than mixed, alternative or related; more than
``MAX_ALL_PARTS`` parts, everything inside attached mails counted, which stops the splitting at once (R-165); headers of
more than ``MAX_HEADER_BYTES`` in all, or ``Content-`` headers of more than ``MAX_CONTENT_HEADER_BYTES``, those of parts
and of attached mails counted, refused before the header that passes the limit is read (R-166); more than ``MAX_WORK``
steps of work to read it, whatever its shape (``_Work``, R-167); more than
``MAX_PARTS`` parts of its own or nesting deeper than ``MAX_DEPTH``; a transfer encoding other than 7bit, 8bit,
quoted-printable or base64; a body charset other than US-ASCII or UTF-8; body text that does not decode.

Nothing in this module grants, approves, releases, signs or sends anything, or calls anything that could (R-108,
R-129): mail text is data. It imports no HTML parser and nothing that opens a connection (``tests/test_mail.py``).
"""
from __future__ import annotations

import encodings
import hashlib
import json
import math
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC
from email import errors
from email.headerregistry import HeaderRegistry, UnstructuredHeader
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import EmailPolicy, Policy
from types import CodeType, FrameType
from typing import Any

from ..evidence.contract import DOCX, MAIL_MAX_BYTES
from ..retrieval.parsers import ParseRefused, docx_preflight, normalise

PARSER_VERSION = "mail-parse/1"
QUOTE_RULES = "quote/1"
MAX_LINE_BYTES = 998                                    # RFC 5322, section 2.1.1
MAX_PARTS = 50                                          # of the message itself; an attached mail is one of them
MAX_ALL_PARTS = 100                                     # everything the package splits, attached mails included (R-165)
MAX_HEADER_BYTES = 64 * 1024                            # all headers, attached mails included (R-166)
MAX_CONTENT_HEADER_BYTES = 16 * 1024                    # of these, the Content- headers: the slowest to read (R-166)
MAX_DEPTH = 4                                           # multipart levels below the top-level message
MAX_COMMENT_DEPTH = 20                                  # comments in comments in one structured header
MAX_WORK = 10_000_000                                   # steps of work in one reading, see ``_Work`` (R-167)
DEFECT_WORK = 10_000                                    # what each defect the package finds costs more (R-167)
MAX_IDS = 100                                           # message ids in one In-Reply-To or References header
MAX_ID_CHARS = 250
TRANSFER_ENCODINGS = ("7bit", "8bit", "quoted-printable", "base64")
CHARSETS = ("us-ascii", "utf-8")
MULTIPART_SUBTYPES = ("mixed", "alternative", "related")
BODY_TYPES = ("text/plain", "text/html")
ATTACHMENT_TYPES = {"text/plain": ".txt", "text/markdown": ".md", DOCX: ".docx"}   # ADR 0011 (a): text, Markdown, DOCX
REQUIRED_HEADERS = ("message-id", "from", "date")
SINGLE_HEADERS = ("message-id", "from", "date", "subject", "to", "cc", "reply-to", "sender", "in-reply-to",
                  "references", "mime-version", "content-type", "content-transfer-encoding", "content-disposition")
PART_SINGLE_HEADERS = ("content-type", "content-transfer-encoding", "content-disposition")
MESSAGE_REASONS = ("too_large", "nul_byte", "line_too_long", "non_ascii_header", "parse_defect", "missing_header",
                   "duplicate_header", "bad_message_id", "bad_address", "bad_date", "unsupported_multipart",
                   "too_many_parts", "too_deep", "unsupported_transfer_encoding", "unsupported_charset",
                   "undecodable_text", "too_much_work")
ATTACHMENT_REASONS = ("type_not_allowed", "name_not_allowed", "content_refused")
SYNTHETIC_REASON = "not_synthetic"                      # refused by ``require_synthetic`` (the evidence store, R-54)

# The headers the ``email`` package does not read as unstructured text, fixed when this module loads. It reads a comment
# in a comment by calling itself, and the limit refuses such a header before it is read (R-164). Newer Python
# versions read the last two as structured as well; named here, they are limited on every version.
_STRUCTURED = frozenset(name for name, kind in HeaderRegistry().registry.items()
                        if not issubclass(kind, UnstructuredHeader)) | {"in-reply-to", "references"}
_COMMENT_MARKS = re.compile(r"\\.|[()]")
_MSG_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")
_ATTRIBUTION = re.compile(r"On .{1,200} wrote:")
_ORIGINAL_MARKER = re.compile(r"-{2,}\s*Original Message\s*-{2,}", re.IGNORECASE)
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f/\\]")


class MailRefused(Exception):
    """The original is refused as a whole; ``reason`` is one of ``MESSAGE_REASONS`` (or ``SYNTHETIC_REASON``)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Address:
    display_name: str
    address: str


@dataclass(frozen=True)
class Thread:
    message_id: str
    in_reply_to: tuple[str, ...]
    references: tuple[str, ...]
    parent: str | None
    root: str


@dataclass(frozen=True)
class HtmlPart:
    sha256: str                     # of the decoded part, as it is in the original; never decoded to text
    size: int


@dataclass(frozen=True)
class Attachment:
    filename: str | None
    declared_type: str
    size: int | None                # None for an attached message (message/*), which is refused unread
    sha256: str | None
    kept: bool
    reason: str | None              # one of ATTACHMENT_REASONS when refused
    detail: str | None


@dataclass(frozen=True)
class ParsedMail:
    parser: str
    quote_rules: str
    original_sha256: str
    date: str                       # ISO 8601, UTC
    subject: str
    sender: Address                 # the one From address
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    reply_to: tuple[Address, ...]
    thread: Thread
    text: str
    quoted_spans: tuple[tuple[int, int], ...]
    html_parts: tuple[HtmlPart, ...]
    attachments: tuple[Attachment, ...]

    def as_dict(self) -> dict:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def unquoted_text(self) -> str:
        """The text with every quoted span left out (what a later rule may draw proposals from, ADR 0011 M4)."""
        out, pos = [], 0
        for start, end in self.quoted_spans:
            out.append(self.text[pos:start])
            pos = end
        out.append(self.text[pos:])
        return "".join(out)


class _TooMuchWork(BaseException):
    """Stops a reading. Not an ``Exception``, so that no handler takes it for a fault of the message; ``_read`` turns it
    into a refusal."""


_DEFECT: CodeType = errors.HeaderDefect.__init__.__code__
# Python works these out once and keeps them: a compiled pattern and a character set. What happens inside them is not
# counted, because the first reading in a process would otherwise count more than the next one of the same message. The
# patterns and names a message can ask for are bounded by the limits on its headers. The table for names like ``%41`` is
# made here, before any reading.
HeaderRegistry()("Content-Type", "text/plain; name*=us-ascii''%41")
_KEPT: frozenset[CodeType] = frozenset({re._compile.__code__, encodings.search_function.__code__})  # type: ignore[attr-defined]


class _Work:
    """The work of one reading, on the thread that does it: every call and every return that Python reports to
    ``sys.setprofile``, those of built-in functions included, and ``DEFECT_WORK`` for each defect. Steps and not
    seconds, so a slow and a fast computer give the same answer (R-167)."""

    def __init__(self) -> None:
        self.stopped = False
        self.limit: float = MAX_WORK
        done = 0
        kept: FrameType | None = None

        def count(frame: FrameType, event: str, arg: Any) -> None:       # runs for every step: as little as possible
            nonlocal done, kept
            if kept is not None:
                if frame is kept and event == "return":
                    kept = None
                return
            done += 1
            if event == "call":
                code = frame.f_code
                if code is _DEFECT:
                    done += DEFECT_WORK
                elif code in _KEPT:
                    done -= 1
                    kept = frame
            if done > self.limit:
                self.stopped = True
                raise _TooMuchWork

        def begin() -> None:                                # setting the counter can be a step itself, or not
            nonlocal done
            done = 0

        self.count, self.begin = count, begin
        self.done: Callable[[], int] = lambda: done

    def check(self) -> None:
        """Python takes the counter away once it raises, and the package has one bare ``except:`` that would swallow the
        stop. So this is asked before each header is read and at the end."""
        if self.stopped or sys.getprofile() is not self.count:
            self.stopped = True
            raise _TooMuchWork


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _preflight(data: bytes) -> None:
    if len(data) > MAIL_MAX_BYTES:
        raise MailRefused("too_large", f"a mail original may hold at most {MAIL_MAX_BYTES} bytes")
    if b"\x00" in data:
        raise MailRefused("nul_byte", "a mail original must not contain NUL bytes")
    if any(len(line.rstrip(b"\r")) > MAX_LINE_BYTES for line in data.split(b"\n")):
        raise MailRefused("line_too_long", f"a line is longer than {MAX_LINE_BYTES} bytes")


def _parse_bytes(data: bytes, work: _Work) -> EmailMessage:
    made = headers = content_headers = 0                    # of this reading only, never of another message

    def new_part(policy: Policy) -> EmailMessage:           # the package calls this for every part, before it reads it
        nonlocal made
        made += 1
        if made > MAX_ALL_PARTS:
            raise MailRefused("too_many_parts", f"a message may have at most {MAX_ALL_PARTS} parts, those inside "
                                                "attached mails included")
        return EmailMessage(policy=policy)

    def count_header(lines: list[str]) -> None:             # every header, as it is in the original, before it is read
        nonlocal headers, content_headers
        size = sum(len(line) for line in lines)             # one character for each byte, line ends included
        headers += size
        if headers > MAX_HEADER_BYTES:
            raise MailRefused("too_large", f"the headers of a message may hold at most {MAX_HEADER_BYTES} bytes in "
                                           "all, those of its parts and attached mails included")
        if lines[0].lower().startswith("content-"):
            content_headers += size
            if content_headers > MAX_CONTENT_HEADER_BYTES:
                raise MailRefused("too_large", "the Content- headers of a message may hold at most "
                                               f"{MAX_CONTENT_HEADER_BYTES} bytes in all, those of its parts and "
                                               "attached mails included")

    try:
        reading = _POLICY.clone(message_factory=new_part, count_header=count_header,      # type: ignore[call-arg]
                                check_work=work.check)
        msg = BytesParser(policy=reading).parsebytes(data)
    except MailRefused:             # one of the fixed limits, with its own reason
        raise
    except Exception as e:          # it already reads the Content-Type header here (R-164)
        raise MailRefused("parse_defect", f"the message has a defect: {type(e).__name__}") from None
    assert isinstance(msg, EmailMessage)
    return msg


def _comment_depth(raw: str) -> int:
    """How deep the comments in a header's raw value nest, counted without recursion. A bracket in quotes counts too, so
    it may give more than the ``email`` package finds; line breaks are left out, as the package does before it reads."""
    depth = deepest = 0
    for mark in _COMMENT_MARKS.findall(raw.replace("\r", "").replace("\n", "")):      # "\\(" and "\\)" are skipped
        if mark == "(":
            depth += 1
            deepest = max(deepest, depth)
        elif mark == ")":
            depth = max(depth - 1, 0)
    return deepest


def _check_comments(name: str, raw: str) -> None:
    if name.lower() in _STRUCTURED and _comment_depth(raw) > MAX_COMMENT_DEPTH:
        raise MailRefused("parse_defect", f"the {name} header nests comments deeper than {MAX_COMMENT_DEPTH}")


class _Headers(HeaderRegistry):
    """What the package calls to read any header. It also reads some of an attached mail, which ``_check_headers`` never
    sees, so the limit on nested comments stands here too (R-165)."""

    def __call__(self, name: str, value: str):
        _check_comments(name, value)
        return super().__call__(name, value)


class _Policy(EmailPolicy):
    """The package hands it every header with its folded lines as they are in the original, those of attached mails too,
    before it reads any of it (``header_source_parse``), and again each time it reads one (``header_fetch_parse``).
    ``_parse_bytes`` sets ``count_header`` (R-166) and ``check_work`` (R-167) anew for each message."""

    count_header: Callable[[list[str]], None] | None = None
    check_work: Callable[[], None] | None = None

    def header_source_parse(self, sourcelines: list[str]) -> tuple[str, str]:
        assert self.count_header is not None                # never read uncounted
        self.count_header(sourcelines)
        return super().header_source_parse(sourcelines)

    def header_fetch_parse(self, name: str, value: str):
        assert self.check_work is not None
        self.check_work()
        return super().header_fetch_parse(name, value)


_POLICY = _Policy(raise_on_defect=True, header_factory=_Headers())


def _check_headers(part: EmailMessage, single: tuple[str, ...]) -> None:
    for name, raw in part.raw_items():
        if not (name + raw).isascii():
            raise MailRefused("non_ascii_header", f"the {name} header holds a non-ASCII byte")
    names = [name.lower() for name, _ in part.raw_items()]      # counted unread: get_all() would parse each value
    for name in single:
        if names.count(name) > 1:
            raise MailRefused("duplicate_header", f"the {name} header appears more than once")
    for name, raw in part.raw_items():
        _check_comments(name, raw)
    try:                            # Message-ID is checked by ``_ids`` instead: the same rule on every Python version
        defects = [d for name, value in part.items() if name.lower() != "message-id"
                   for d in getattr(value, "defects", ())]
    except Exception as e:          # whatever the package raises on a malformed header (R-164)
        raise MailRefused("parse_defect", f"a header has a defect: {type(e).__name__}") from None
    if defects:
        raise MailRefused("parse_defect", f"a header has a defect: {type(defects[0]).__name__}")


def _ids(value: str, header: str) -> tuple[str, ...]:
    ids = tuple(_MSG_ID.findall(value))
    if _MSG_ID.sub("", value).strip() or len(ids) > MAX_IDS or any(len(i) > MAX_ID_CHARS for i in ids):
        raise MailRefused("bad_message_id", f"the {header} header must hold only message ids such as <id@host>")
    return ids


def _addresses(msg: EmailMessage, name: str) -> tuple[Address, ...]:
    header = msg[name]
    if header is None:
        return ()
    out = []
    for a in header.addresses:
        if not a.username or not a.domain:
            raise MailRefused("bad_address", f"the {name} header holds an address without a user or a domain")
        out.append(Address(display_name=normalise(a.display_name), address=a.addr_spec))
    return tuple(out)


def _raw(msg: EmailMessage, name: str) -> str:
    """The header's value as it is in the original (unfolded by the ids rule's whitespace), never the ``email``
    package's rendering of it, which may leave out what it could not parse."""
    return next((value for key, value in msg.raw_items() if key.lower() == name), "")


def _thread(msg: EmailMessage) -> Thread:
    own = _ids(_raw(msg, "message-id"), "Message-ID")
    if len(own) != 1:
        raise MailRefused("bad_message_id", "the Message-ID header must hold exactly one message id")
    in_reply_to = _ids(_raw(msg, "in-reply-to"), "In-Reply-To")
    references = _ids(_raw(msg, "references"), "References")
    if own[0] in in_reply_to or own[0] in references:
        raise MailRefused("bad_message_id", "a message cannot refer to its own message id")
    parent = in_reply_to[0] if in_reply_to else (references[-1] if references else None)
    root = references[0] if references else (parent or own[0])
    return Thread(message_id=own[0], in_reply_to=in_reply_to, references=references, parent=parent, root=root)


def _date(msg: EmailMessage) -> str:
    when = msg["date"].datetime
    if when is None or when.tzinfo is None:
        raise MailRefused("bad_date", "the Date header must be an RFC 5322 date with a time zone")
    return when.astimezone(UTC).isoformat()


def _leaves(msg: EmailMessage) -> list[EmailMessage]:
    leaves: list[EmailMessage] = []
    count = 0

    def walk(part: EmailMessage, depth: int) -> None:
        nonlocal count
        count += 1
        if count > MAX_PARTS:
            raise MailRefused("too_many_parts", f"a message may have at most {MAX_PARTS} parts")
        if part is not msg:
            _check_headers(part, PART_SINGLE_HEADERS)
        if part.get_content_maintype() == "multipart":
            if part.get_content_subtype() not in MULTIPART_SUBTYPES:
                raise MailRefused("unsupported_multipart", f"{part.get_content_type()} is not supported")
            if depth >= MAX_DEPTH:
                raise MailRefused("too_deep", f"multipart parts may nest at most {MAX_DEPTH} levels")
            for sub in part.iter_parts():
                assert isinstance(sub, EmailMessage)
                walk(sub, depth + 1)
            return
        leaves.append(part)

    walk(msg, 0)
    return leaves


def _payload(part: EmailMessage) -> bytes:
    cte = str(part.get("content-transfer-encoding", "7bit")).strip().lower()
    if cte not in TRANSFER_ENCODINGS:
        raise MailRefused("unsupported_transfer_encoding", f"the transfer encoding {cte!r} is not supported")
    try:
        data = part.get_payload(decode=True)
    except (errors.MessageError, ValueError, LookupError, UnicodeError) as e:
        raise MailRefused("parse_defect", f"a part has a defect: {type(e).__name__}") from None
    return data if isinstance(data, bytes) else b""


def _charset(part: EmailMessage) -> str:
    charset = (part.get_content_charset() or "us-ascii").lower()
    if charset not in CHARSETS:
        raise MailRefused("unsupported_charset", f"the charset {charset!r} is not supported")
    return charset


def _is_body(part: EmailMessage) -> bool:
    return (part.get_content_type() in BODY_TYPES and part.get_content_disposition() != "attachment"
            and part.get_filename() is None)


def _attachment(part: EmailMessage) -> Attachment:
    declared = part.get_content_type()
    filename = part.get_filename()
    filename = normalise(filename) if filename is not None else None
    if part.get_content_maintype() == "message":    # an attached message: refused unread, never parsed
        return Attachment(filename, declared, None, None, False, "type_not_allowed",
                          f"{declared} attachments are not allowed")
    data = _payload(part)
    size, sha = len(data), _sha(data)

    def refused(reason: str, detail: str) -> Attachment:
        return Attachment(filename, declared, size, sha, False, reason, detail)

    if declared not in ATTACHMENT_TYPES:
        return refused("type_not_allowed", f"{declared} attachments are not allowed")
    if (filename is None or _UNSAFE_NAME.search(filename) is not None
            or not filename.lower().endswith(ATTACHMENT_TYPES[declared])):
        return refused("name_not_allowed", f"a {declared} attachment needs a plain file name ending in "
                                           f"{ATTACHMENT_TYPES[declared]}")
    if declared == DOCX:
        try:
            docx_preflight(data)
        except ParseRefused as e:
            return refused("content_refused", f"the DOCX is refused ({e.reason})")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return refused("content_refused", f"{declared} content must be UTF-8 text")
        if "\x00" in text:
            return refused("content_refused", f"{declared} content must not contain NUL characters")
    return Attachment(filename, declared, size, sha, True, None, None)


def quoted_spans(text: str) -> tuple[tuple[int, int], ...]:
    """The fixed rules ``quote/1``, line by line over LF-normalised text:
    1. a line whose first non-space character is ``>`` is quoted;
    2. a line that is only ``-----Original Message-----`` (two or more hyphens each side, any case) and every
       non-blank line after it are quoted;
    3. a line ``On ... wrote:`` is quoted when the next non-blank line is quoted;
    4. quoted lines separated only by blank lines form one span. Spans are half-open, from the first quoted line's
       start to the last quoted line's end (its line feed excluded)."""
    lines, pos = [], 0
    for line in text.split("\n"):
        lines.append((pos, pos + len(line), line))
        pos += len(line) + 1
    quoted = [False] * len(lines)
    for i, (_, _, line) in enumerate(lines):
        if _ORIGINAL_MARKER.fullmatch(line.strip()):
            for j in range(i, len(lines)):
                quoted[j] = bool(lines[j][2].strip())
            break
        if line.lstrip(" ").startswith(">"):
            quoted[i] = True
    for i, (_, _, line) in enumerate(lines):
        if not quoted[i] and _ATTRIBUTION.fullmatch(line.strip()):
            j = i + 1
            while j < len(lines) and not lines[j][2].strip():
                j += 1
            if j < len(lines) and quoted[j]:
                quoted[i] = True
    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(lines):
        if not quoted[i]:
            i += 1
            continue
        start, end, j = lines[i][0], lines[i][1], i + 1
        while j < len(lines):
            if quoted[j]:
                end, j = lines[j][1], j + 1
                continue
            k = j
            while k < len(lines) and not quoted[k] and not lines[k][2].strip():
                k += 1
            if k < len(lines) and quoted[k]:
                j = k
                continue
            break
        spans.append((start, end))
        i = j
    return tuple(spans)


def parse(data: bytes) -> ParsedMail:
    """Parse one original; ``MailRefused`` if the message as a whole is refused. Deterministic.

    The work is done on a new thread, which this function waits for. The ``email`` package calls itself for whatever is
    nested, so on the caller's thread the room left on its call stack would decide whether a deeply nested message is
    read: the sync's reading and the evidence store's, a little deeper, could disagree (R-164). A new thread always
    starts with the same room. Every error reaches the caller as it was raised."""
    if not isinstance(data, bytes):
        raise TypeError("a mail original is bytes")
    parsed: list[ParsedMail] = []
    failed: list[BaseException] = []

    def work() -> None:
        try:
            parsed.append(_read(data))
        except BaseException as e:                          # raised again below, on the caller's thread
            failed.append(e)

    thread = threading.Thread(target=work, name="mail-parse")
    thread.start()
    thread.join()
    if failed:
        raise failed.pop()
    return parsed[0]


def _read(data: bytes) -> ParsedMail:
    """What ``parse`` runs on the new thread. The ``RecursionError`` is turned into a refusal here and not in ``parse``:
    there it could also be the caller's own, which says nothing about the message. The counter of the work is this
    reading's own; what was set on the thread before is set again at the end, also after an error (R-167)."""
    work, before = _Work(), sys.getprofile()
    sys.setprofile(work.count)
    try:
        work.begin()
        parsed = _parse_message(data, work)
        work.check()
        return parsed
    except RecursionError:
        raise MailRefused("parse_defect", "the message nests too deep to be read: RecursionError") from None
    finally:
        work.limit = math.inf                               # the reading is over: no stop inside the next line
        sys.setprofile(before)
        if work.stopped:                                    # whatever came of it, also when the stop was swallowed
            raise MailRefused("too_much_work", f"reading it takes more than {MAX_WORK} steps of work") from None


def _parse_message(data: bytes, work: _Work) -> ParsedMail:
    _preflight(data)
    msg = _parse_bytes(data, work)
    _check_headers(msg, SINGLE_HEADERS)
    for name in REQUIRED_HEADERS:
        if msg[name] is None:
            raise MailRefused("missing_header", f"the {name} header is required")
    thread = _thread(msg)
    date = _date(msg)
    sender = _addresses(msg, "from")
    if len(sender) != 1:
        raise MailRefused("bad_address", "the From header must hold exactly one address")
    to, cc, reply_to = (_addresses(msg, n) for n in ("to", "cc", "reply-to"))
    subject = normalise(str(msg["subject"] or ""))
    texts: list[str] = []
    html: list[HtmlPart] = []
    attachments: list[Attachment] = []
    for part in _leaves(msg):
        if not _is_body(part):
            attachments.append(_attachment(part))
            continue
        charset = _charset(part)
        data_part = _payload(part)
        if part.get_content_type() == "text/html":
            html.append(HtmlPart(sha256=_sha(data_part), size=len(data_part)))
            continue
        try:
            decoded = data_part.decode(charset)
        except UnicodeDecodeError:
            raise MailRefused("undecodable_text", f"a text part does not decode as {charset}") from None
        if "\x00" in decoded:
            raise MailRefused("undecodable_text", "a text part holds a NUL character")
        texts.append(normalise(decoded))
    text = "\n".join(texts)
    return ParsedMail(parser=PARSER_VERSION, quote_rules=QUOTE_RULES, original_sha256=_sha(data), date=date,
                      subject=subject, sender=sender[0], to=to, cc=cc, reply_to=reply_to, thread=thread, text=text,
                      quoted_spans=quoted_spans(text), html_parts=tuple(html), attachments=tuple(attachments))


def _synthetic_domain(domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    return domain == "example" or domain.endswith(".example")


def require_synthetic(parsed: ParsedMail) -> ParsedMail:
    """Every address and every message id must be under the reserved ``.example`` domain (RFC 2606): the interim
    evidence store takes synthetic fixtures only (R-54, R-126 A)."""
    addresses = [parsed.sender, *parsed.to, *parsed.cc, *parsed.reply_to]
    ids = [parsed.thread.message_id, *parsed.thread.in_reply_to, *parsed.thread.references]
    domains = [a.address.rsplit("@", 1)[-1] for a in addresses] + [i[1:-1].rsplit("@", 1)[-1] for i in ids]
    if not all(_synthetic_domain(d) for d in domains):
        raise MailRefused(SYNTHETIC_REASON, "every address and message id must be under the .example domain "
                                            "(synthetic fixtures only)")
    return parsed
