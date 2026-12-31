"""The invented messages for the live test mailbox (MVP-4 slice 14c, part 2; R-131, R-171): 200 messages, always the
same bytes, in folders of 1, 49 and three times 50, with their SHA-256. **Synthetic; every address and message id
under ``.example``** (RFC 2606, R-141), so the rule for messages stays as it is.

The mailbox's owner uploads them with a mail program, folder by folder (``docs/LIVE-MAILBOX-TEST.md``); nothing here
sends or uploads anything. The first message gives exactly one proposal (``facts.py``), in which the owner reads the
SHA-256 that QMS OS stored; the others give none, so the list stays short. The list of the SHA-256 values lies beside
the folders, not in them, so that nobody uploads it."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..auth.keys import git_work_tree_of
from . import fixtures as F

STAGES = (("stage-1", 1), ("stage-2", 49), ("stage-3a", 50), ("stage-3b", 50), ("stage-3c", 50))
SUMS = "SHA256.txt"
COMPLAINT = "Order FX-2001 (fixture) arrived damaged."


def message(number: int) -> bytes:
    """Message ``number``, from 1."""
    order = f"FX-{2000 + number} (fixture)"
    text = COMPLAINT if number == 1 else f"Order {order} arrived. We counted {number} boxes."
    lines = ["Hello Sales Desk,", "", text, "", "Regards,", "Fixture Buyer A"]
    headers = [("Message-ID", f"<upload.{number:04d}@{F.CUSTOMER}>"),
               ("Date", f"Tue, 01 Dec 2026 {8 + number // 60:02d}:{number % 60:02d}:00 +0000"),
               ("From", F.BUYER), ("To", F.SALES), ("Subject", f"Arrival of order {order}"), ("MIME-Version", "1.0"),
               ("Content-Type", "text/plain; charset=utf-8"), ("Content-Transfer-Encoding", "7bit")]
    return "\r\n".join([*(f"{name}: {value}" for name, value in headers), "", *lines, ""]).encode("ascii")


def files() -> list[tuple[str, bytes]]:
    """Every message with its place, ``stage-1/0001.eml`` and so on, in the order of the upload."""
    out, number = [], 0
    for folder, size in STAGES:
        for _ in range(size):
            number += 1
            out.append((f"{folder}/{number:04d}.eml", message(number)))
    return out


def write(folder: str) -> list[tuple[str, int]]:
    """Writes them into a new or empty folder outside every Git work tree; the folders with their numbers."""
    out = Path(folder)
    if not out.is_absolute():
        raise ValueError("the folder must be an absolute path")
    tree = git_work_tree_of(out if out.exists() else out.parent)
    if tree is not None:
        raise ValueError(f"refusing a folder inside the Git work tree {tree}: synthetic mail is never committed")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("the folder must be new or empty")
    sums = []
    for name, data in files():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    (out / SUMS).write_text("".join(sums), encoding="ascii", newline="\n")
    return list(STAGES)
