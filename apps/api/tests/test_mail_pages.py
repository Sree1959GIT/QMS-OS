"""The two mail lists in pages (R-172; R-142, R-144, R-163). Mode ``test``; synthetic mail only.

- Nothing missing, nothing twice, nothing hidden shown: ``test_all_pages_together_are_the_full_list_*`` compares every
  page with ``_old_messages`` and ``_old_proposals``, the rule as it stood before the pages, for every fixture person
  and for agents of every ceiling, over a whole mailbox and over named folders.
- The page itself: ``test_the_pages_have_the_right_sizes``, ``test_hidden_mail_never_makes_a_page_shorter_*``,
  ``test_new_mail_between_two_pages_*``, ``test_before_*``, ``test_a_scope_that_ends_between_two_pages_*``,
  ``test_a_message_in_two_folders_*``.
- What is read: ``test_only_the_mails_of_the_page_are_read``, ``test_one_message_or_proposal_is_looked_up_alone``.
- The ten seconds: ``test_a_page_ends_after_ten_seconds_*``.
- Mutations: ``test_mutation_*``. Each changes the rule in one place and must fail a test above at its assertion.

Also run on PostgreSQL from ``tests/test_postgres.py``.
"""
from __future__ import annotations

import hashlib
import inspect
import textwrap

import pytest
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from test_mail_sync import MAILBOX, MINE, ORG, OWNER, make_ms

from qms_os.api import mailbox_routes as MR
from qms_os.evidence.contract import MAIL
from qms_os.mail import facts as FX
from qms_os.mail import fixtures as F
from qms_os.mail import parser as P
from qms_os.models import (
    AgentProfile,
    ComplaintEvidence,
    EvidenceObject,
    MailboxMessage,
    MailboxScope,
    MailProposal,
    MailSyncBatch,
    User,
)
from qms_os.services import mail_proposals as PR
from qms_os.services import mailbox as MB
from qms_os.services.common import NotFound

LISTS = ("messages", "proposals")
OTHER, OTHER_BOX = "pur_head", "pur_head@fixture-org.example"
FROM_MAIL = "/api/v1/complaints/from-mail-proposal"
BODY = "The delivery is late.\r\nThe box is damaged.\r\nA part is missing.\r\n"           # three complaint proposals
NOTHING = {"items": [], "next": None}


class Box:
    """Slice 3's fixture with a way to file many invented mails at once, as a sync would leave them."""

    def __init__(self, ms):
        self.ms, self.n, self.batch = ms, 0, {}
        self.facts = FX.extract(P.parse(self.raw()))
        assert [f.kind for f in self.facts] == ["complaint"] * 3

    def raw(self) -> bytes:
        self.n += 1
        return F._message(F._base(f"<page.{self.n:05d}@{F.CUSTOMER}>", F.BUYER, F.QUALITY, F.DATE_1,
                                  f"Fixture message {self.n:05d}") + F._plain(), BODY.encode())

    def file(self, n: int = 1, *folders: str, cls: str = "internal", proposals: int = 1, mailbox: str = MAILBOX,
             raw: bytes | None = None) -> list[str]:
        """``n`` new mails, each filed in every one of ``folders``; their SHA-256, oldest first."""
        out = []
        with self.ms.session() as s:
            if mailbox not in self.batch:
                scope = s.scalar(select(MailboxScope.id).where(MailboxScope.mailbox_ref == mailbox))
                b = MailSyncBatch(provider_id="sim-mail", scope_id=scope, started_by_id=self.ms.users[OWNER], seen=0,
                                  kind="delta", stored=0, already_present=0, refused=0, conflicts=0, out_of_scope=0)
                s.add(b)
                s.flush()
                self.batch[mailbox] = b.id
            for _ in range(n):
                data = raw or self.raw()
                sha = hashlib.sha256(data).hexdigest()
                if s.get(EvidenceObject, sha) is None:
                    self.ms.store.put(data)
                    s.add(EvidenceObject(sha256=sha, size=len(data), mime=MAIL, owner_id=self.ms.users[OWNER],
                                         classification=cls, synthetic=True))
                    s.flush()
                for folder in folders or ("Inbox",):
                    s.add(MailboxMessage(mailbox_ref=mailbox, folder=folder, sha256=sha))
                    s.flush()                                    # one by one, so the ids follow the order
                for f in self.facts[:proposals]:
                    s.add(MailProposal(mailbox_ref=mailbox, sha256=sha, batch_id=self.batch[mailbox], rules=FX.RULES,
                                       parser=P.PARSER_VERSION, kind=f.kind, span_start=f.start, span_end=f.end,
                                       value=f.value, status="proposed"))
                    s.flush()
                out.append(sha)
            s.commit()
        return out

    def url(self, sid: int, what: str) -> str:
        return f"{MINE}/{sid}/{what}"

    def pages(self, sid: int, what: str, who: str = OWNER) -> list[list[dict]]:
        return self.ms.as_(who).pages(self.url(sid, what))

    def page(self, sid: int, what: str, before=None, who: str = OWNER) -> dict:
        r = self.ms.as_(who).get(self.url(sid, what) + ("" if before is None else f"?before={before}"))
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def mbox(engine, clock, tmp_path, monkeypatch):
    return Box(make_ms(engine, clock, tmp_path, monkeypatch))


