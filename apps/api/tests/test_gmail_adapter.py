"""The Gmail adapter against a local fake, and the approval a sync needs (MVP-4 slice 14b; ADR 0012 (3), (4); R-155,
R-157, R-161). Synthetic messages only, from ``tests/gmail_fake.py`` on 127.0.0.1: no account, no credential, no Google.

Sections: nothing is fetched without an approval in use; the sync itself (first, delta, M1 to M3, deletions); labels and
the folders of a scope; wrong, slow and broken answers; what the adapter can reach and what it lets out."""
from __future__ import annotations

import ast
import base64
import inspect
import json
import logging
import re
import socket
from datetime import timedelta
from pathlib import Path

import pytest
from connection_support import CHIEF, CONFIG, IT, OTHER2, Connections, set_clock, set_up
from gmail_fake import FakeGmail, error
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from test_mail_sync import FORBIDDEN_QMS, MAILBOX, MINE, OWNER, _imports, _sha, make_ms

from qms_os.connectors import gate
from qms_os.connectors import service as CS
from qms_os.mail import fixtures as F
from qms_os.mail import gmail as G
from qms_os.mail import provider as MP
from qms_os.models import (
    AuditEvent,
    EvidenceObject,
    MailboxMessage,
    MailboxScope,
    MailSyncBatch,
    MailSyncCursor,
    MailSyncMessage,
    PlatformPermission,
)
from qms_os.providers.contract import EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError
from qms_os.services import mail_sync as MS

API = Path(__file__).resolve().parents[1]
GMAIL = {"provider": "gmail", "scopes": ["gmail.readonly"], "mailbox": MAILBOX,
         "egress_hosts": ["gmail-api.fixture-mail.example"]}
STATUS = "/api/v1/mail-sync/status"
NAMES = ("inquiry", "reply_quoting", "reply_original_marker", "attachments", "encoded")


class Post:
    """The mail sync of one person's synthetic mailbox in the fake, and the people who approve its connection."""

    def __init__(self, ms, fake: FakeGmail, connections: Connections, now):
        self.ms, self.fake, self.cx, self.now = ms, fake, connections, now
        self.provider = G.GmailProvider(fake.base_url)
        ms.use(self.provider)

    def approve(self, **changes) -> dict:
        v = self.cx.propose(**{**GMAIL, **changes})
        self.cx.done("approve", v)
        r = self.cx.activate(v)
        assert r.status_code == 200, r.text
        return v

    def paged(self, size: int) -> None:
        self.provider = G.GmailProvider(self.fake.base_url, page_size=size)
        self.ms.use(self.provider)

    def deliver(self, *names: str, label: str = "INBOX") -> None:
        for n in names:
            self.fake.deliver(f"m-{n}", F.message(n), label)

    def sync(self, sid: int, status: int = 200) -> dict:
        r = self.ms.sync(sid)
        assert r.status_code == status, r.text
        return r.json()

    def reason(self) -> str:
        return self.ms.events("mail.sync.refused")[-1][1]["reason"]

    def records(self) -> dict[str, tuple[str, str, str | None]]:
        with self.ms.session() as s:
            return {m.provider_message_id: (m.folder, m.outcome, m.reason) for m in s.scalars(select(MailSyncMessage))}

    def calls(self, sid: int, status: int = 200) -> list[str]:
        """What one sync asks the fake, by the kind of call."""
        before = len(self.fake.requests)
        self.sync(sid, status)
        return [p.split("?")[0].split("/")[0] for p in self.fake.paths()[before:]]


@pytest.fixture
def gm(engine, clock, tmp_path, monkeypatch):
    ms = make_ms(engine, clock, tmp_path, monkeypatch)
    now = set_clock(monkeypatch)
    with ms.session() as s:                      # ``set_up`` makes the same person org admin
        s.execute(delete(PlatformPermission))
        s.commit()
    connections = Connections(ms, engine, now)
    connections.write(set_up)
    fake = FakeGmail(MAILBOX)
    yield Post(ms, fake, connections, now)
    fake.close()


@pytest.fixture
def ready(gm):
    """An approved connection in use, two messages in the inbox and an active scope over the whole mailbox."""
    gm.approve()
    gm.deliver("inquiry", "reply_quoting")
    gm.sid = gm.ms.activate()
    return gm


# ---------- nothing is fetched without an approval in use ----------

def _lapse(gm) -> None:
    v = gm.cx.propose(**GMAIL)
    gm.cx.done("approve", v)
    gm.now.at += timedelta(days=9)                                   # approved, never put into use
    assert gm.cx.state(v) == "lapsed"


def _pause(gm) -> None:
    v = gm.approve()
    gm.cx.account(CHIEF, False)
    assert gm.cx.state(v) == "paused"


def _deputys_term_ends(gm) -> None:
    gm.cx.deputise("c", OTHER2, "2026-03-03")
    v = gm.cx.propose(**GMAIL)
    gm.cx.done("approve", v, OTHER2)
    assert gm.cx.activate(v).status_code == 200
    gm.now.at += timedelta(days=2)
    assert gm.cx.state(v) == "paused"                                # nobody has written that down


def _newer(gm) -> None:
    gm.approve()
    gm.cx.done("approve", gm.cx.propose(**GMAIL))                    # approved, not in use yet: the earlier one ended


NOT_IN_USE = {
    "none": lambda gm: None,
    "proposed": lambda gm: gm.cx.propose(**GMAIL),
    "rejected": lambda gm: gm.cx.done("reject", gm.cx.propose(**GMAIL)),
    "approved": lambda gm: gm.cx.done("approve", gm.cx.propose(**GMAIL)),
    "lapsed": _lapse, "paused": _pause, "term over": _deputys_term_ends, "newer": _newer,
    "revoked": lambda gm: gm.cx.revoke(gm.approve()),
}


