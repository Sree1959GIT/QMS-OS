"""Builds the DOCX fixtures FXD-02 and FXD-06 (ADR 0009 (h); R-94) with the Python standard library only.

The script is the fixtures' source: the generated files are never edited by hand. The bytes are reproducible: fixed
member order, a fixed timestamp (1980-01-01) and fixed compression. Everything in them is fictional
(``fixture-org.example``) and copies no real document.

FXD-02 has a ``Heading 2`` paragraph for section 5.1 and, in section 6.3, a tracked deletion (``w:del``) of
"15 working days" next to the tracked insertion (``w:ins``) of "10 working days". FXD-06 states its contingency
reserve in a table cell. Usage: ``python -m qms_os.documents.fixture_docx OUT_DIR`` writes ``FXD-02.docx`` and
``FXD-06.docx``.
"""
from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STAMP = (1980, 1, 1, 0, 0, 0)
AUTHOR = "Fixture author"
WHEN = "2026-01-10T00:00:00Z"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '</Types>')
RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>')
DOC_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/></Relationships>')


def _styles() -> str:
    styles = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/></w:style>'
                     for n in range(1, 4))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="{W}">'
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
            '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
            f'{styles}</w:styles>')


def _run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _para(*parts: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}{''.join(parts)}</w:p>"


def _ins(n: int, text: str) -> str:
    return f'<w:ins w:id="{n}" w:author="{AUTHOR}" w:date="{WHEN}">{_run(text)}</w:ins>'


def _del(n: int, text: str) -> str:
    return (f'<w:del w:id="{n}" w:author="{AUTHOR}" w:date="{WHEN}"><w:r>'
            f'<w:delText xml:space="preserve">{escape(text)}</w:delText></w:r></w:del>')


def _table(rows: list[tuple[str, str]]) -> str:
    cells = "".join("<w:tr>" + "".join(f"<w:tc>{_para(_run(c))}</w:tc>" for c in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{cells}</w:tbl>"


def _document(body: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>{body}'
            '</w:body></w:document>')


def _package(document_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in (("[Content_Types].xml", CONTENT_TYPES), ("_rels/.rels", RELS),
                           ("word/_rels/document.xml.rels", DOC_RELS), ("word/document.xml", document_xml),
                           ("word/styles.xml", _styles())):
            info = zipfile.ZipInfo(name, date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


def fxd02() -> bytes:
    """FXD-02 Internal audit procedure (fixture), revision 2."""
    return _package(_document(
        _para(_run("Internal audit procedure (fixture)"), style="Title")
        + _para(_run("Synthetic fixture for fixture-org.example; not a real document."))
        + _para(_run("5 Independence"), style="Heading1")
        + _para(_run("5.1 Auditor independence"), style="Heading2")
        + _para(_run("An auditor does not audit their own department."))
        + _para(_run("6 Reporting"), style="Heading1")
        + _para(_run("6.3 Audit report"), style="Heading2")
        + _para(_run("The audit report is issued within "), _del(1, "15 working days"), _ins(2, "10 working days"),
                _run(" after the closing meeting."))))


def fxd06() -> bytes:
    """FXD-06 Project Alder cost baseline (fixture), revision 1 (confidential)."""
    return _package(_document(
        _para(_run("Project Alder cost baseline (fixture)"), style="Title")
        + _para(_run("Synthetic fixture for fixture-org.example; not a real document."))
        + _para(_run("1 Scope"), style="Heading1")
        + _para(_run("This baseline covers the fictional Project Alder."))
        + _para(_run("2 Reserves"), style="Heading1")
        + _table([("Item", "Value"), ("Contingency reserve", "8 % of the baseline")])))


FILES = {"FXD-02.docx": fxd02, "FXD-06.docx": fxd06}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m qms_os.documents.fixture_docx OUT_DIR", file=sys.stderr)
        return 2
    out = Path(args[0])
    out.mkdir(parents=True, exist_ok=True)
    for name, build in FILES.items():
        (out / name).write_bytes(build())
        print(f"wrote {out / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