def _key(what: str, item: dict):
    return (item["sha256"], item["folder"]) if what == "messages" else item["id"]


def _keys(what: str, pages: list[list[dict]]) -> list:
    return [_key(what, i) for page in pages for i in page]


# ---------- the lists as they were before the pages: read whole and filtered in Python (pull request #108) ----------

def _old_messages(s, reader, scope_id):
    scope = MB.readable_scope(s, reader, scope_id)
    r = MB._reader(s, reader)
    out = []
    for m in s.scalars(select(MailboxMessage).where(MailboxMessage.mailbox_ref == scope.mailbox_ref)
                       .order_by(MailboxMessage.id)):
        obj = s.get(EvidenceObject, m.sha256)
        if obj is not None and obj.mime == MAIL and MB.covers(scope, m.mailbox_ref, m.folder) \
                and MB._within(r.ceiling, obj.classification):
            out.append((m, obj))
    return out


def _old_proposals(s, reader, scope_id):
    scope = MB.readable_scope(s, reader, scope_id)
    readable = {obj.sha256: (m, obj) for m, obj in _old_messages(s, reader, scope_id)}
    return [(p, *readable[p.sha256]) for p in s.scalars(
        select(MailProposal).where(MailProposal.mailbox_ref == scope.mailbox_ref).order_by(MailProposal.id))
        if p.sha256 in readable]


def _old_rows(mbox, s, reader, scope_id, what: str) -> list[dict]:
    """What the old route answered, newest first."""
    if what == "messages":
        rows = [MR.message_row(m, obj, P.parse(mbox.ms.store.read(obj.sha256)))
                for m, obj in _old_messages(s, reader, scope_id)]
    else:
        rows = [{**PR.row(p), "folder": m.folder, "readable": True,
                 "quote": P.parse(mbox.ms.store.read(p.sha256)).text[p.span_start:p.span_end]}
                for p, m, _ in _old_proposals(s, reader, scope_id)]
    return jsonable_encoder(rows[::-1])


# ---------- all pages together ----------

def _mixed_mailbox(mbox) -> None:
    """Mails in and outside the named folders, of all three classes, some in two folders, between another mailbox's."""
    shared, hidden = mbox.raw(), mbox.raw()                        # each in both mailboxes, one of them hidden here
    for i in range(9):
        mbox.file(2, "Inbox", cls="internal", proposals=1 + i % 3)
        mbox.file(1, "Private", cls="internal")
        mbox.file(1, "Sent", cls="confidential", proposals=2)
        mbox.file(1, "Inbox", mailbox=OTHER_BOX)
        mbox.file(1, "Sent", "Private", cls="public", proposals=i % 2)
        mbox.file(1, "Private", "Inbox", cls="internal")
        if i == 4:
            mbox.file(1, "Inbox", raw=shared)
            mbox.file(1, "Inbox", raw=shared, mailbox=OTHER_BOX)
            mbox.file(1, "Private", raw=hidden)
            mbox.file(1, "Inbox", raw=hidden, mailbox=OTHER_BOX)