@pytest.mark.parametrize("how", NOT_IN_USE)
def test_without_an_approval_in_use_nothing_is_even_asked(gm, how):
    gm.deliver("inquiry")
    NOT_IN_USE[how](gm)
    sid = gm.ms.activate()
    before = gm.ms.state()
    body = gm.sync(sid, 503)
    assert "approval" in body["detail"] and "connection_not_in_use" not in json.dumps(body)
    assert gm.reason() == gate.NOT_IN_USE and gm.ms.state() == before
    for path in (STATUS, f"{MINE}/{sid}/sync"):
        status = gm.ms.as_(OWNER).get(path).json()
        assert (status["mail_provider"]["status"], status["state"], status["effects"]) == (
            "not_approved", "degraded", ["sync_refused"])
    assert gm.fake.requests == []


@pytest.mark.parametrize("changes", [
    {"provider": "sim-mail", "scopes": ["mail-read"]}, {"mailbox": "eng_head@fixture-org.example"}])
def test_the_approval_must_name_this_provider_and_this_mailbox(gm, changes):
    gm.deliver("inquiry")
    gm.approve(**changes)
    sid = gm.ms.activate()
    gm.sync(sid, 503)
    assert gm.reason() == gate.DIFFERS and gm.fake.requests == []
    assert gm.ms.as_(OWNER).get(f"{MINE}/{sid}/sync").json()["mail_provider"]["status"] == "not_approved"
    assert gm.fake.requests == []


@pytest.mark.parametrize("field, value", [("mode", "live"), ("scopes", ["gmail.readonly", "gmail.modify"]),
                                          ("provider", "sim-mail")])
def test_the_approval_must_name_this_mode_scope_and_provider_each_by_itself(gm, monkeypatch, field, value):
    """No proposal can say this (below); the check does not rely on it."""
    gm.approve()
    with gm.ms.session() as s:
        v = gate.usable(s, "mail")
        v.config_json = json.dumps(json.loads(v.config_json) | {field: value})
        monkeypatch.setattr(gate, "usable", lambda _s, _c, **_k: v)
        assert gate.refusal(s, gm.provider.spec, MAILBOX) == gate.DIFFERS
        s.rollback()


@pytest.mark.parametrize("provider_id", ["gmail", "sim-mail"])
def test_a_provider_that_calls_itself_simulated_still_needs_an_approval(gm, provider_id):
    """Not possible through the registry (below); the sync does not rely on it."""
    gm.deliver("inquiry")
    gm.provider.spec = ProviderSpec(provider_id, "gmail.readonly", EgressClass.LOCAL, IntegrationMode.SIMULATED)
    sid = gm.ms.activate()
    gm.sync(sid, 503)
    assert gm.reason() == gate.NOT_IN_USE
    assert gm.ms.as_(OWNER).get(STATUS).json()["mail_provider"]["status"] == "not_approved"
    assert gm.fake.requests == []


def test_a_database_error_is_not_taken_for_somebody_changing_the_approval(gm, monkeypatch):
    class Lost(Exception):
        sqlstate = "08006"                                           # the connection to the database failed

    def fails(*_a, **_k):
        raise OperationalError("SELECT", {}, Lost())
    with gm.ms.session() as s:
        monkeypatch.setattr(s, "scalar", fails)
        with pytest.raises(OperationalError):
            gate.refusal(s, gm.provider.spec, MAILBOX, hold=True)
        Lost.sqlstate = "55P03"                                      # somebody else holds the row
        with pytest.raises(CS.Busy):
            gate.refusal(s, gm.provider.spec, MAILBOX, hold=True)


def test_the_approval_does_not_replace_the_owners_scope(gm):
    """Two separate consents: the connection up the line, and the mailbox owner's own opt-in (R-127)."""
    gm.approve()
    gm.deliver("inquiry")
    gm.sync(1, 404)
    sid = gm.ms.activate()
    for who in (IT, CHIEF, "viewer"):                                # proposer, approver, org admin
        assert gm.ms.sync(sid, who).status_code == 404
    assert gm.ms.as_(OWNER).post(f"{MINE}/{sid}/opt-out").status_code == 200
    gm.sync(sid, 404)
    assert gm.fake.requests == []


def test_an_approval_that_ends_before_the_next_page_stops_the_sync_there(ready):
    ready.paged(1)
    listing = ready.provider.full_listing

    def then_paused(mailbox, token):
        page = listing(mailbox, token)
        if token is not None:                                        # while page 2 is on its way
            ready.cx.account(CHIEF, False)
        return page
    ready.provider.full_listing = then_paused
    ready.sync(ready.sid, 503)
    assert ready.reason() == gate.NOT_IN_USE
    assert (ready.ms.count(MailSyncBatch), len(ready.records())) == (1, 1)      # page 1 only; page 2 was not kept
    asked = len(ready.fake.requests)
    ready.sync(ready.sid, 503)
    assert len(ready.fake.requests) == asked


def test_each_page_asks_for_the_approval_before_it_asks_the_provider(ready, monkeypatch):
    ready.paged(1)
    asked: list[object] = []
    refusal, listing = gate.refusal, ready.provider.full_listing
    monkeypatch.setattr(gate, "refusal", lambda *a, **k: (asked.append(k.get("hold", False)), refusal(*a, **k))[1])
    ready.provider.full_listing = lambda *a: (asked.append("page"), listing(*a))[1]
    ready.sync(ready.sid)
    assert asked == [False, False, False, "page", True, False, "page", True]    # start; no cursor; two pages


