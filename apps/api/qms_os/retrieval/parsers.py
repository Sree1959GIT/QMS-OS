"""Text extraction for ingestion (MVP-2 slice 3; ADR 0009 (c); R-88, R-94): plain text, Markdown and DOCX by
text-only extraction, with the Python standard library only (``zipfile``, ``xml.etree.ElementTree``).

Every parser returns a ``Parsed``: the **revision text** (NFC, LF line endings) and its paragraphs as half-open
character spans, each flagged when it is a heading. Plain text and Markdown keep the original text (normalised); a
paragraph is a run of non-blank lines. DOCX reads ``word/document.xml`` only (headers, footers, comments, footnotes,
images and embedded objects are ignored): each paragraph (``w:p``) is one line; tracked insertions (``w:ins``) are
kept and tracked deletions (``w:del``) dropped, so the text reads as with all changes accepted; table cells are read
row by row, one paragraph each. A heading is a Markdown ``#`` line, a DOCX paragraph with style ``Heading 1`` to
``Heading 9``, or a short line that starts with a section number such as ``4.2`` followed by a word.

``docx_preflight`` refuses, before any XML is parsed: a package over 10 MiB (R-50), anything that is not a ZIP
package (a password-protected DOCX is an encrypted OLE container), encrypted ZIP members, a macro-enabled package,
a missing or over-20-MiB ``word/document.xml``, XML that is not UTF-8, and any XML holding ``<!DOCTYPE`` or
``<!ENTITY`` (this rules out entity-expansion attacks). The evidence store runs it on every DOCX it stores.
"""
from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from ..evidence.contract import DOCX, MAX_BYTES

MAX_DOCUMENT_XML = 20 * 1024 * 1024                  # uncompressed word/document.xml (R-94)
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"      # encrypted (password-protected) OOXML is an OLE container
MACRO_MARKERS = (b"macroenabled", b"vbaproject")
NUMBERED_HEADING = re.compile(r"(\d+(?:\.\d+)*)\.?[ \t]+[^\W\d_]")
MD_HEADING = re.compile(r"(#{1,6})[ \t]+(\S.*)")
HEADING_STYLE = re.compile(r"heading ?([1-9])", re.I)
MAX_HEADING_CHARS = 120
TEXT_MIMES = ("text/plain", "text/markdown")
MIME_TYPES = (*TEXT_MIMES, DOCX)


class ParseRefused(Exception):
    """The original cannot be ingested; ``reason`` is a short code."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Paragraph:
    start: int
    end: int                       # half-open [start, end) in the revision text, code points
    heading: str | None = None     # the section label when the paragraph is a heading


@dataclass(frozen=True)
class Parsed:
    text: str
    paragraphs: tuple[Paragraph, ...]


def normalise(text: str) -> str:
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def _numbered(line: str) -> bool:
    return (len(line) <= MAX_HEADING_CHARS and not line.rstrip().endswith(".")
            and NUMBERED_HEADING.match(line) is not None)


def _paragraphs(text: str, heading_of) -> tuple[Paragraph, ...]:
    """Runs of non-blank lines; a heading line is always a paragraph of its own."""
    out: list[Paragraph] = []
    start: int | None = None
    pos = 0
    prev_end = 0
    for line in text.split("\n"):
        end = pos + len(line)
        label = heading_of(line.strip()) if line.strip() else None
        if not line.strip() or label is not None:
            if start is not None:
                out.append(Paragraph(start, prev_end))
                start = None
            if label is not None:
                lead = len(line) - len(line.lstrip())
                out.append(Paragraph(pos + lead, pos + len(line.rstrip()), label))
        else:
            if start is None:
                start = pos + len(line) - len(line.lstrip())
            prev_end = pos + len(line.rstrip())
        pos = end + 1
    if start is not None:
        out.append(Paragraph(start, prev_end))
    return tuple(out)


def _decode(data: bytes) -> str:
    try:
        return normalise(data.decode("utf-8"))
    except UnicodeDecodeError:
        raise ParseRefused("not_utf8", "text originals must be UTF-8") from None


def parse_text(data: bytes) -> Parsed:
    text = _decode(data)
    return Parsed(text, _paragraphs(text, lambda line: line if _numbered(line) else None))


def parse_markdown(data: bytes) -> Parsed:
    text = _decode(data)

    def heading_of(line: str) -> str | None:
        m = MD_HEADING.fullmatch(line)
        if m:
            return m.group(2).rstrip("# \t") or None
        return line if _numbered(line) else None
    return Parsed(text, _paragraphs(text, heading_of))


# ---------- DOCX ----------

def docx_preflight(data: bytes) -> zipfile.ZipFile:
    """The open package, or ``ParseRefused`` (R-94). Nothing is parsed as XML here."""
    if len(data) > MAX_BYTES:
        raise ParseRefused("too_large", f"a package may hold at most {MAX_BYTES} bytes")
    if data.startswith(OLE_MAGIC):
        raise ParseRefused("password_protected", "password-protected (encrypted) documents are refused")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ParseRefused("not_docx", "the content is not a DOCX package") from None
    infos = z.infolist()
    if any(i.flag_bits & 0x1 for i in infos):
        raise ParseRefused("password_protected", "encrypted package members are refused")
    names = {i.filename.lower() for i in infos}
    if any("vbaproject" in n or n.endswith(".docm") for n in names):
        raise ParseRefused("macro_enabled", "macro-enabled packages are refused")
    try:
        doc = z.getinfo("word/document.xml")
    except KeyError:
        raise ParseRefused("not_docx", "the package has no word/document.xml") from None
    if doc.file_size > MAX_DOCUMENT_XML:
        raise ParseRefused("too_large", f"word/document.xml may hold at most {MAX_DOCUMENT_XML} bytes")
    for info in infos:
        if not info.filename.lower().endswith((".xml", ".rels")):
            continue
        if info.file_size > MAX_DOCUMENT_XML:
            raise ParseRefused("too_large", f"{info.filename} is over {MAX_DOCUMENT_XML} bytes uncompressed")
        raw = _read_capped(z, info)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in raw[:4]:
            raise ParseRefused("not_utf8", "package XML must be UTF-8")
        lowered = raw.lower()
        if b"<!doctype" in lowered or b"<!entity" in lowered:
            raise ParseRefused("doctype", "XML with a DOCTYPE or ENTITY declaration is refused")
        if info.filename == "[Content_Types].xml" and any(m in lowered for m in MACRO_MARKERS):
            raise ParseRefused("macro_enabled", "macro-enabled packages are refused")
    return z


def _read_capped(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read at most the cap plus one byte, so a member whose header understates its size is still refused."""
    with z.open(info) as f:
        raw = f.read(MAX_DOCUMENT_XML + 1)
    if len(raw) > MAX_DOCUMENT_XML:
        raise ParseRefused("too_large", f"{info.filename} is over {MAX_DOCUMENT_XML} bytes uncompressed")
    return raw