def _check_everybody(mbox, what: str, folders: list[str] | None) -> None:
    ms = mbox.ms
    ms.activate(OTHER, OTHER_BOX)
    sid = ms.activate(folders=folders)
    _mixed_mailbox(mbox)
    with ms.session() as s:
        expected = _old_rows(mbox, s, s.get(User, ms.users[OWNER]), sid, what)
    assert len(expected) > 40                                    # at least three pages
    pages = mbox.pages(sid, what)
    assert [len(p) for p in pages[:-1]] == [20] * (len(pages) - 1)
    shown = [item for page in pages for item in page]
    assert _keys(what, [shown]) == _keys(what, [expected])       # none missing, none twice, newest first
    assert shown == expected                                     # and every field as before
    missing = ms.as_(OWNER).get(mbox.url(999_999, what))
    assert missing.status_code == 404
    for who in ms.users:
        if who != OWNER:
            for query in ("", "?before=1", f"?before={MB.MAX_ID}"):
                r = ms.as_(who).get(mbox.url(sid, what) + query)
                assert (who, r.status_code, r.content) == (who, 404, missing.content)
    # agents have no route: the same pages from the service, cut as the route cuts them
    old, new = (_old_messages, MB.messages_in_scope) if what == "messages" else (_old_proposals, PR.proposals_in_scope)
    with ms.session() as s:
        sizes = {}
        agent = AgentProfile(label="agent of the owner", person_id=ms.users[OWNER], max_classification="public",
                             enrolled_by_id=ms.users["viewer"])
        s.add(agent)
        for ceiling in ("public", "internal", "confidential"):
            agent.max_classification = ceiling
            s.flush()
            wanted = [tuple(x.id if hasattr(x, "id") else x.sha256 for x in row) for row in old(s, agent, sid)][::-1]
            got, before = [], None
            while True:
                found = new(s, agent, sid, before)
                assert len(found) <= MB.PAGE_SIZE + 1
                got += [tuple(x.id if hasattr(x, "id") else x.sha256 for x in row) for row in found[:MB.PAGE_SIZE]]
                if len(found) <= MB.PAGE_SIZE:
                    break
                before = found[MB.PAGE_SIZE - 1][0].id
            assert got == wanted, ceiling
            sizes[ceiling] = len(got)
        assert 0 < sizes["public"] < sizes["internal"] < sizes["confidential"] == len(expected)
        for who, uid in ms.users.items():
            if who != OWNER:
                agent = AgentProfile(label=f"agent of {who}", person_id=uid, max_classification="confidential",
                                     enrolled_by_id=ms.users["viewer"])
                s.add(agent)
                s.flush()
                with pytest.raises(NotFound, match=MB.NOT_FOUND):
                    new(s, agent, sid)


@pytest.mark.parametrize("folders", [None, ["Inbox", "Sent"]], ids=["whole mailbox", "named folders"])
@pytest.mark.parametrize("what", LISTS)
def test_all_pages_together_are_the_full_list_for_every_person_and_agent(mbox, what, folders):
    _check_everybody(mbox, what, folders)


@pytest.mark.parametrize("n, sizes", [(0, [0]), (1, [1]), (20, [20]), (21, [20, 1]), (41, [20, 20, 1])])
def test_the_pages_have_the_right_sizes(mbox, n, sizes):
    sid = mbox.ms.activate()
    shas = mbox.file(n)
    for what in LISTS:
        pages = mbox.pages(sid, what)                             # it ends where ``next`` is null
        assert [len(p) for p in pages] == sizes, what
        assert [i["sha256"] for p in pages for i in p] == shas[::-1], what


@pytest.mark.parametrize("what", LISTS)
def test_hidden_mail_never_makes_a_page_shorter_and_nothing_hints_at_it(mbox, what):
    sid = mbox.ms.activate(folders=["Inbox"])
    mbox.file(25, "Private")                                      # older than everything shown
    for _ in range(20):
        mbox.file(1, "Inbox")
        mbox.file(2, "Private")                                   # between what is shown, and newer
    page = mbox.page(sid, what)
    assert len(page["items"]) == 20 and {i["folder"] for i in page["items"]} == {"Inbox"}
    assert page["next"] is None                                  # not a word about the 25 older ones
    with mbox.ms.session() as s:
        oldest = min(i for (i,) in s.execute(select(MailboxMessage.id).where(MailboxMessage.folder == "Inbox")))
    assert mbox.page(sid, "messages", oldest) == NOTHING