def test_a_sync_after_a_pause_catches_up_from_where_it_stopped(ready):
    ready.sync(ready.sid)
    ready.cx.account(CHIEF, False)
    ready.deliver("reply_original_marker")
    ready.sync(ready.sid, 503)
    ready.cx.account(CHIEF, True)
    ready.sync(ready.sid, 503)                                       # the right is back, the approval is not
    ready.cx.done("resume", ready.cx.overview()["versions"][0])
    body = ready.sync(ready.sid)
    assert (body["kinds"], body["seen"], body["stored"]) == (["delta"], 1, 1)
    assert ready.fake.fetched() == ["m-reply_quoting", "m-inquiry", "m-reply_original_marker"]


def test_a_sync_after_a_long_pause_lists_the_mailbox_again(ready):
    ready.sync(ready.sid)
    ready.cx.account(CHIEF, False)
    ready.deliver("reply_original_marker")
    ready.fake.forget_history()
    ready.cx.account(CHIEF, True)
    ready.cx.done("resume", ready.cx.overview()["versions"][0])
    body = ready.sync(ready.sid)
    assert (body["kinds"], body["stored"], body["already_present"], body["reconciled"]) == (["full"], 1, 2, True)
    assert len(ready.fake.fetched()) == 3


def test_the_simulated_provider_still_needs_no_connection(gm):
    gm.ms.use(MP.SimulatedMailProvider())
    assert gm.sync(gm.ms.activate())["integration_mode"] == "simulated"
    assert gm.ms.as_(OWNER).get(STATUS).json()["mail_provider"]["status"] == "up"


# ---------- the sync ----------

def test_the_first_sync_lists_the_mailbox_and_the_next_ones_ask_for_changes_only(ready):
    body = ready.sync(ready.sid)
    assert {k: body[k] for k in ("provider_id", "integration_mode", "kinds", "seen", "stored", "more")} == {
        "provider_id": "gmail", "integration_mode": "test", "kinds": ["full"], "seen": 2, "stored": 2, "more": False}
    with ready.ms.session() as s:
        assert {(m.folder, m.sha256) for m in s.scalars(select(MailboxMessage))} == {
            ("INBOX", _sha(F.message(n))) for n in ("inquiry", "reply_quoting")}
    assert [a for a, _ in ready.ms.events("mail.sync.")] == ["mail.sync.reconciled"]     # no cursor had expired
    assert ready.calls(ready.sid) == ["profile", "profile", "history"]                  # health, mailbox, nothing new
    ready.deliver("encoded")
    assert ready.calls(ready.sid) == ["profile", "profile", "history", "labels", "messages", "messages", "labels"]
    status = ready.ms.as_(OWNER).get(f"{MINE}/{ready.sid}/sync").json()
    assert (status["integration_mode"], status["mail_provider"]["status"], status["messages_stored"],
            status["cursor"]) == ("test", "up", 3, "held")


@pytest.mark.parametrize("size", [50, 1])
def test_what_arrives_during_the_first_listing_comes_with_the_next_sync(ready, size):
    """Also what arrives between two pages: the cursor is the history id from before the first one."""
    ready.paged(size)
    listing = ready.provider.full_listing

    def busy(mailbox, token):
        page = listing(mailbox, token)
        if token is None:
            ready.deliver("encoded")
        return page
    ready.provider.full_listing = busy
    assert ready.sync(ready.sid)["stored"] == 2
    assert ready.sync(ready.sid)["stored"] == 1


def test_pages_commit_one_by_one_and_a_broken_off_sync_goes_on_from_the_last_one(ready):
    ready.sync(ready.sid)
    ready.paged(2)
    ready.deliver(*NAMES[2:], "injection", "html_alternative")       # five changes: pages of 2, 2 and 1
    seen: list[str] = []

    def limit(path, query):
        seen.append(path)
        return error(429) if query.get("format") == "raw" and sum(p.startswith("messages") for p in seen) > 6 else None
    ready.fake.answer = limit
    ready.sync(ready.sid, 503)
    assert ready.reason() == "provider_rate_limited" and len(ready.records()) == 4
    ready.fake.answer = lambda path, query: None
    body = ready.sync(ready.sid)
    assert (body["batches"], body["seen"], body["stored"], body["already_present"]) == (2, 3, 3, 0)
    fetched = ready.fake.fetched()
    assert len(ready.records()) == 7 and len(set(fetched)) == 7


def test_more_is_false_when_nothing_is_new(ready):
    """R-169, choice 4, first case; ``more`` is true only at the limit of pages (R-170)."""
    ready.sync(ready.sid)
    body = ready.sync(ready.sid)
    assert (body["seen"], body["batches"], body["more"]) == (0, 0, False)


def test_more_is_false_when_the_page_that_was_announced_holds_nothing(ready):
    """R-169, choice 4, second case: history with a page token, and then nothing after it."""
    ready.sync(ready.sid)
    ready.deliver("encoded")
    asked = []

    def answer(path, query):
        if path != "history":
            return None
        asked.append(query["startHistoryId"])
        body = ready.fake._read(path, query) | ({"nextPageToken": "p9"} if len(asked) == 1 else {})
        return 200, json.dumps(body).encode()
    ready.fake.answer = answer
    body = ready.sync(ready.sid)
    assert len(asked) == 2 and asked[0] != asked[1]
    assert (body["stored"], body["batches"], body["more"]) == (1, 1, False)


def test_more_is_true_when_the_sync_stops_at_its_limit_of_pages(ready, monkeypatch):
    ready.sync(ready.sid)
    ready.paged(1)
    ready.deliver("encoded", "attachments", "reply_original_marker")
    limited = MS.sync
    monkeypatch.setattr(MS, "sync", lambda *a, **k: limited(*a, **{**k, "max_batches": 2}))
    first, second = ready.sync(ready.sid), ready.sync(ready.sid)
    assert [(b["stored"], b["batches"], b["more"]) for b in (first, second)] == [(2, 2, True), (1, 1, False)]


