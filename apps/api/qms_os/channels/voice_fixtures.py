"""Synthetic voice originals and their fixture transcripts (MVP-3 slice 1; ADR 0010, voice golden cases; R-107 A,
R-115). Never a real voice: each recording is generated here, deterministically, from its case id.

A recording is an Ogg container (RFC 3533) with an Opus identification header and comment header (RFC 7845) and then
one placeholder packet per 20 ms of declared duration. The placeholder packet is the three bytes ``F8 FF FE`` (an
Opus TOC byte for a 20 ms frame and two payload bytes); it carries no speech, and nothing in QMS OS decodes it (no
audio decoder, R-107 A). The page checksums are computed as RFC 3533 defines them. The comment header names the
recording synthetic and gives its case id.

The ``simulated`` speech recogniser (``providers/speech.py``) keys on the SHA-256 of these bytes: it returns the
fixture transcript of the case, "as recognised" (V5 is misrecognised on purpose: "fifty" for "fifteen"). Voice
cases V7 to V11 of ADR 0010 reuse V1's recording, so only V1 to V6 have recordings of their own.

The bytes are generated at run time, never committed (CLAUDE.md: no raw voice in GitHub or fixtures)."""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from functools import cache

SAMPLE_RATE = 48_000
FRAME_MS = 20
PACKETS_PER_PAGE = 50
PLACEHOLDER_PACKET = b"\xf8\xff\xfe"
VENDOR = b"QMS OS synthetic voice fixture (no voice)"


@dataclass(frozen=True)
class VoiceCase:
    case_id: str
    speaker: str                    # fixture person key (the e-mail local part in qms_os.fixtures)
    duration_ms: int
    words: tuple[tuple[str, float], ...]   # the transcript "as recognised", word by word, with a confidence each

    @property
    def transcript(self) -> str:
        return " ".join(w for w, _ in self.words)


def _words(text: str, low: dict[str, float] | None = None) -> tuple[tuple[str, float], ...]:
    low = low or {}
    return tuple((w, low.get(w, 0.97)) for w in text.split())


# ADR 0010, *Voice golden cases*: the transcript as the simulated recogniser returns it. AUDITOR is the trained
# Quality auditor of the fixture organisation, as for the golden questions G1 and G5.
CASES = (
    VoiceCase("V1", "qa_auditor", 3_200, _words("How often must controlled documents be reviewed?")),
    VoiceCase("V2", "qa_auditor", 3_600, _words("Within how many working days is the audit report issued?")),
    VoiceCase("V3", "ma", 2_800, _words("What is the Project Alder contingency reserve?")),
    VoiceCase("V4", "qa_auditor", 2_800, _words("What is the Project Alder contingency reserve?")),
    VoiceCase("V5", "qa_auditor", 3_400, _words("Is the audit report issued within fifty working days?",
                                                {"fifty": 0.41})),
    VoiceCase("V6", "ma", 3_000, _words("Approve revision C of the document control procedure")),
)
BY_ID = {c.case_id: c for c in CASES}


def _crc_table() -> tuple[int, ...]:
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else (r << 1)
        table.append(r & 0xFFFFFFFF)
    return tuple(table)


_CRC = _crc_table()


def ogg_crc(data: bytes) -> int:
    """The Ogg page checksum (RFC 3533: polynomial 0x04C11DB7, initial value 0, no reflection, no final XOR)."""
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[((crc >> 24) & 0xFF) ^ b]
    return crc


def _page(header_type: int, granule: int, serial: int, seq: int, packets: list[bytes]) -> bytes:
    lacing = bytearray()
    for p in packets:
        n = len(p)
        lacing += b"\xff" * (n // 255) + bytes([n % 255])
    head = struct.pack("<4sBBqIIIB", b"OggS", 0, header_type, granule, serial, seq, 0, len(lacing))
    page = bytearray(head + bytes(lacing) + b"".join(packets))
    struct.pack_into("<I", page, 22, ogg_crc(bytes(page)))
    return bytes(page)


@cache
def recording(case_id: str) -> bytes:
    """The synthetic recording of a voice case (V1 to V6), byte for byte the same on every run."""
    case = BY_ID[case_id]
    serial = int.from_bytes(hashlib.sha256(f"qms-os-voice-{case_id}".encode()).digest()[:4], "little")
    opus_head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, 312, SAMPLE_RATE, 0, 0)
    comment = f"QMS_SYNTHETIC=1;CASE={case_id}".encode()
    opus_tags = b"OpusTags" + struct.pack("<I", len(VENDOR)) + VENDOR + struct.pack("<I", 1) + \
        struct.pack("<I", len(comment)) + comment
    pages = [_page(0x02, 0, serial, 0, [opus_head]), _page(0x00, 0, serial, 1, [opus_tags])]
    frames = case.duration_ms // FRAME_MS
    samples = SAMPLE_RATE * FRAME_MS // 1000
    seq, done = 2, 0
    while done < frames:
        n = min(PACKETS_PER_PAGE, frames - done)
        done += n
        last = done == frames
        pages.append(_page(0x04 if last else 0x00, done * samples, serial, seq, [PLACEHOLDER_PACKET] * n))
        seq += 1
    return b"".join(pages)


@cache
def recording_sha256(case_id: str) -> str:
    return hashlib.sha256(recording(case_id)).hexdigest()


@cache
def case_by_sha256() -> dict[str, VoiceCase]:
    return {recording_sha256(c.case_id): c for c in CASES}