@pytest.mark.parametrize("what", LISTS)
def test_new_mail_between_two_pages_moves_nothing(mbox, what):
    sid = mbox.ms.activate()
    old = mbox.file(45)
    first = mbox.page(sid, what)
    new = mbox.file(3)
    rest, before = [], first["next"]
    while before is not None:
        page = mbox.page(sid, what, before)
        rest, before = rest + page["items"], page["next"]
    assert [i["sha256"] for i in first["items"] + rest] == old[::-1]
    assert [i["sha256"] for i in mbox.page(sid, what)["items"]][:4] == [*new[::-1], old[-1]]


# ---------- ``before`` ----------

@pytest.mark.parametrize("what", LISTS)
def test_before_is_a_whole_number_the_database_can_hold(mbox, what):
    sid = mbox.ms.activate()
    mbox.file(2)
    owner = mbox.ms.as_(OWNER)
    for bad in ("0", "-1", "", "x", "1.5", "1e3", "null", str(MB.MAX_ID + 1), "9" * 30):
        for scope in (sid, 999_999):                             # the same answer whatever the scope is
            r = owner.get(f"{mbox.url(scope, what)}?before={bad}")
            assert (bad, r.status_code) == (bad, 422)
            assert [e["loc"] for e in r.json()["detail"]] == [["query", "before"]]
    assert mbox.page(sid, what, MB.MAX_ID) == mbox.page(sid, what)
    assert mbox.page(sid, what, 1) == NOTHING


@pytest.mark.parametrize("what", LISTS)
def test_before_from_another_scope_shows_nothing_of_that_scope(mbox, what):
    theirs = mbox.ms.activate(OTHER, OTHER_BOX)
    mine = mbox.ms.activate()
    own = []
    for _ in range(12):
        own += mbox.file(2)
        mbox.file(2, mailbox=OTHER_BOX)
    before = mbox.page(theirs, what, who=OTHER)["next"]
    assert before is not None
    page = mbox.page(mine, what, before)
    shown = [i["sha256"] for i in page["items"]]
    assert shown and shown == own[:len(shown)][::-1]             # only their own older ones, none left out
    r = mbox.ms.as_(OWNER).get(f"{mbox.url(theirs, what)}?before={before}")
    assert (r.status_code, r.json()) == (404, {"detail": MB.NOT_FOUND})


@pytest.mark.parametrize("ending", ["revoked", "withdrawn", "owner inactive"])
@pytest.mark.parametrize("what", LISTS)
def test_a_scope_that_ends_between_two_pages_is_the_404_of_a_missing_one(mbox, what, ending):
    ms = mbox.ms
    sid = ms.activate()
    mbox.file(21)
    before = mbox.page(sid, what)["next"]
    assert len(mbox.page(sid, what, before)["items"]) == 1
    if ending == "revoked":
        assert ms.as_("viewer").post(f"{ORG}/{sid}/revoke").status_code == 200
    elif ending == "withdrawn":
        assert ms.as_(OWNER).post(f"{MINE}/{sid}/opt-out").status_code == 200
    else:
        with ms.session() as s:
            s.get(User, ms.users[OWNER]).active = False
            s.commit()
    r = ms.as_(OWNER).get(f"{mbox.url(sid, what)}?before={before}")
    missing = ms.as_(OWNER).get(f"{mbox.url(999_999, what)}?before={before}")
    assert (r.status_code, r.content) == (404, missing.content)


# ---------- one message in two folders ----------