def test_a_page_token_reaches_the_service_exactly_as_it_was_given(ready):
    token, seen = "p0&pageToken=x/+=%?# ~".replace(" ", ""), []

    def answer(path, query):
        if path != "messages":
            return None
        seen.append(query.get("pageToken"))
        return (200, json.dumps({"nextPageToken": token}).encode()) if len(seen) == 1 else (200, b"{}")
    ready.fake.answer = answer
    assert ready.sync(ready.sid)["batches"] == 2 and seen == [None, token]


def test_a_page_with_nothing_to_report_does_not_end_the_listing(ready):
    """Drafts and binned messages are listed too, and never reported: the pages after them still count."""
    ready.paged(1)
    ready.fake.deliver("m-draft", F.message("encoded"), "DRAFT")     # the newest: page 1 of the listing
    ready.deliver("reply_original_marker")
    ready.fake.deliver("m-draft-2", F.message("encoded"), "DRAFT")
    body = ready.sync(ready.sid)
    assert (body["stored"], body["batches"], body["reconciled"], body["more"]) == (3, 5, True, False)
    assert ready.ms.cursor(ready.sid).cursor == f"gh1.{ready.fake.hid}"


def test_a_listing_without_an_end_stops_after_the_page_limit(ready):
    ready.fake.answer = lambda path, query: (200, b'{"nextPageToken": "p1"}') if path == "messages" else None
    body = ready.sync(ready.sid)
    assert (body["batches"], body["more"], body["reconciled"]) == (100, True, False)
    assert ready.ms.cursor(ready.sid) is None or ready.ms.cursor(ready.sid).cursor is None


def test_m1_a_message_reported_many_times_is_fetched_and_recorded_once(ready):
    ready.paged(2)
    ready.sync(ready.sid)
    ready.deliver("encoded")
    for _ in range(3):
        ready.fake.add("m-encoded", "STARRED")                       # more history about the same message
        ready.fake.remove("m-encoded", "STARRED")
    body = ready.sync(ready.sid)
    assert (body["stored"], body["seen"] - body["already_present"]) == (1, 1)
    assert ready.fake.fetched().count("m-encoded") == 1


def test_m2_an_old_cursor_stores_nothing_twice(ready):
    ready.sync(ready.sid)
    old = ready.ms.cursor(ready.sid).cursor
    ready.deliver("encoded")
    ready.sync(ready.sid)
    with ready.ms.session() as s:
        s.scalar(select(MailSyncCursor)).cursor = old
        s.commit()
    body = ready.sync(ready.sid)
    assert (body["stored"], body["already_present"]) == (0, 1) and len(ready.fake.fetched()) == 3


@pytest.mark.parametrize("cursor", ["gh1.1", "fxc1.1.3", "gh1.0", "gh1.99999999999999999999999"])
def test_m3_a_history_id_that_is_too_old_or_no_id_at_all_gives_a_full_sync(ready, cursor):
    ready.sync(ready.sid)
    ready.deliver("encoded")
    with ready.ms.session() as s:
        s.scalar(select(MailSyncCursor)).cursor = cursor
        s.commit()
    body = ready.sync(ready.sid)
    assert (body["kinds"], body["stored"], body["already_present"]) == (["full"], 1, 2)
    assert [a for a, _ in ready.ms.events("mail.sync.")][1:] == ["mail.sync.cursor_expired", "mail.sync.reconciled"]
    assert ready.ms.cursor(ready.sid).cursor == f"gh1.{ready.fake.hid}"


def test_deleted_messages_are_not_fetched_and_what_was_stored_stays(ready):
    ready.sync(ready.sid)
    before = ready.records()
    ready.deliver("encoded", "injection")
    ready.fake.delete("m-encoded")                                   # gone before anybody asked for it
    ready.fake.delete("m-inquiry")                                   # stored already
    ready.fake.add("m-injection", "TRASH")
    body = ready.sync(ready.sid)
    assert (body["seen"], body["stored"]) == (0, 0) and ready.records() == before
    assert ready.ms.count(EvidenceObject) == 2 and len(ready.fake.fetched()) == 2


@pytest.mark.parametrize("label", ["TRASH", "SPAM", "DRAFT", "CHAT"])
def test_a_change_to_a_message_in_the_bin_in_spam_a_draft_or_a_chat_is_never_reported(ready, label):
    ready.sync(ready.sid)
    ready.fake.deliver("m-1", F.message("encoded"), "INBOX", label)
    body = ready.sync(ready.sid)
    assert (body["seen"], body["out_of_scope"]) == (0, 0) and "m-1" not in ready.records()
    assert len(ready.fake.fetched()) == 2


def test_only_a_message_of_the_page_just_listed_can_be_fetched(ready):
    mail = ready.provider
    with pytest.raises(MP.MessageUnavailable):
        mail.fetch(MAILBOX, "m-inquiry", "1")
    assert ready.fake.requests == []
    assert "m-inquiry" in [c.message_id for c in mail.full_listing(MAILBOX, None).changes]
    assert mail.fetch(MAILBOX, "m-inquiry", "1") == F.message("inquiry")
    with pytest.raises(MP.MessageUnavailable):
        mail.fetch(MAILBOX, "m-inquiry", "2")
    mail.changes(MAILBOX, f"gh1.{ready.fake.hid}")                   # another page, without it
    with pytest.raises(MP.MessageUnavailable):
        mail.fetch(MAILBOX, "m-inquiry", "1")
    assert len(ready.fake.fetched()) == 1


