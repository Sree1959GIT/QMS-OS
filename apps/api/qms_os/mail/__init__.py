"""Fixture mail (MVP-4; docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md; R-126 A, R-141).

Slice 1 only: synthetic RFC 5322 messages generated in code (``fixtures``), their storage as ``message/rfc822``
originals in the interim evidence store (``qms_os.evidence``), and a deterministic parser built on the standard
library's ``email`` package (``parser``). Nothing here reads a mailbox, opens a network connection, renders HTML,
or grants, approves, releases, signs or sends anything (R-108, R-129): a parsed message is data only.
"""