def test_a_message_in_two_folders_shows_each_proposal_once_with_the_folder_it_was_filed_in_last(mbox):
    sid = mbox.ms.activate()
    [sha] = mbox.file(1, "Inbox", "Archive", proposals=2)
    assert [(p["sha256"], p["folder"]) for p in mbox.page(sid, "proposals")["items"]] == [(sha, "Archive")] * 2
    assert [(m["sha256"], m["folder"]) for m in mbox.page(sid, "messages")["items"]] == \
        [(sha, "Archive"), (sha, "Inbox")]
    assert mbox.ms.as_(OWNER).get(f"{mbox.url(sid, 'messages')}/{sha}").json()["folder"] == "Inbox"      # as before
    assert mbox.ms.as_(OWNER).post(f"{MINE}/{sid}/opt-out").status_code == 200
    inbox = mbox.ms.activate(folders=["Inbox"])
    page = mbox.page(inbox, "proposals")
    assert [(p["sha256"], p["folder"]) for p in page["items"]] == [(sha, "Inbox")] * 2 and page["next"] is None
    # a complaint keeps the same filing as its evidence as before: the last one the scope covers
    pid = page["items"][0]["id"]
    r = mbox.ms.as_(OWNER).post(FROM_MAIL, {"scope_id": inbox, "proposal_id": pid, "summary": "Late (fixture)",
                                           "detail": "Three days late (fixture)."})
    assert r.status_code == 200, r.text
    with mbox.ms.session() as s:
        filed = s.scalar(select(ComplaintEvidence.ref_id).where(ComplaintEvidence.kind == "mail_message"))
        assert s.get(MailboxMessage, filed).folder == "Inbox"


# ---------- what is read ----------

@pytest.fixture
def reads(mbox, monkeypatch):
    """The SHA-256 of every original that is read from the store and parsed, in order."""
    seen, read, parse = [], mbox.ms.store.read, P.parse
    parsed: list[str] = []
    monkeypatch.setattr(mbox.ms.store, "read", lambda sha: seen.append(sha) or read(sha))
    monkeypatch.setattr(P, "parse", lambda data: parsed.append(hashlib.sha256(data).hexdigest()) or parse(data))

    class Reads:
        def take(self) -> list[str]:
            assert seen == parsed
            out = list(seen)
            seen.clear()
            parsed.clear()
            return out
    return Reads()


def test_only_the_mails_of_the_page_are_read(mbox, reads):
    sid = mbox.ms.activate()
    shas = mbox.file(45)
    reads.take()
    for what in LISTS:
        page = mbox.page(sid, what)
        assert reads.take() == shas[:-21:-1], what               # twenty, although 45 are there
        page = mbox.page(sid, what, page["next"])
        assert reads.take() == shas[-21:-41:-1], what
        mbox.page(sid, what, page["next"])
        assert reads.take() == shas[4::-1], what
    [twice] = mbox.file(1, "Inbox", "Archive", proposals=3)
    reads.take()
    for what in LISTS:                                           # one original is read once on a page
        mbox.page(sid, what)
        assert reads.take().count(twice) == 1, what


def test_one_message_or_proposal_is_looked_up_alone(mbox, reads, monkeypatch):
    sid = mbox.ms.activate(folders=["Inbox"])
    shas = mbox.file(25)
    [hidden] = mbox.file(1, "Private")
    with mbox.ms.session() as s:
        pid = {p.sha256: p.id for p in s.scalars(select(MailProposal))}
    reads.take()

    def no_list(*_a, **_k):
        raise AssertionError("the whole list was walked")
    monkeypatch.setattr(MB, "messages_in_scope", no_list)
    monkeypatch.setattr(PR, "proposals_in_scope", no_list)
    owner = mbox.ms.as_(OWNER)
    r = owner.get(f"{mbox.url(sid, 'messages')}/{shas[0]}")
    assert (r.status_code, r.json()["message"]["original_sha256"]) == (200, shas[0])
    assert reads.take() == [shas[0]]
    # what is missing, hidden or no id or hash at all is one 404, also where the database could not hold it
    gone = [owner.get(f"{mbox.url(sid, 'messages')}/{x}")
            for x in ("0" * 64, hidden, shas[0].upper(), shas[0][:-1], "%00", "é")]
    assert {(r.status_code, r.content) for r in gone} == {(404, gone[0].content)}
    at = f"{MINE}/{sid}/proposals"
    gone = [owner.post(f"{at}/{x}/{word}") for x in (999_999, pid[hidden], 0, -1, MB.MAX_ID + 1, 2**70)
            for word in ("accept", "discard")]
    assert {(r.status_code, r.text) for r in gone} == {(404, '{"detail":"proposal not found"}')}
    # deciding reads no mail, and stays final
    assert owner.post(f"{at}/{pid[shas[0]]}/accept").json()["status"] == "accepted"
    assert owner.post(f"{at}/{pid[shas[1]]}/discard").json()["status"] == "discarded"
    assert owner.post(f"{at}/{pid[shas[0]]}/discard").status_code == 422
    assert owner.post(FROM_MAIL, {"scope_id": sid, "proposal_id": pid[shas[2]], "summary": "Late (fixture)",
                                  "detail": "Three days late (fixture)."}).status_code == 200
    assert reads.take() == []