def _at_the_listing(gm, then) -> None:
    """``then`` happens once, after a message was listed and before its text is asked for."""
    def answer(path, query):
        if query.get("format") == "raw":
            gm.fake.answer = lambda path, query: None
            then()
        return None
    gm.fake.answer = answer


@pytest.mark.parametrize("then", [
    lambda f: f.delete("m-reply_quoting"), lambda f: f.add("m-reply_quoting", "TRASH"),
    lambda f: f.add("m-reply_quoting", "Private")])
def test_a_message_that_goes_away_or_moves_while_it_is_fetched_is_not_kept(ready, then):
    _at_the_listing(ready, lambda: then(ready.fake))
    ready.sync(ready.sid, 502)
    assert ready.reason() == "message_unavailable" and ready.records() == {}
    ready.sync(ready.sid)                                            # the next sync sees it as it is now
    assert ready.records()["m-inquiry"][1] == "stored"
    assert ready.records().get("m-reply_quoting", ("Private",))[0] == "Private"


# ---------- labels and the folders of a scope (R-142) ----------

@pytest.mark.parametrize("labels, folders, filed", [
    (("INBOX",), ["INBOX"], "INBOX"),
    (("INBOX", "UNREAD", "STARRED", "IMPORTANT", "CATEGORY_UPDATES"), ["INBOX"], "INBOX"),       # marks, not places
    (("SENT",), ["INBOX"], None),
    (("INBOX", "SENT"), ["INBOX"], None),                            # in two places: both must be covered
    (("INBOX", "SENT"), ["INBOX", "SENT"], "INBOX"),
    (("INBOX", "Complaints"), ["INBOX"], None),
    (("INBOX", "Complaints"), ["Complaints"], None),
    (("INBOX", "Complaints"), ["Complaints", "INBOX"], "Complaints"),
    (("Complaints",), ["Complaints"], "Complaints"),
    (("Complaints",), ["complaints"], None),                         # an exact name
    (("Complaints/2026",), ["Complaints"], None),                    # a label below another is a place of its own
    (("Complaints", "Private"), ["Complaints"], None),
    (("Complaints", "Private"), None, "Complaints"),
    ((), ["INBOX"], None),
    ((), None, "(no label)"),
    ((), ["(no label)"], "(no label)"),
    (("INBOX", "x" * 101), ["INBOX"], None),                         # a label no scope can name
    (("x" * 101,), None, "(label without a usable name)"),
    (("inbox ",), None, "(label without a usable name)"),
    (("Trash",), ["Trash"], None),                                   # a name the adapter uses itself
    (("INBOX", "Inbox"), ["INBOX"], None),
    (("INBOX", "TRASH"), None, None), (("INBOX", "SPAM"), None, None), (("DRAFT",), None, None),
    (("CHAT",), None, None), (("TRASH",), ["TRASH"], None),
])
def test_a_scope_must_cover_every_place_a_message_is_in(gm, labels, folders, filed):
    gm.approve()
    gm.fake.deliver("m-1", F.message("inquiry"), *labels)
    body = gm.sync(gm.ms.activate(folders=folders))
    assert gm.records() == ({"m-1": (filed, "stored", None)} if filed else {})
    never = {"TRASH", "SPAM", "DRAFT", "CHAT"} & set(labels)
    assert (body["seen"], body["out_of_scope"]) == ((0, 0) if never else (1, 0 if filed else 1))
    assert gm.fake.fetched() == (["m-1"] if filed else [])


def test_a_label_the_list_of_labels_does_not_name_is_a_place_nobody_covers(gm):
    gm.approve()
    gm.deliver("inquiry")
    gm.fake.messages["m-inquiry"]["labels"].append("Label_77")
    assert gm.sync(gm.ms.activate(folders=["INBOX"]))["out_of_scope"] == 1 and gm.fake.fetched() == []


def test_a_label_change_is_no_new_revision_and_moves_nothing(ready):
    ready.sync(ready.sid)
    before = ready.records()
    ready.fake.add("m-inquiry", "STARRED")
    assert ready.sync(ready.sid)["already_present"] == 1
    ready.fake.add("m-inquiry", "Complaints")
    body = ready.sync(ready.sid)
    assert (body["conflicts"], body["stored"]) == (1, 0) and ready.records() == before
    assert ready.ms.events("mail.sync.conflict")[-1][1]["reason"] == "folder_differs"
    assert len(ready.fake.fetched()) == 2 and {r for *_, r in ready.ms.keys()} == {"1"}


def test_a_label_change_can_bring_an_unread_message_into_the_scope(gm):
    gm.approve()
    gm.fake.deliver("m-1", F.message("inquiry"), "INBOX", "Private")
    sid = gm.ms.activate(folders=["INBOX", "Complaints"])
    assert gm.sync(sid)["out_of_scope"] == 1 and gm.fake.fetched() == []
    gm.fake.remove("m-1", "Private")
    assert gm.sync(sid)["stored"] == 1
    gm.fake.add("m-1", "Private")                                    # out again: nothing more is fetched, nothing moves
    assert gm.sync(sid)["out_of_scope"] == 1 and gm.records() == {"m-1": ("INBOX", "stored", None)}


def test_a_renamed_label_counts_with_its_new_name(gm):
    gm.approve()
    gm.fake.deliver("m-1", F.message("inquiry"), "Complaints")
    gm.fake.names[gm.fake.label("Complaints")] = "Private"
    assert gm.sync(gm.ms.activate(folders=["Complaints"]))["out_of_scope"] == 1 and gm.fake.fetched() == []


# ---------- limits, outages, wrong and broken answers ----------

