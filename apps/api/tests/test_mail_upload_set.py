"""The invented messages for the live test mailbox (MVP-4 slice 14c, part 2; R-131, R-141, R-171): always the same
bytes, in folders of 1, 49 and three times 50, with their SHA-256. Synthetic; mode ``test``, no mailbox and no
connection outside this computer."""
from __future__ import annotations

import hashlib
from email import message_from_bytes

import pytest
from sqlalchemy import select
from test_mail_live import (
    BOX,
    certificates,  # noqa: F401 - a fixture
    live,  # noqa: F401 - a fixture
    way,  # noqa: F401 - a fixture
)
from test_mail_sync import MINE, OWNER

from qms_os.auth.keys import git_work_tree_of
from qms_os.mail import __main__ as CLI
from qms_os.mail import facts
from qms_os.mail import upload_set as U
from qms_os.mail.parser import parse, require_synthetic
from qms_os.models import EvidenceObject

# The SHA-256 of the list of SHA-256 values. Another value means other messages than the ones of the guide
ALL = "37f664ae8f66f3bf59bf0c8c63608cad2378b1463ccfb85761224bdc1aafe949"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    if U.git_work_tree_of(tmp_path) is not None:                     # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(U, "git_work_tree_of", lambda _p: None)
    return tmp_path / "upload"


def test_the_command_writes_five_folders_and_the_list(folder, capsys):
    assert CLI.main(["write-upload", str(folder)]) == 0
    found = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    listed = found.pop("SHA256.txt")
    assert [sum(n.startswith(f"{f}/") for n in found) for f, _ in U.STAGES] == [1, 49, 50, 50, 50] and len(found) == 200
    assert dict(U.files()) == found
    lines = [line.split("  ") for line in listed.decode("ascii").splitlines()]
    assert lines == [[hashlib.sha256(found[name]).hexdigest(), name] for name in sorted(found)]
    assert hashlib.sha256(listed).hexdigest() == ALL
    assert capsys.readouterr().out.splitlines()[0] == "wrote stage-1: 1 message"


def test_every_message_is_invented_and_only_the_first_gives_a_proposal():
    ids = set()
    for n, (name, data) in enumerate(U.files(), 1):
        m = parse(data)
        require_synthetic(m)                                         # R-141: everything under .example
        ids.add(m.thread.message_id)
        found = [(p.kind, p.value) for p in facts.extract(m)]
        assert found == ([("complaint", "damaged")] if n == 1 else []), name
        assert data.isascii() and data.count(b"\n") == data.count(b"\r\n") and data.endswith(b"\r\n")
        assert max(map(len, data.split(b"\r\n"))) <= 78 and not message_from_bytes(data).defects
    assert len(ids) == 200


@pytest.mark.parametrize("what", ["not empty", "a file", "a relative path", "a Git work tree"])
def test_a_folder_that_will_not_do_is_refused(folder, monkeypatch, capsys, what):
    if what == "not empty":
        folder.mkdir()
        (folder / "something").write_text("x")
    elif what == "a file":
        folder.write_text("x")
    elif what == "a relative path":
        folder = type(folder)("upload")
    else:
        (folder.parent / "tree" / ".git").mkdir(parents=True)
        monkeypatch.setattr(U, "git_work_tree_of", git_work_tree_of)
        folder = folder.parent / "tree" / "upload"
    before = sorted(folder.rglob("*")) if folder.is_dir() else None
    assert CLI.main(["write-upload", str(folder)]) == 1
    assert "refused: " in capsys.readouterr().err
    assert (sorted(folder.rglob("*")) if folder.is_dir() else None) == before


def test_the_stages_of_the_guide_work_against_the_stand_in(live):  # noqa: F811
    """One message, 49 more, then 150 in parts: every one stored once, with the SHA-256 of the list."""
    live.approve()
    sid = live.ms.activate(mailbox=BOX)
    todo, stored = U.files(), 0
    for stage, size in U.STAGES:
        for name, data in todo[stored:stored + size]:
            live.fake.deliver(f"m-{name[-8:-4]}", data, "INBOX")
        stored += size
        got, more = 0, True
        while more:
            body = live.sync(sid)
            assert body["refused"] == 0, stage
            got, more = got + body["stored"], body["more"]
        assert got == size, stage
        rows = live.ms.as_(OWNER).whole_list(f"{MINE}/{sid}/proposals")
        assert [(r["sha256"], r["value"]) for r in rows] == [(hashlib.sha256(todo[0][1]).hexdigest(), "damaged")]
    with live.ms.session() as s:
        kept = set(s.scalars(select(EvidenceObject.sha256)))
    assert kept >= {hashlib.sha256(data).hexdigest() for _, data in todo}