def test_a_mail_that_is_not_readable_stays_in_its_place_on_the_page(mbox):
    sid = mbox.ms.activate()
    shas = mbox.file(10)
    [broken] = mbox.file(1, raw=b"no header, no mail")
    shas += [broken, *mbox.file(12)]
    for what in LISTS:
        rows = mbox.pages(sid, what)
        assert [len(p) for p in rows] == [20, 3]
        assert [(i["sha256"], i["readable"]) for p in rows for i in p] == [(x, x != broken) for x in shas[::-1]]


# ---------- ten seconds ----------

def _slow(monkeypatch, seconds: float) -> None:
    """Every mail takes ``seconds`` to read, on a clock of the test's own."""
    now, parse = [1000.0], P.parse

    def slowly(data):
        now[0] += seconds
        return parse(data)
    monkeypatch.setattr(P, "parse", slowly)
    monkeypatch.setattr(MR, "clock", lambda: now[0])


def _check_ten_seconds(mbox, monkeypatch, seconds, sizes) -> None:
    sid = mbox.ms.activate()
    shas = mbox.file(5)
    with monkeypatch.context() as m:
        _slow(m, seconds)
        for what in LISTS:
            pages = mbox.pages(sid, what)
            assert [len(p) for p in pages] == sizes, what
            assert [i["sha256"] for p in pages for i in p] == shas[::-1], what


@pytest.mark.parametrize("seconds, sizes", [
    (23, [1, 1, 1, 1, 1]),                                       # the slowest mail known (R-167): one, but always one
    (10, [1, 1, 1, 1, 1]),
    (9.9, [2, 2, 1]),
    (4, [3, 2]),                                                 # the last mail ends the list, whatever the time
    (2.5, [4, 1]),
    (2, [5]),                                                    # over ten seconds with nothing left: no next page
    (0.1, [5]),
])
def test_a_page_ends_after_ten_seconds_with_the_mail_just_read(mbox, monkeypatch, seconds, sizes):
    _check_ten_seconds(mbox, monkeypatch, seconds, sizes)


def test_a_page_ended_by_the_clock_keeps_every_proposal_of_the_mail_just_read(mbox, monkeypatch):
    sid = mbox.ms.activate()
    shas = mbox.file(3, proposals=3)
    _slow(monkeypatch, 23)
    assert [[p["sha256"] for p in page] for page in mbox.pages(sid, "proposals")] == [[x] * 3 for x in shas[::-1]]


# ---------- mutations: the rule broken in one place is caught ----------

CAUGHT = (AssertionError, pytest.fail.Exception)


def _mutate(monkeypatch, module, name: str, old: str, new: str) -> None:
    """``module.name`` with one piece of its source replaced; the piece must be there exactly once."""
    source = textwrap.dedent(inspect.getsource(getattr(module, name)))
    assert source.count(old) == 1, (name, old)
    made: dict = {}                                              # it runs in the module, as the original does
    code = compile("from __future__ import annotations\n" + source.replace(old, new), f"<mutated {name}>", "exec")
    exec(code, vars(module), made)
    monkeypatch.setattr(module, name, made[name])


def test_the_mutations_start_from_code_that_passes(mbox, monkeypatch):
    """The way of mutating changes nothing by itself."""
    _mutate(monkeypatch, MB, "covered", "folders is not None", "folders is not None")
    _mutate(monkeypatch, PR, "_found", "limit(limit)", "limit(limit)")
    _check_everybody(mbox, "proposals", ["Inbox", "Sent"])