ANSWERS = {
    "too many requests": (error(429), 503, "provider_rate_limited"),
    "a limit as 403": (error(403, "userRateLimitExceeded"), 503, "provider_rate_limited"),
    "a daily limit": (error(403, "dailyLimitExceeded"), 503, "provider_rate_limited"),
    "forbidden": (error(403, "insufficientPermissions"), 503, "provider_denied"),
    "forbidden without a reason": ((403, b"[]"), 503, "provider_denied"),
    "not signed in": (error(401), 503, "provider_denied"),
    "server error": (error(500), 503, "provider_unavailable"),
    "bad request": (error(400), 502, "provider_malformed"),
    "redirect": ((302, b"{}"), 502, "provider_malformed"),
    "not JSON": ((200, b"<html>"), 502, "provider_malformed"),
    "a list": ((200, b"[]"), 502, "provider_malformed"),
    "too deep": ((200, b"[" * 200_000), 502, "provider_malformed"),
}


@pytest.mark.parametrize("where, what", [
    *((w, a) for w in ("history", "raw") for a in ANSWERS),
    *((w, a) for w in ("profile", "labels", "messages/m-encoded") for a in ("too many requests", "not JSON"))])
def test_a_wrong_answer_anywhere_stops_the_sync_once_and_keeps_what_was_committed(ready, what, where):
    ready.sync(ready.sid)
    ready.deliver("encoded")
    before, asked = ready.ms.state(), []
    reply, status, reason = ANSWERS[what]

    def answer(path, query):
        raw = query.get("format") == "raw"
        if (path == where and not raw) or (where == "raw" and raw):
            asked.append(path)
            return None if where == "profile" and len(asked) == 1 else reply          # the first one asks for health
        return None
    ready.fake.answer = answer
    ready.sync(ready.sid, status)
    assert ready.reason() == reason and ready.ms.state() == before
    assert len(asked) == (2 if where == "profile" else 1)            # nothing is retried
    ready.fake.answer = lambda path, query: None
    assert ready.sync(ready.sid)["stored"] == 1


@pytest.mark.parametrize("status", [201, 204, 301, 302, 307])
def test_only_http_200_is_an_answer_even_when_the_rest_looks_right(ready, status):
    ready.fake.answer = lambda path, query: (status, json.dumps(ready.fake._read(path, query)).encode())
    with pytest.raises(MP.ProviderMalformed):
        ready.provider.changes(MAILBOX, "gh1.100")
    assert ready.fake.paths() == ["profile"]                         # and it is not followed


def test_an_outage_is_shown_and_a_dropped_connection_is_an_outage(ready):
    ready.fake.answer = lambda path, query: error(503)
    ready.sync(ready.sid, 503)
    assert ready.reason() == "provider_unavailable"
    assert ready.ms.as_(OWNER).get(STATUS).json()["mail_provider"]["status"] == "down"
    ready.fake.answer = lambda path, query: None
    ready.sync(ready.sid)
    ready.fake.close()                                               # nobody listens any more
    assert ready.provider.health() is False
    with pytest.raises(MP.ProviderUnavailable):
        ready.provider.changes(MAILBOX, "gh1.1")


def _with(name: str, value, **more):
    """The usual answer with one field changed (``None``: left out), and ``more`` that has to fit it."""
    def change(gm, path, query):
        body = gm.fake._read(path, query)
        body = {k: v for k, v in body.items() if k != name} if value is None else body | {name: value} | more
        return 200, json.dumps(body).encode()
    return change


@pytest.mark.parametrize("where, change", [
    ("profile", _with("historyId", None)), ("profile", _with("historyId", 5)),
    ("history", _with("history", {})), ("history", _with("history", [7])),
    ("history", _with("history", [{"id": "1"}])),                    # not after the one asked for
    ("history", _with("history", [{"id": "999", "messagesAdded": [{"message": {"id": "../profile"}}]}],
                      historyId="999")),
    ("history", _with("history", [{"id": "999", "messagesAdded": [{}]}], historyId="999")),
    ("history", _with("historyId", None)), ("history", _with("historyId", "1")),
    ("history", _with("nextPageToken", 7)),
    ("labels", _with("labels", ["INBOX"])), ("labels", _with("labels", [{"name": "x"}])),
    ("messages/m-encoded", _with("id", "m-other")), ("messages/m-encoded", _with("labelIds", "INBOX")),
    ("messages/m-encoded", _with("labelIds", [1])),
])
def test_an_answer_of_the_wrong_shape_keeps_nothing(ready, where, change):
    ready.sync(ready.sid)
    ready.deliver("encoded")
    before = ready.ms.state()
    count = {"profile": 0}

    def answer(path, query):
        count["profile"] += path == "profile"
        mine = path == where and query.get("format") != "raw" and (path != "profile" or count["profile"] == 2)
        return change(ready, path, query) if mine else None
    ready.fake.answer = answer
    ready.sync(ready.sid, 502)
    assert ready.reason() == "provider_malformed" and ready.ms.state() == before


def test_another_message_in_place_of_the_one_asked_for_is_not_stored(ready):
    ready.fake.answer = lambda path, query: (200, json.dumps(ready.fake._read("messages/m-inquiry", query)).encode()) \
        if query.get("format") == "raw" else None
    ready.sync(ready.sid, 502)
    assert ready.reason() == "provider_malformed" and ready.records() == {}


@pytest.mark.parametrize("empty, status", [(3, 200), (99, 502)])
def test_empty_pages_of_history_are_passed_over_but_not_for_ever(ready, empty, status):
    ready.sync(ready.sid)
    ready.deliver("encoded")
    asked = []

    def answer(path, query):
        if path != "history":
            return None
        asked.append(query.pop("pageToken", None))
        return (200, b'{"nextPageToken": "p0", "historyId": "101"}') if len(asked) <= empty else None
    ready.fake.answer = answer
    ready.sync(ready.sid, status)
    assert len(asked) == (4 if status == 200 else G.MAX_EMPTY_PAGES)
    assert ("m-encoded" in ready.records()) is (status == 200)