def _runs_text(el: ET.Element) -> str:
    """The text of ``el`` with tracked deletions dropped and insertions kept."""
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        tag = node.tag
        if tag in (f"{W}del", f"{W}moveFrom", f"{W}delText", f"{W}instrText"):
            return
        if tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif tag == f"{W}tab":
            parts.append("\t")
        elif tag in (f"{W}br", f"{W}cr"):
            parts.append(" ")
        for child in node:
            walk(child)
    walk(el)
    return "".join(parts)


def _style(p: ET.Element) -> str | None:
    ps = p.find(f"{W}pPr/{W}pStyle")
    return ps.get(f"{W}val") if ps is not None else None


def _docx_lines(body: ET.Element) -> list[tuple[str, bool]]:
    """(line, styled heading) in reading order: paragraphs, and table cells row by row."""
    lines: list[tuple[str, bool]] = []

    def block(node: ET.Element) -> None:
        if node.tag == f"{W}p":
            style = _style(node) or ""
            lines.append((_runs_text(node), HEADING_STYLE.fullmatch(style) is not None))
        elif node.tag == f"{W}tbl":
            for tr in node.iter(f"{W}tr"):
                for tc in tr.findall(f"{W}tc"):
                    cell = " ".join(t for t in (_runs_text(p).strip() for p in tc.iter(f"{W}p")) if t)
                    lines.append((cell, False))
        elif node.tag in (f"{W}sdt", f"{W}sdtContent", f"{W}ins", f"{W}moveTo"):
            for child in node:
                block(child)
    for child in body:
        block(child)
    return lines


def parse_docx(data: bytes) -> Parsed:
    z = docx_preflight(data)
    raw = _read_capped(z, z.getinfo("word/document.xml"))
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise ParseRefused("malformed", "word/document.xml is not well-formed XML") from None
    body = root.find(f"{W}body")
    if body is None:
        raise ParseRefused("malformed", "word/document.xml has no body")
    lines = [(normalise(t).replace("\n", " ").strip(), styled) for t, styled in _docx_lines(body)]
    lines = [(t, styled) for t, styled in lines if t]
    text = "\n".join(t for t, _ in lines) + ("\n" if lines else "")
    paragraphs: list[Paragraph] = []
    pos = 0
    for t, styled in lines:
        heading = t if styled or _numbered(t) else None
        paragraphs.append(Paragraph(pos, pos + len(t), heading))
        pos += len(t) + 1
    return Parsed(text, tuple(paragraphs))


PARSERS = {"text/plain": parse_text, "text/markdown": parse_markdown, DOCX: parse_docx}


def parse(data: bytes, mime: str) -> Parsed:
    if mime not in PARSERS:
        raise ParseRefused("unsupported_type", f"only {', '.join(MIME_TYPES)} originals can be ingested")
    return PARSERS[mime](data)