@pytest.mark.parametrize("what", LISTS)
@pytest.mark.parametrize("module, name, old, new", [
    (MB, "covered", "folders is not None", "False"),
    (MB, "covered", "r.ceiling is not None", "False"),
    (MB, "readable_scope", "scope.user_id != r.person_id", "False"),
    (MB, "covered", "MailboxMessage.mailbox_ref == scope.mailbox_ref, ", ""),
], ids=["no folder filter", "no classification filter", "no owner check", "no mailbox filter"])
def test_mutation_a_missing_part_of_the_rule_is_caught(mbox, monkeypatch, what, module, name, old, new):
    _mutate(monkeypatch, module, name, old, new)
    with pytest.raises(CAUGHT):
        _check_everybody(mbox, what, ["Inbox", "Sent"])


def test_mutation_a_page_cut_before_the_filter_is_caught(mbox, monkeypatch):
    """The newest 21 rows of the mailbox first, the rule afterwards: pages get shorter by what is hidden."""
    kept = MB.covered

    def cut_first(s, reader, scope_id, before=None):
        newest = select(MailboxMessage.id).where(MailboxMessage.id < (before or MB.MAX_ID)) \
            .order_by(MailboxMessage.id.desc()).limit(MB.PAGE_SIZE + 1)
        return [(m, o) for m, o in s.execute(kept(s, reader, scope_id).where(MailboxMessage.id.in_(newest))
                                             .order_by(MailboxMessage.id.desc()))]
    monkeypatch.setattr(MB, "messages_in_scope", cut_first)
    with pytest.raises(AssertionError):
        test_hidden_mail_never_makes_a_page_shorter_and_nothing_hints_at_it(mbox, "messages")


def test_mutation_a_page_of_proposals_cut_before_the_filter_is_caught(mbox, monkeypatch):
    kept = PR._found

    def cut_first(s, reader, scope_id, narrow, limit):
        scope = MB.readable_scope(s, reader, scope_id)
        newest = select(MailProposal.id).where(MailProposal.mailbox_ref == scope.mailbox_ref, narrow) \
            .order_by(MailProposal.id.desc()).limit(limit)
        return kept(s, reader, scope_id, MailProposal.id.in_(newest), limit)
    monkeypatch.setattr(PR, "_found", cut_first)
    with pytest.raises(AssertionError):
        test_hidden_mail_never_makes_a_page_shorter_and_nothing_hints_at_it(mbox, "proposals")


@pytest.mark.parametrize("module, name, old, new", [
    (MB, "messages_in_scope", "MailboxMessage.id < before", "MailboxMessage.id <= before"),
    (PR, "proposals_in_scope", "MailProposal.id < before", "MailProposal.id <= before"),
    (MB, "messages_in_scope", "PAGE_SIZE + 1", "PAGE_SIZE"),
    (PR, "proposals_in_scope", "PAGE_SIZE + 1", "PAGE_SIZE"),
], ids=["messages: the last one again", "proposals: the last one again", "messages: no next", "proposals: no next"])
def test_mutation_a_wrong_edge_of_the_page_is_caught(mbox, monkeypatch, module, name, old, new):
    _mutate(monkeypatch, module, name, old, new)
    with pytest.raises(AssertionError):
        test_the_pages_have_the_right_sizes(mbox, 41, [20, 20, 1])


def test_mutation_the_first_folder_instead_of_the_last_is_caught(mbox, monkeypatch):
    _mutate(monkeypatch, PR, "_found", "order_by(MailboxMessage.id))", "order_by(MailboxMessage.id.desc()))")
    with pytest.raises(AssertionError):
        test_a_message_in_two_folders_shows_each_proposal_once_with_the_folder_it_was_filed_in_last(mbox)


@pytest.mark.parametrize("old, new", [("clock() - started >= READ_SECONDS", "False"), (">=", ">"),
                                      ("bool(items) and ", "")],
                         ids=["no limit", "one mail more", "a page without a mail"])
def test_mutation_the_ten_seconds_not_kept_are_caught(mbox, monkeypatch, old, new):
    _mutate(monkeypatch, MR, "time_is_up", old, new)
    if new == "":                                                # time already up before the first mail
        kept = MR.time_is_up
        monkeypatch.setattr(MR, "time_is_up", lambda started, items: kept(started - 10, items))
    with pytest.raises(AssertionError):
        _check_ten_seconds(mbox, monkeypatch, 10, [1, 1, 1, 1, 1])