def _raw(value) -> dict:
    return {"raw": value} if value is not None else {}


@pytest.mark.parametrize("raw, reason", [
    (None, "undecodable_original"), (7, "undecodable_original"), ("", "undecodable_original"),
    ("%%%", "undecodable_original"), ("AAAAA", "undecodable_original"),
    ("%%%%" + base64.urlsafe_b64encode(F.message("inquiry")).decode(), "undecodable_original"),
    ("A" * (2 * G.MAX_RAW_BYTES), "too_large"),
    (base64.urlsafe_b64encode(b"x\r\n" * 400_000).decode(), "too_large"),              # the parser's own limit
    (base64.urlsafe_b64encode(F.message("inquiry") + b"\0").decode(), "nul_byte"),
    (base64.urlsafe_b64encode(F.message("inquiry").replace(b".example", b".test")).decode(), "not_synthetic"),
    (base64.urlsafe_b64encode(b"no header at all").decode(), None),
], ids=["none", "number", "empty", "no base64", "cut off", "stray character",
        "over the answer's limit", "over the parser's limit", "nul",
        "real domain", "no header"])
def test_a_broken_message_is_recorded_once_and_the_others_still_come(ready, raw, reason):
    ready.deliver("encoded")

    def answer(path, query):
        if path != "messages/m-reply_quoting" or query.get("format") != "raw":
            return None
        return 200, json.dumps({"id": "m-reply_quoting", "labelIds": ["INBOX"], **_raw(raw)}).encode()
    ready.fake.answer = answer
    body = ready.sync(ready.sid)
    assert (body["stored"], body["refused"]) == (2, 1) and ready.ms.count(EvidenceObject) == 2
    folder, outcome, why = ready.records()["m-reply_quoting"]
    assert (folder, outcome) == ("INBOX", "refused") and (why == reason if reason else why)
    ready.fake.add("m-reply_quoting", "UNREAD")
    assert ready.sync(ready.sid)["already_present"] == 1 and len(ready.fake.fetched()) == 3


def test_base64_without_padding_is_read_too(ready):
    raw = F.message("reply_quoting")
    ready.fake.answer = lambda path, query: (200, json.dumps({
        "id": "m-reply_quoting", "labelIds": ["INBOX"],
        "raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")}).encode()) \
        if path.endswith("reply_quoting") and query["format"] == "raw" else None
    ready.sync(ready.sid)
    with ready.ms.session() as s:
        assert s.get(EvidenceObject, _sha(raw)) is not None


@pytest.mark.parametrize("address", ["eng_head@fixture-org.example", "", None])
def test_a_service_that_answers_for_another_mailbox_is_refused_before_anything_is_listed(ready, address):
    ready.fake.address = address
    assert ready.calls(ready.sid, 502) == ["profile", "profile"]
    assert ready.reason() == "provider_other_mailbox" and ready.records() == {}


def test_the_mailbox_is_checked_again_for_every_page(ready):
    ready.paged(1)
    listing = ready.provider.full_listing

    def swapped(mailbox, token):
        ready.fake.address = MAILBOX if token is None else "eng_head@fixture-org.example"
        return listing(mailbox, token)
    ready.provider.full_listing = swapped
    ready.sync(ready.sid, 502)
    assert ready.reason() == "provider_other_mailbox" and len(ready.records()) == 1


# ---------- what the adapter reaches, and what it lets out ----------

@pytest.mark.parametrize("url", [
    "https://127.0.0.1:1", "http://localhost:1", "http://127.0.0.1", "http://127.0.0.1:0", "http://127.0.0.1:70000",
    "http://127.0.0.2:1", "http://[::1]:1", "http://gmail.googleapis.com:80", "http://127.0.0.1:1@mail.example:80",
    "http://127.0.0.1:1/x", "http://127.0.0.1:1?x", "http://mail.example:1", "", None])
def test_the_adapter_takes_the_local_address_only(url):
    with pytest.raises(G.NotLoopback):
        G.GmailProvider(url)


def test_every_connection_is_checked_to_be_local_before_anything_is_sent(ready, monkeypatch):
    peers: list[object] = []
    check = G.check_peer
    monkeypatch.setattr(G, "check_peer", lambda sock: (peers.append(sock.getpeername()), check(sock))[1])
    ready.sync(ready.sid)
    assert len(peers) == len(ready.fake.requests) and set(peers) == {("127.0.0.1", ready.fake.port)}
    asked = len(ready.fake.requests)

    class Elsewhere:
        def getpeername(self):
            return ("192.0.2.1", 80)
    with pytest.raises(G.NotLoopback):
        check(Elsewhere())                                           # type: ignore[arg-type]
    monkeypatch.setattr(socket.socket, "getpeername", lambda _s: ("192.0.2.1", 80))
    with pytest.raises(G.NotLoopback):
        ready.provider.changes(MAILBOX, "gh1.1")
    assert len(ready.fake.requests) == asked


def test_only_the_five_reads_are_sent_without_a_credential_or_a_word_about_the_caller(ready, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:1")
    monkeypatch.setenv("http_proxy", "http://proxy.example:1")
    ready.paged(1)
    ready.sync(ready.sid)
    ready.deliver("encoded")
    ready.sync(ready.sid)
    allowed = re.compile(r"/gmail/v1/users/me/(profile|labels|history\?[^ ]*|messages\?[^ ]*"
                         r"|messages/[\w-]+\?format=(minimal|raw))")
    for method, target, headers in ready.fake.requests:
        assert method == "GET" and allowed.fullmatch(target), target
        assert set(headers) == {"Host", "Accept-Encoding", "Accept"}
    source = inspect.getsource(G)
    assert re.findall(r'conn\.request\(("[A-Z]+")', source) == ['"GET"'] and source.count(".request(") == 1
    names = _imports(API / "qms_os" / "mail" / "gmail.py", "qms_os.mail.gmail")
    assert not [n for n in names if n.split(".")[0] in {"os", "subprocess", "ssl", "httpx", "requests", "keyring",
                                                        "smtplib", "imaplib", "poplib", "urllib"}]
    assert not [n for n in names if any(n == f or n.startswith(f + ".") for f in FORBIDDEN_QMS)]


def test_no_text_of_a_message_or_an_error_gets_into_an_answer_a_log_or_the_audit_trail(ready, caplog):
    with caplog.at_level(logging.DEBUG):
        texts = [ready.ms.sync(ready.sid).text]
        ready.deliver("encoded")
        ready.fake.answer = lambda path, query: error(403, "secret-reason") if path == "history" else None
        texts += [ready.ms.sync(ready.sid).text, ready.ms.as_(OWNER).get(f"{MINE}/{ready.sid}/sync").text,
                  ready.ms.as_(OWNER).get(STATUS).text]
    with ready.ms.session() as s:
        texts.append(json.dumps([[e.action, e.detail] for e in s.scalars(select(AuditEvent))]))
    # the test client's own lines name the addresses the test asks for, never an answer
    for text in (*texts, caplog.text):
        for leak in ("synthetic error text", "secret-reason", "synthetic snippet", "FX-1001", "buyer.a@", "gh1."):
            assert leak not in text, leak


def test_the_registry_takes_the_gmail_adapter_in_mode_test_only_and_nothing_offers_it_by_itself(gm):
    assert MP.MailProviderRegistry([gm.provider]).provider() is gm.provider
    for spec in (ProviderSpec("gmail", "gmail.readonly", EgressClass.LOCAL, IntegrationMode.LIVE),
                 ProviderSpec("gmail", "gmail.readonly", EgressClass.THIRD_PARTY_CLOUD, IntegrationMode.TEST),
                 ProviderSpec("gmail", "gmail.modify", EgressClass.LOCAL, IntegrationMode.TEST),
                 ProviderSpec("gmail", "gmail.readonly", EgressClass.LOCAL, IntegrationMode.SIMULATED),
                 ProviderSpec("sim-mail", "gmail.readonly", EgressClass.LOCAL, IntegrationMode.SIMULATED)):
        p = G.GmailProvider(gm.fake.base_url)
        p.spec = spec
        with pytest.raises(ProviderConfigError, match="only the simulated"):
            MP.MailProviderRegistry([p])
    package = API / "qms_os"
    users = {p.relative_to(package).as_posix() for p in package.rglob("*.py")
             if any(n.startswith("qms_os.mail.gmail") for n in _imports(
                 p, "qms_os." + ".".join(p.relative_to(package).with_suffix("").parts)))}
    # since slice 14c the adapter in mode ``live`` shares the five reads, and the modules around it use that one (R-170,
    # R-171). The one of this file, in mode ``test``, is made by nobody
    assert users == {"mail/gmail_live.py", "mail/google_access.py", "mail/google_sign_in.py", "mail/live.py",
                     "mail/live_access.py"}
    for p in package.rglob("*.py"):
        assert "GmailProvider(" not in p.read_text(encoding="utf-8").replace("class GmailProvider(", ""), p


@pytest.mark.parametrize("changes", [
    {"scopes": ["mail-read"]}, {"scopes": ["gmail.modify"]}, {"scopes": ["gmail.readonly", "gmail.metadata"]},
    {"scopes": ["https://mail.google.com/"]}, {"scopes": []}, {"mode": "live"}, {"provider": "Gmail"},
    {"provider": ["gmail"]}, {"mailbox": "someone@gmail.com"}, {"egress_hosts": ["gmail.googleapis.com"]}])
def test_a_proposal_names_gmail_with_its_read_only_scope_and_synthetic_addresses_only(gm, changes):
    assert gm.cx.try_propose(**{**GMAIL, **changes}).status_code == 422
    assert gm.cx.try_propose(**{**CONFIG, "scopes": ["gmail.readonly"]}).status_code == 422       # not for sim-mail
    assert gm.cx.rows() == []
    seen = gm.cx.propose(**GMAIL)["configuration"]
    assert (seen["provider"], seen["scopes"]) == ("gmail", ["gmail.readonly"])
    assert gm.cx.waiting()["decide"][0]["configuration"] == seen


def test_the_sync_can_ask_for_an_approval_but_can_give_none():
    names = _imports(API / "qms_os" / "services" / "mail_sync.py", "qms_os.services.mail_sync")
    assert {n for n in names if n.startswith("qms_os.connectors")} == {"qms_os.connectors", "qms_os.connectors.gate"}
    tree = ast.parse((API / "qms_os" / "connectors" / "gate.py").read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 1 for a in n.names}
    # names of connectors and questions (R-168); ``approved`` and ``versions`` are for the key of a mailbox (R-171)
    assert imported == {"LIVE", "MAIL", "MODEL", "approved", "usable", "versions"}
    assert MS.gate is gate


def test_a_mail_that_asks_for_an_approval_changes_nothing_about_the_connection(ready):
    ready.sync(ready.sid)
    before = ready.cx.tables()
    ready.deliver("injection")
    ready.sync(ready.sid)
    assert ready.records()["m-injection"][1] == "stored" and ready.cx.tables() == before
    with ready.ms.session() as s:
        assert len(list(s.scalars(select(MailboxScope)))) == 1
