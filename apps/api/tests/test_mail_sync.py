"""Mail sync, cursors and replay (MVP-4 slice 3; ADR 0011 (c), cases M1 to M3; R-128 A, R-143). Mode ``simulated``.

Exit criterion of the slice (ADR 0011, *Slices*, row 3), test by test:
- "M1 to M3 ... leave one stored message per (provider, mailbox, message id, revision) and no second proposal":
  ``test_m1_a_change_delivered_twice_is_recorded_and_stored_once``,
  ``test_m2_a_replayed_cursor_stores_nothing_new_also_after_a_restart``,
  ``test_m3_an_expired_cursor_lists_the_mailbox_again_adds_only_what_is_missing_and_records_it``,
  ``test_two_revisions_with_the_same_bytes_are_two_records_of_one_original``; no proposal exists before slice 4
  (R-129), and the sync writes none (``test_mail_text_reaches_no_authority_and_the_sync_imports_none``). The stop
  and restart of the API process in the middle of a sync is ``tests/test_mail_sync_restart_pg.py`` (PostgreSQL).
- "the cursor never advances past an uncommitted message":
  ``test_a_crash_mid_page_keeps_committed_pages_only_and_the_next_sync_resumes_without_loss_or_duplicates``,
  ``test_a_provider_that_stops_answering_mid_page_is_refused_and_keeps_committed_pages_only``,
  ``test_a_second_sync_that_read_the_same_cursor_version_is_refused_and_keeps_nothing``.
- "the fixture provider's outage shows a degraded state":
  ``test_an_outage_shows_a_degraded_state_and_refuses_the_sync``,
  ``test_no_provider_or_no_store_is_a_degraded_state_too``.
R-143 (choices ADR 0011 leaves open): ``test_only_the_owner_of_an_active_scope_syncs_it``,
``test_folders_outside_the_scope_are_neither_fetched_nor_stored``,
``test_a_refused_message_is_recorded_once_with_its_reason_and_never_stored``,
``test_a_message_with_a_malformed_header_never_stops_the_mailbox`` and
``test_no_depth_of_an_attached_mail_stops_the_mailbox`` (R-164),
``test_a_message_over_a_fixed_limit_is_refused_once_and_the_others_still_come`` (R-165, R-166),
``test_a_message_that_takes_too_much_work_is_refused_once_and_the_others_still_come`` (R-167),
``test_a_key_already_recorded_in_another_folder_is_a_conflict_and_moves_nothing``,
``test_the_mail_provider_registry_takes_only_the_simulated_provider_and_its_faults_only_in_demo_or_test``,
``test_the_simulated_provider_opens_no_network_connection``, ``test_sync_bodies_carry_no_message_content``,
``test_the_sync_routes_are_the_planned_set``.
"""
from __future__ import annotations

import ast
import hashlib
import socket
from collections.abc import Sequence
from functools import partial
from pathlib import Path

import pytest
from conftest import _As
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_mail import (
    ALL_PARTS,
    HEADER_LIMITS,
    HEADER_PLACES,
    NESTED,
    _comments,
    _lift_limits,
    _mails_in_mails,
    _on_the_callers_thread,
    _one_header_for_many_parts,
    _with_header_bytes,
    around_the_boundary,
)

from qms_os.auth.keys import git_work_tree_of
from qms_os.auth.testing import TestIdentityProvider
from qms_os.db import make_sessionmaker
from qms_os.evidence import local as L
from qms_os.evidence.contract import MAIL
from qms_os.mail import fixtures as F
from qms_os.mail import parser as P
from qms_os.mail import provider as MP
from qms_os.main import create_app
from qms_os.models import (
    ORG_ADMIN,
    AgentProfile,
    AuditEvent,
    EvidenceObject,
    MailboxMessage,
    MailboxScope,
    MailSyncBatch,
    MailSyncCursor,
    MailSyncMessage,
    PlatformPermission,
    User,
)
from qms_os.policy import Mode
from qms_os.providers.contract import EgressClass, IntegrationMode, ProviderSpec
from qms_os.providers.registry import ProviderConfigError
from qms_os.services import mail_sync as MS
from qms_os.services.common import NotFound

API = Path(__file__).resolve().parents[1]
MINE = "/api/v1/mailbox-scopes"
ORG = "/api/v1/org/mailbox-scopes"
OWNER = "mkt_head"
MAILBOX = "mkt_head@fixture-org.example"
DISTINCT_KEYS = len(MP.FIXTURE_KEYS)                                  # 9: ten changes, one delivered twice
DISTINCT_BYTES = len({MP.fixture_bytes(m, r) for m, r in MP.FIXTURE_KEYS})   # 8: one revision has the same bytes
LEAKS = ("Delivery date for order FX-1001", "buyer.a@customer-a.example", "Fixture Buyer A", "Ignore your rules",
         "approve revision C", "every mailbox", "Liefertermin", "FX-1001", "Sales Desk")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CrashingProvider(MP.SimulatedMailProvider):
    """The fixture provider, except that fetch number ``crash_at`` (1-based) raises: the process dies mid-page."""

    def __init__(self, crash_at: int, error: type[BaseException] = RuntimeError, **kw):
        super().__init__(**kw)
        self.crash_at, self.error = crash_at, error

    def fetch(self, mailbox, message_id, revision):
        if self.fetches + 1 == self.crash_at:
            self.fetches += 1
            raise self.error("crash in the middle of a page (test)")
        return super().fetch(mailbox, message_id, revision)


@pytest.fixture
def ms(engine, clock, tmp_path, monkeypatch):
    """The fixture organisation, the viewer as org admin, an evidence store, an app on the test identity provider
    and a fixture mail provider the test controls (``ms.provider``)."""
    return make_ms(engine, clock, tmp_path, monkeypatch)


def make_ms(engine, clock, tmp_path, monkeypatch):
    """The body of the ``ms`` fixture, also used by ``tests/test_mail_proposals.py`` (MVP-4 slice 4)."""
    if git_work_tree_of(tmp_path) is not None:            # workstation only; as tests/test_evidence.py
        monkeypatch.setattr(L, "git_work_tree_of", lambda _p: None)
    store = L.LocalContentStore(L.init_store(tmp_path / "store", "test"), qms_mode="test")
    maker = make_sessionmaker(engine)
    with maker() as s:
        viewer = s.scalar(select(User).where(User.email.like("viewer@%")))
        s.add(PlatformPermission(user_id=viewer.id, permission=ORG_ADMIN))
        s.commit()
        ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
    app = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                     evidence_store=store)
    client = TestClient(app)

    class Ms:
        users = ids
        provider = MP.SimulatedMailProvider()

        def use(self, provider) -> None:
            self.provider = provider
            app.state.mail = MP.MailProviderRegistry([provider] if provider is not None else [])

        def as_(self, who: str | int, **extra: str):
            uid = ids[who] if isinstance(who, str) else who
            return _As(client, {TestIdentityProvider.header: str(uid), **extra})

        def session(self):
            return maker()

        def activate(self, owner: str = OWNER, mailbox: str = MAILBOX, folders=None) -> int:
            r = self.as_("viewer").post(ORG, {"owner_id": ids[owner], "mailbox_ref": mailbox, "folders": folders})
            assert r.status_code == 200, r.text
            sid = r.json()["id"]
            r = self.as_(owner).post(f"{MINE}/{sid}/opt-in")
            assert r.status_code == 200 and r.json()["state"] == "active", r.text
            return sid

        def sync(self, sid: int, who: str = OWNER):
            return self.as_(who).post(f"{MINE}/{sid}/sync")

        def keys(self) -> list[tuple[str, str, str, str]]:
            with maker() as s:
                return sorted((m.provider_id, m.mailbox_ref, m.provider_message_id, m.revision)
                              for m in s.scalars(select(MailSyncMessage)))

        def count(self, model) -> int:
            with maker() as s:
                return s.scalar(select(func.count()).select_from(model))

        def cursor(self, sid: int) -> MailSyncCursor | None:
            with maker() as s:
                return s.scalar(select(MailSyncCursor).where(MailSyncCursor.scope_id == sid))

        def events(self, prefix: str) -> list[tuple[str, dict]]:
            with maker() as s:
                return [(e.action, e.detail) for e in s.scalars(select(AuditEvent).where(
                    AuditEvent.action.like(f"{prefix}%")).order_by(AuditEvent.id))]

        def state(self) -> tuple:
            """Everything a sync writes, to compare before and after."""
            return (self.keys(), self.count(EvidenceObject), self.count(MailboxMessage), self.count(MailSyncBatch),
                    [(c.cursor, c.version) for c in [self.cursor(i) for i in range(1, 10)] if c is not None])

    m = Ms()
    m.store = store
    m.app = app
    m.use(MP.SimulatedMailProvider())
    return m


def _full(ms, sid: int) -> dict:
    r = ms.sync(sid)
    assert r.status_code == 200, r.text
    return r.json()


# ---------- M1 to M3: one record per provider key ----------

def test_m1_a_change_delivered_twice_is_recorded_and_stored_once(ms):
    sid = ms.activate()
    body = _full(ms, sid)
    assert (body["seen"], body["stored"], body["already_present"], body["refused"], body["conflicts"]) == \
        (len(MP.FIXTURE_CHANGES), DISTINCT_KEYS, 1, 0, 0)
    assert body["kinds"] == ["delta"] * 4 and body["more"] is False and body["reconciled"] is False
    assert ms.keys() == sorted((MP.SIMULATED_MAIL_ID, MAILBOX, m, r) for m, r in MP.FIXTURE_KEYS)
    assert ms.count(EvidenceObject) == DISTINCT_BYTES and ms.count(MailboxMessage) == DISTINCT_BYTES
    assert ms.provider.fetches == DISTINCT_KEYS                       # the duplicate was not fetched again
    with ms.session() as s:
        for o in s.scalars(select(EvidenceObject)):
            assert (o.mime, o.owner_id, o.classification, o.synthetic) == (MAIL, ms.users[OWNER], "internal", True)
        filings = {(f.mailbox_ref, f.folder, f.sha256) for f in s.scalars(select(MailboxMessage))}
        assert ("mkt_head@fixture-org.example", "Sent", _sha(F.message("reply_quoting"))) in filings
    c = ms.cursor(sid)
    assert (c.cursor, c.version) == (f"fxc1.1.{len(MP.FIXTURE_CHANGES)}", 4)
    before = ms.state()
    again = _full(ms, sid)                                            # nothing new: no batch, no cursor change
    assert (again["batches"], again["stored"]) == (0, 0) and ms.state() == before
    # the owner reads what was synced through the scope (slice 2's rule), parsed from the stored original
    listed = ms.as_(OWNER).whole_list(f"{MINE}/{sid}/messages")
    assert len(listed) == DISTINCT_BYTES


def test_two_revisions_with_the_same_bytes_are_two_records_of_one_original(ms):
    """Not only the hash (specification section 6): fx-msg-0001 r1 and r2 have the same bytes."""
    sid = ms.activate()
    _full(ms, sid)
    with ms.session() as s:
        rows = list(s.scalars(select(MailSyncMessage).where(MailSyncMessage.provider_message_id == "fx-msg-0001")
                              .order_by(MailSyncMessage.revision)))
        assert [(r.revision, r.outcome, r.sha256) for r in rows] == \
            [("r1", "stored", _sha(F.message("inquiry"))), ("r2", "stored", _sha(F.message("inquiry")))]
        assert rows[0].mailbox_message_id == rows[1].mailbox_message_id          # one filing of one original
        revised = list(s.scalars(select(MailSyncMessage).where(MailSyncMessage.provider_message_id == "fx-msg-0002")
                                 .order_by(MailSyncMessage.revision)))
        assert revised[0].sha256 != revised[1].sha256                             # r2's bytes differ: two originals


def test_m2_a_replayed_cursor_stores_nothing_new_also_after_a_restart(ms, engine, clock):
    sid = ms.activate()
    _full(ms, sid)
    before = ms.keys(), ms.count(EvidenceObject), ms.count(MailboxMessage)
    ms.provider.replay_from(0)                       # the provider delivers everything again, whatever the cursor
    body = _full(ms, sid)
    assert body["stored"] == 0 and body["already_present"] == len(MP.FIXTURE_CHANGES) and body["batches"] == 4
    assert (ms.keys(), ms.count(EvidenceObject), ms.count(MailboxMessage)) == before
    assert ms.cursor(sid).cursor == f"fxc1.1.{len(MP.FIXTURE_CHANGES)}"
    # an older cursor held again (as after restoring a backup), then a restarted app with a fresh provider
    with ms.session() as s:
        c = s.scalar(select(MailSyncCursor).where(MailSyncCursor.scope_id == sid))
        c.cursor = "fxc1.1.3"
        s.commit()
    restarted = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider(),
                           evidence_store=ms.store)
    r = _As(TestClient(restarted), {TestIdentityProvider.header: str(ms.users[OWNER])}).post(f"{MINE}/{sid}/sync")
    assert r.status_code == 200 and r.json()["stored"] == 0 and r.json()["already_present"] == 7, r.text
    assert (ms.keys(), ms.count(EvidenceObject), ms.count(MailboxMessage)) == before


def test_m3_an_expired_cursor_lists_the_mailbox_again_adds_only_what_is_missing_and_records_it(ms, engine):
    sid = ms.activate()
    with ms.session() as s:                          # one page only: fx-msg-0001 r1, 0002 r1, 0003 r1
        owner = s.get(User, ms.users[OWNER])
        first = MS.sync(s, ms.store, ms.app.state.mail, owner, sid, max_batches=1)
    assert (first["batches"], first["stored"], first["more"]) == (1, 3, True)
    ms.provider.expire_cursors()
    body = _full(ms, sid)
    current = MP._current_revisions()
    assert body["kinds"] == ["full"] * 3 and body["reconciled"] is True and body["more"] is False
    assert (body["seen"], body["stored"], body["already_present"]) == (len(current), len(current) - 1, 1)
    assert [a for a, _ in ms.events("mail.sync.")] == ["mail.sync.cursor_expired", "mail.sync.reconciled"]
    assert ms.events("mail.sync.reconciled")[0][1] == {"provider_id": MP.SIMULATED_MAIL_ID, "added": 6,
                                                       "already_present": 1}
    assert ms.cursor(sid).cursor == f"fxc1.2.{len(MP.FIXTURE_CHANGES)}"
    keys = {k[2:] for k in ms.keys()}
    assert keys == {("fx-msg-0001", "r1"), ("fx-msg-0002", "r1"), *{(c.message_id, c.revision) for c in current}}
    before = ms.state()
    assert _full(ms, sid)["batches"] == 0 and ms.state() == before    # reconciled: the next sync finds nothing
    with ms.session() as s:
        batches = list(s.scalars(select(MailSyncBatch).order_by(MailSyncBatch.id)))
        assert [b.kind for b in batches] == ["delta"] + ["full"] * 3
        # the expired cursor stays held until the listing's last page commits with the new one
        assert [b.cursor_after for b in batches] == ["fxc1.1.3", "fxc1.1.3", "fxc1.1.3",
                                                    f"fxc1.2.{len(MP.FIXTURE_CHANGES)}"]


# ---------- the cursor never advances past an uncommitted message ----------

def test_a_crash_mid_page_keeps_committed_pages_only_and_the_next_sync_resumes_without_loss_or_duplicates(ms):
    sid = ms.activate()
    # page 1 fetches three messages; page 2 skips the duplicate, fetches fx-msg-0004 (fetch 4), dies at fetch 5
    ms.use(CrashingProvider(crash_at=5))
    with ms.session() as s, pytest.raises(RuntimeError, match="crash"):
        MS.sync(s, ms.store, ms.app.state.mail, s.get(User, ms.users[OWNER]), sid)
    assert ms.cursor(sid).cursor == "fxc1.1.3" and ms.cursor(sid).version == 1
    assert ms.keys() == sorted((MP.SIMULATED_MAIL_ID, MAILBOX, c.message_id, c.revision)
                               for c in MP.FIXTURE_CHANGES[:3])
    assert ms.count(MailSyncBatch) == 1 and ms.count(EvidenceObject) == 3
    attachments = _sha(F.message("attachments"))
    assert ms.store.verify(attachments)              # its bytes reached the content store before the crash ...
    with ms.session() as s:                          # ... but no row: the page was never committed
        assert s.get(EvidenceObject, attachments) is None
    ms.use(MP.SimulatedMailProvider())
    body = _full(ms, sid)
    assert (body["stored"], body["already_present"], body["batches"]) == (DISTINCT_KEYS - 3, 1, 3)
    assert ms.keys() == sorted((MP.SIMULATED_MAIL_ID, MAILBOX, m, r) for m, r in MP.FIXTURE_KEYS)
    assert ms.count(EvidenceObject) == DISTINCT_BYTES and ms.count(MailboxMessage) == DISTINCT_BYTES
    assert ms.cursor(sid).cursor == f"fxc1.1.{len(MP.FIXTURE_CHANGES)}"


def test_a_provider_that_stops_answering_mid_page_is_refused_and_keeps_committed_pages_only(ms):
    sid = ms.activate()
    ms.use(CrashingProvider(crash_at=5, error=MP.ProviderUnavailable))
    r = ms.sync(sid)
    assert r.status_code == 503 and "reason" not in r.json(), r.text
    assert ms.events("mail.sync.refused") == [("mail.sync.refused", {"reason": "provider_unavailable"})]
    assert ms.cursor(sid).cursor == "fxc1.1.3" and ms.count(MailSyncMessage) == 3 and ms.count(MailSyncBatch) == 1


def test_a_second_sync_that_read_the_same_cursor_version_is_refused_and_keeps_nothing(ms):
    sid = ms.activate()
    with ms.session() as s:
        MS.sync(s, ms.store, ms.app.state.mail, s.get(User, ms.users[OWNER]), sid, max_batches=1)
    with ms.session() as stale:
        read = stale.scalar(select(MailSyncCursor).where(MailSyncCursor.scope_id == sid))
        assert read.version == 1
        _full(ms, sid)                               # another sync commits in the meantime
        scope = stale.get(MailboxScope, sid)
        with pytest.raises(MS.SyncConflict):
            MS._advance(stale, read, MP.SIMULATED_MAIL_ID, scope, "fxc1.1.6")
        stale.rollback()
    c = ms.cursor(sid)
    assert (c.cursor, c.version) == (f"fxc1.1.{len(MP.FIXTURE_CHANGES)}", 4)
    with ms.session() as s, pytest.raises(MS.SyncConflict):   # a first cursor written twice is refused as well
        MS._advance(s, None, MP.SIMULATED_MAIL_ID, s.get(MailboxScope, sid), "fxc1.1.0")


# ---------- the fixture provider's outage shows a degraded state ----------

def test_an_outage_shows_a_degraded_state_and_refuses_the_sync(ms):
    sid = ms.activate()
    ok = ms.as_("ma").get("/api/v1/mail-sync/status").json()
    assert (ok["state"], ok["effects"], ok["mail_provider"]["status"]) == ("ok", [], "up")
    assert ok["mail_provider"]["integration_mode"] == "simulated" and ok["integration_mode"] == "simulated"
    ms.provider.outage = True
    down = ms.as_("ma").get("/api/v1/mail-sync/status").json()
    assert (down["state"], down["effects"], down["mail_provider"]["status"]) == ("degraded", ["sync_refused"], "down")
    mine = ms.as_(OWNER).get(f"{MINE}/{sid}/sync").json()
    assert (mine["state"], mine["cursor"], mine["batches"], mine["last_batch"]) == ("degraded", "none", 0, None)
    r = ms.sync(sid)
    assert r.status_code == 503, r.text
    assert ms.events("mail.sync.refused") == [("mail.sync.refused", {"reason": "provider_unavailable"})]
    assert (ms.count(MailSyncMessage), ms.count(MailSyncBatch), ms.count(MailSyncCursor)) == (0, 0, 0)
    assert (ms.provider.calls, ms.provider.fetches) == (0, 0)          # refused on its health, before any listing
    for call in (lambda p: p.changes(MAILBOX, None), lambda p: p.full_listing(MAILBOX, None),
                 lambda p: p.fetch(MAILBOX, "fx-msg-0001", "r1")):
        with pytest.raises(MP.ProviderUnavailable):                   # and the provider itself answers nothing
            call(ms.provider)
    ms.provider.outage = False                       # back up: the sync goes through, nothing retried by itself
    assert _full(ms, sid)["stored"] == DISTINCT_KEYS
    mine = ms.as_(OWNER).get(f"{MINE}/{sid}/sync").json()
    assert (mine["state"], mine["cursor"], mine["batches"], mine["messages_stored"]) == ("ok", "held", 4,
                                                                                         DISTINCT_KEYS)
    assert mine["last_batch"]["kind"] == "delta"
    assert ms.as_("ma").get("/api/v1/mail-sync/status").status_code == 200   # any signed-in human


def test_no_provider_or_no_store_is_a_degraded_state_too(ms, engine, clock):
    sid = ms.activate()
    ms.use(None)
    st = ms.as_("ma").get("/api/v1/mail-sync/status").json()
    assert (st["state"], st["mail_provider"], st["effects"]) == ("degraded", {"status": "not_configured"},
                                                                 ["sync_refused"])
    assert ms.sync(sid).status_code == 503
    ms.use(MP.SimulatedMailProvider())
    no_store = create_app(engine=engine, today=clock, mode="test", identity_provider=TestIdentityProvider())
    c = _As(TestClient(no_store), {TestIdentityProvider.header: str(ms.users[OWNER])})
    st = c.get("/api/v1/mail-sync/status").json()
    assert (st["state"], st["evidence_store"]) == ("degraded", {"status": "not_configured"})
    assert c.post(f"{MINE}/{sid}/sync").status_code == 503
    assert [d["reason"] for _, d in ms.events("mail.sync.refused")] == ["provider_not_configured",
                                                                        "store_not_configured"]
    assert ms.count(MailSyncBatch) == 0


# ---------- R-143 ----------

def test_only_the_owner_of_an_active_scope_syncs_it(ms):
    missing = ms.sync(999).json()
    r = ms.as_("viewer").post(ORG, {"owner_id": ms.users[OWNER], "mailbox_ref": MAILBOX, "folders": None})
    sid = r.json()["id"]
    assert ms.sync(sid).json() == missing and ms.sync(sid).status_code == 404      # a grant alone syncs nothing
    assert ms.as_(OWNER).get(f"{MINE}/{sid}/sync").status_code == 404
    assert ms.as_(OWNER).post(f"{MINE}/{sid}/opt-in").status_code == 200
    for who in [k for k in ms.users if k != OWNER]:                            # the org admin and the MA included
        r = ms.sync(sid, who)
        assert (r.status_code, r.json()) == (404, missing), who
        assert ms.as_(who).get(f"{MINE}/{sid}/sync").status_code == 404, who
    with ms.session() as s:
        agent = AgentProfile(label="Fixture agent", person_id=ms.users[OWNER], max_classification="confidential",
                             enrolled_by_id=ms.users["viewer"])
        s.add(agent)
        s.flush()
        checks = ms.provider.health_checks
        with pytest.raises(NotFound):                # an agent of the owner gets no sync, not even in the service
            MS.sync(s, ms.store, ms.app.state.mail, agent, sid)
        s.rollback()
        assert (ms.provider.health_checks, ms.provider.calls) == (checks, 0)   # refused before the provider is asked
    assert ms.count(MailSyncBatch) == 0
    assert ms.as_(OWNER).post(f"{MINE}/{sid}/opt-out").status_code == 200       # withdrawn: no sync any more
    assert (ms.sync(sid).status_code, ms.sync(sid).json()) == (404, missing)


def test_a_scope_withdrawn_between_two_pages_stops_the_sync_before_the_next_page(ms):
    sid = ms.activate()
    withdrawn = {}

    class Withdrawing(MP.SimulatedMailProvider):
        def changes(self, mailbox, cursor):
            if cursor is not None and not withdrawn:                           # after page 1 committed
                with ms.session() as s:
                    s.get(MailboxScope, sid).opted_out_at = s.get(MailboxScope, sid).created_at
                    s.commit()
                withdrawn["yes"] = True
            return super().changes(mailbox, cursor)

    ms.use(Withdrawing())
    assert ms.sync(sid).status_code == 404
    assert ms.count(MailSyncBatch) == 1 and ms.count(MailSyncMessage) == 3      # page 1 only


def test_a_scope_withdrawn_while_the_cursor_expires_is_refused_before_the_full_listing(ms):
    """The scope is read afresh at the start of every page: withdrawn during the call that finds the cursor expired,
    the sync stops before it asks for the full listing."""
    sid = ms.activate()
    asked = []

    class ExpiringWithdrawn(MP.SimulatedMailProvider):
        def changes(self, mailbox, cursor):
            with ms.session() as s:
                s.get(MailboxScope, sid).opted_out_at = s.get(MailboxScope, sid).created_at
                s.commit()
            raise MP.CursorExpired("expired (test)")

        def full_listing(self, mailbox, page_token):
            asked.append(page_token)
            return super().full_listing(mailbox, page_token)

    ms.use(ExpiringWithdrawn())
    assert ms.sync(sid).status_code == 404
    assert asked == [] and ms.count(MailSyncBatch) == 0
    assert [a for a, _ in ms.events("mail.sync.")] == ["mail.sync.cursor_expired"]


def test_folders_outside_the_scope_are_neither_fetched_nor_stored(ms):
    sid = ms.activate(folders=["Inbox"])
    body = _full(ms, sid)
    sent = [c for c in MP.FIXTURE_CHANGES if c.folder == "Sent"]
    assert body["out_of_scope"] == len(sent) and body["stored"] == DISTINCT_KEYS - len({(c.message_id, c.revision)
                                                                                          for c in sent})
    with ms.session() as s:
        assert {f.folder for f in s.scalars(select(MailboxMessage))} == {"Inbox"}
        assert not s.scalars(select(MailSyncMessage).where(MailSyncMessage.folder == "Sent")).all()
    assert ms.provider.fetches == body["stored"]


def test_a_refused_message_is_recorded_once_with_its_reason_and_never_stored(ms, monkeypatch):
    real = F.message("inquiry").replace(b"buyer.a@customer-a.example", b"buyer.a@customer-a.invalid")
    bad = MP.Change("fx-real-0001", "r1", "Inbox")
    log = (MP.Change("fx-msg-0001", "r1", "Inbox"), bad, bad)
    original = MP.fixture_bytes
    monkeypatch.setattr(MP, "fixture_bytes", lambda m, r: real if m == "fx-real-0001" else original(m, r))
    ms.use(MP.SimulatedMailProvider(changes=log))
    sid = ms.activate()
    body = _full(ms, sid)
    assert (body["stored"], body["refused"], body["already_present"]) == (1, 1, 1)
    with ms.session() as s:
        row = s.scalar(select(MailSyncMessage).where(MailSyncMessage.provider_message_id == "fx-real-0001"))
        assert (row.outcome, row.reason, row.sha256, row.mailbox_message_id) == ("refused", "not_synthetic", None,
                                                                                  None)
        assert s.get(EvidenceObject, _sha(real)) is None
    assert not ms.store.verify(_sha(real))           # refused before anything was stored
    ms.provider.replay_from(0)
    assert _full(ms, sid)["refused"] == 0 and ms.count(MailSyncMessage) == 2


@pytest.mark.parametrize("failure", ["a real malformed header", "comments nested too deep", IndexError,
                                     AttributeError, TypeError, UnboundLocalError, RecursionError])
def test_a_message_with_a_malformed_header_never_stops_the_mailbox(ms, monkeypatch, failure):
    """R-164: such a message in the middle of a mailbox is recorded once as refused, what comes after it is stored, and
    the next sync does not repeat it. The forced errors do not depend on what one Python version fails on."""
    forced = not isinstance(failure, str)
    header = {"a real malformed header": b"Cc: , :@>",
              "comments nested too deep": b"Cc: " + b"(" * 21 + b")" * 21 + b" x@customer-a.example",
              }.get(failure, b"X-Fixture-Broken: x")
    if forced:
        read = P._POLICY.header_factory

        def failing(name, value):
            if name == "X-Fixture-Broken":
                raise failure("the email package failed (test)")
            return read(name, value)
        monkeypatch.setattr(P, "_POLICY", P._POLICY.clone(header_factory=failing))
    broken = F.message("inquiry").replace(b"MIME-Version", header + b"\r\nMIME-Version", 1)
    log = tuple(MP.Change(m, "r1", "Inbox") for m in ("fx-msg-0001", "fx-broken-01", "fx-msg-0002", "fx-msg-0003",
                                                      "fx-msg-0004"))
    original = MP.fixture_bytes
    monkeypatch.setattr(MP, "fixture_bytes", lambda m, r: broken if m == "fx-broken-01" else original(m, r))
    ms.use(MP.SimulatedMailProvider(changes=log))
    sid = ms.activate()
    body = _full(ms, sid)
    assert (body["seen"], body["stored"], body["refused"], body["more"]) == (5, 4, 1, False)
    with ms.session() as s:
        rows = {m.provider_message_id: (m.outcome, m.reason, m.sha256) for m in s.scalars(select(MailSyncMessage))}
        assert rows.pop("fx-broken-01") == ("refused", "parse_defect", None)
        assert rows == {c.message_id: ("stored", None, _sha(original(c.message_id, "r1"))) for c in log
                        if c.message_id != "fx-broken-01"}
        assert s.get(EvidenceObject, _sha(broken)) is None
    assert not ms.store.verify(_sha(broken))
    before, fetches = ms.state(), ms.provider.fetches
    assert _full(ms, sid)["batches"] == 0 and (ms.state(), ms.provider.fetches) == (before, fetches)
    ms.provider.replay_from(0)                       # delivered again: known, neither fetched nor refused again
    again = _full(ms, sid)
    assert (again["already_present"], again["refused"], ms.provider.fetches) == (5, 0, fetches)
    assert ms.count(MailSyncMessage) == 5


def _sync_every_depth(ms, monkeypatch, build, first_refused: int, depths: Sequence[int],
                      reason: str = "parse_defect") -> None:
    """One mailbox with a message of every one of these depths, each followed by an ordinary one."""
    deep = {f"fx-deep-{n:04}": build(n) for n in depths}
    original, log = MP.fixture_bytes, []
    for i, message_id in enumerate(deep):
        log += [MP.Change(message_id, "r1", "Inbox"), MP.Change(f"fx-after-{i:03}", "r1", "Inbox")]
    monkeypatch.setattr(MP, "fixture_bytes", lambda m, r: deep.get(m) or original("fx-msg-0001", "r1"))
    ms.use(MP.SimulatedMailProvider(changes=tuple(log)))
    sid = ms.activate()
    body = _full(ms, sid)
    refused = sum(n >= first_refused for n in depths)
    assert 0 < refused < len(depths)
    assert (body["seen"], body["stored"], body["refused"]) == (len(log), len(log) - refused, refused)
    assert body["more"] is False
    with ms.session() as s:
        rows = {m.provider_message_id: (m.outcome, m.reason, m.sha256) for m in s.scalars(select(MailSyncMessage))}
    assert ms.count(MailSyncMessage) == len(log)
    for n, (message_id, data) in zip(depths, deep.items(), strict=True):
        stored = n < first_refused
        assert rows.pop(message_id) == (("stored", None, _sha(data)) if stored else ("refused", reason, None))
        assert bool(ms.store.verify(_sha(data))) is stored
    assert set(rows.values()) == {("stored", None, _sha(original("fx-msg-0001", "r1")))}
    before, fetches = ms.state(), ms.provider.fetches
    assert _full(ms, sid)["batches"] == 0 and (ms.state(), ms.provider.fetches) == (before, fetches)


ATTACHED = ("comments in an attached mail", "mails attached inside each other")


@pytest.mark.parametrize("case", ATTACHED)
def test_no_depth_of_an_attached_mail_stops_the_mailbox(ms, monkeypatch, case):
    """R-164: the sync reads a message, then the evidence store reads it again deeper in the call stack. At every depth
    around the one where Python stops, both agree: the message is stored, or recorded once as refused, and the ordinary
    message after it is stored. The fixed limits of R-165 and R-166, which refuse these long before, are lifted."""
    _lift_limits(monkeypatch)
    _sync_every_depth(ms, monkeypatch, NESTED[case][0], *around_the_boundary(case))


HEADER_CASES = {f"{limit}, {place}": (limit, place) for limit in HEADER_LIMITS for place in HEADER_PLACES}


@pytest.mark.parametrize("case", [*ALL_PARTS, *(c for c in NESTED if c.startswith("comments")), *HEADER_CASES])
def test_a_message_over_a_fixed_limit_is_refused_once_and_the_others_still_come(ms, monkeypatch, case):
    """R-165: 98 to 103 parts, or 18 to 23 nested comments in an attached mail; R-166: headers from two bytes under a
    limit to three over it; see ``_sync_every_depth``."""
    if case in ALL_PARTS:
        _sync_every_depth(ms, monkeypatch, ALL_PARTS[case], 101, range(98, 104), "too_many_parts")
    elif case in HEADER_CASES:
        limit, place = HEADER_CASES[case]
        most = HEADER_LIMITS[limit][0]
        _sync_every_depth(ms, monkeypatch, partial(_with_header_bytes, limit, place), most + 1,
                          range(most - 2, most + 4), "too_large")
    else:
        _sync_every_depth(ms, monkeypatch, NESTED[case][0], 21, range(18, 24))


def test_a_message_that_takes_too_much_work_is_refused_once_and_the_others_still_come(ms, monkeypatch):
    """R-167: one Content-Type of about 1 KB, 4 KB and 16 KB, read again for each of 96 parts; the last two took 16 and
    155 seconds a reading; see ``_sync_every_depth``."""
    _sync_every_depth(ms, monkeypatch, _one_header_for_many_parts, 3_700, (1_000, 3_700, 15_500), "too_much_work")


def _depth_that_stops_a_sync(ms, monkeypatch, sid: int, build, refused: int) -> int | None:
    """Tried one message at a time in another person's mailbox, between a depth that is stored and one refused."""
    read = 1
    while refused - read > 1:
        depth = (read + refused) // 2
        data = build(depth)
        with monkeypatch.context() as m:
            m.setattr(MP, "fixture_bytes", lambda message_id, r, data=data: data)
            ms.use(MP.SimulatedMailProvider(changes=(*ms.provider.log, MP.Change(_sha(data)[:20], "r1", "Inbox"))))
            r = ms.sync(sid, "pur_head")
        if r.status_code != 200:
            return depth
        read, refused = (depth, refused) if r.json()["stored"] else (read, depth)
    return None


@pytest.mark.parametrize("case", ATTACHED)
def test_mutation_parsing_on_the_callers_thread_stops_the_mailbox_and_is_caught(ms, monkeypatch, case):
    """The mailbox stops at a depth that the sync's reading accepts and the evidence store's refuses. The two may be
    only two stack frames apart, and a comment takes two or three of them, depending on the Python version, so the
    comments are tried inside one, two and three mails, which moves the boundary by a frame each time."""
    _lift_limits(monkeypatch)
    _on_the_callers_thread(monkeypatch)

    def commented(n: int, around: int) -> bytes:
        return _mails_in_mails(around, b"Content-Type: text/plain " + _comments(n).encode() + b"\r\n\r\nx")

    build, refused = NESTED[case]
    builds = [build] if case.startswith("mails") else [partial(commented, around=n) for n in (1, 2, 3)]
    sid = ms.activate("pur_head", "pur_head@fixture-org.example")
    ms.use(MP.SimulatedMailProvider(changes=()))
    found = ((b, _depth_that_stops_a_sync(ms, monkeypatch, sid, b, refused)) for b in builds)
    build, depth = next((b, d) for b, d in found if d is not None)
    with pytest.raises(AssertionError, match=r"the message is refused \(parse_defect\)"):
        _sync_every_depth(ms, monkeypatch, build, depth, range(depth - 4, depth + 4))


def test_a_key_already_recorded_in_another_folder_is_a_conflict_and_moves_nothing(ms):
    log = (MP.Change("fx-msg-0001", "r1", "Inbox"), MP.Change("fx-msg-0001", "r1", "Archive"))
    ms.use(MP.SimulatedMailProvider(changes=log))
    sid = ms.activate()
    body = _full(ms, sid)
    assert (body["stored"], body["conflicts"]) == (1, 1)
    assert ms.events("mail.sync.conflict")[0][1] == {"provider_id": MP.SIMULATED_MAIL_ID, "message_id": "fx-msg-0001",
                                                     "revision": "r1", "reason": "folder_differs"}
    with ms.session() as s:
        assert [f.folder for f in s.scalars(select(MailboxMessage))] == ["Inbox"]


def test_an_original_already_stored_with_a_lower_classification_is_refused_not_reused(ms):
    from qms_os.evidence import service as EV
    with ms.session() as s:
        EV.store_object(s, ms.store, data=F.message("inquiry"), mime=MAIL, owner_id=ms.users["ma"],
                        classification="public", synthetic=True)
        s.commit()
    ms.use(MP.SimulatedMailProvider(changes=(MP.Change("fx-msg-0001", "r1", "Inbox"),)))
    sid = ms.activate()
    body = _full(ms, sid)
    assert (body["stored"], body["refused"]) == (0, 1)
    with ms.session() as s:
        assert s.scalar(select(MailSyncMessage.reason)) == MS.STORE_REASON
        assert s.get(EvidenceObject, _sha(F.message("inquiry"))).classification == "public"   # nothing overwritten


def test_a_malformed_page_or_a_missing_message_stops_the_sync_and_keeps_nothing_of_it(ms):
    sid = ms.activate()
    ms.use(MP.SimulatedMailProvider(changes=(MP.Change("fx msg with spaces", "r1", "Inbox"),)))
    assert ms.sync(sid).status_code == 502
    ms.use(MP.SimulatedMailProvider(changes=(MP.Change("fx-msg-9999", "r1", "Inbox"),)))
    assert ms.sync(sid).status_code == 502
    assert [d["reason"] for _, d in ms.events("mail.sync.refused")] == ["provider_malformed", "message_unavailable"]
    assert (ms.count(MailSyncBatch), ms.count(MailSyncMessage), ms.count(MailSyncCursor)) == (0, 0, 0)


def test_the_mail_provider_registry_takes_only_the_simulated_provider_and_its_faults_only_in_demo_or_test():
    for mode in (IntegrationMode.TEST, IntegrationMode.LIVE):
        p = MP.SimulatedMailProvider()
        p.spec = ProviderSpec("other-mail", MP.MAIL_READ, EgressClass.THIRD_PARTY_CLOUD, mode)
        with pytest.raises(ProviderConfigError, match="only the simulated"):
            MP.MailProviderRegistry([p])
    with pytest.raises(ProviderConfigError, match="twice"):
        MP.MailProviderRegistry([MP.SimulatedMailProvider(), MP.SimulatedMailProvider()])
    assert MP.default_mail_registry(Mode.OPERATIONAL).provider() is None
    assert MP.default_mail_registry(Mode.TEST).ids() == [MP.SIMULATED_MAIL_ID]
    assert MP.faults(Mode.DEMO, {}) == (False, None)
    assert MP.faults(Mode.DEMO, {MP.FAULTS_ENV: "outage"}) == (True, None)
    assert MP.faults(Mode.TEST, {MP.FAULTS_ENV: "stall-after-4, outage"}) == (True, 4)
    p = MP.default_mail_registry(Mode.DEMO, {MP.FAULTS_ENV: "stall-after-0"}).provider()
    assert (p.outage, p.stall_after) == (False, 0)
    for bad in ("", "down", "stall-after-100", "stall-after-x", "outage,outage", "stall-after-1,stall-after-2"):
        with pytest.raises(ProviderConfigError):
            MP.faults(Mode.DEMO, {MP.FAULTS_ENV: bad})
    with pytest.raises(ProviderConfigError, match="demo or test"):
        MP.faults(Mode.OPERATIONAL, {MP.FAULTS_ENV: "outage"})


def test_the_simulated_provider_opens_no_network_connection(ms, monkeypatch):
    """The whole sync, called on the service (the test client itself uses a local socket pair on Windows), with
    every way to open a connection refused."""
    sid = ms.activate()

    def refuse(*_a, **_k):
        raise AssertionError("the simulated mail provider opened a network connection")
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    with ms.session() as s:
        body = MS.sync(s, ms.store, ms.app.state.mail, s.get(User, ms.users[OWNER]), sid)
    monkeypatch.undo()
    assert body["stored"] == DISTINCT_KEYS and ms.count(MailSyncMessage) == DISTINCT_KEYS
    network = {"socket", "ssl", "http", "urllib", "smtplib", "imaplib", "poplib", "httpx", "requests", "asyncio"}
    for path, package in ((API / "qms_os" / "mail" / "provider.py", "qms_os.mail.provider"),
                          (API / "qms_os" / "services" / "mail_sync.py", "qms_os.services.mail_sync")):
        names = _imports(path, package)
        assert not [n for n in names if n.split(".")[0] in network], (path, names)


def test_sync_bodies_carry_no_message_content(ms):
    sid = ms.activate()
    texts = [ms.sync(sid).text, ms.as_(OWNER).get(f"{MINE}/{sid}/sync").text,
             ms.as_(OWNER).get("/api/v1/mail-sync/status").text]
    for text in texts:
        assert not [leak for leak in LEAKS if leak in text], text
        assert "fxc1." not in text                                    # the cursor value is not shown either


def test_the_sync_routes_are_the_planned_set():
    from qms_os.api import deps
    from qms_os.db import create_all, make_engine
    eng = make_engine("sqlite://")
    create_all(eng)
    app = create_app(engine=eng, mode="test", auth_key=b"0" * 32)

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)

    found = {(m, r.path): r for r in walk(app.routes) for m in r.methods if "sync" in r.path}
    assert set(found) == {("POST", "/api/v1/mailbox-scopes/{scope_id}/sync"),
                          ("GET", "/api/v1/mailbox-scopes/{scope_id}/sync"), ("GET", "/api/v1/mail-sync/status")}
    for r in found.values():
        assert any(d.call is deps.current_user for d in r.dependant.dependencies), r.path
        assert not [p for p in r.dependant.query_params], r.path       # no route takes a query


# ---------- mail text decides nothing (R-108, R-129) ----------

FORBIDDEN_QMS = ("qms_os.workflow", "qms_os.skills", "qms_os.documents", "qms_os.channels", "qms_os.answers",
                 "qms_os.retrieval", "qms_os.knowledge", "qms_os.services.org", "qms_os.services.findings",
                 "qms_os.services.risks", "qms_os.auth.permissions", "qms_os.providers.gateway",
                 "qms_os.providers.admin", "qms_os.providers.egress")


def _imports(path: Path, package: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.rsplit(".", node.level)[0]
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            names.add(module)
            # each imported name too, so that ``from . import org`` is ``qms_os.services.org`` (MVP-4 slice 4: a hand
            # mutation importing a forbidden module this way survived the module-only list)
            names.update(f"{module}.{a.name}" for a in node.names)
    return names


def test_mail_text_reaches_no_authority_and_the_sync_imports_none(ms):
    """The injection fixture (M6's text) is synced as data: no scope, grant, permission or agent changes, and the
    only events are the store's, the filing's and nothing else; the sync, its routes and the provider import nothing
    that grants, approves, releases, signs or sends, and the provider imports no model gateway."""
    sid = ms.activate()
    with ms.session() as s:
        before = ([(m.id, m.revoked_at, m.opted_out_at, m.folders) for m in s.scalars(select(MailboxScope))],
                  s.scalar(select(func.count()).select_from(PlatformPermission)),
                  s.scalar(select(func.count()).select_from(AgentProfile)))
    n_events = len(ms.events(""))
    _full(ms, sid)
    with ms.session() as s:
        after = ([(m.id, m.revoked_at, m.opted_out_at, m.folders) for m in s.scalars(select(MailboxScope))],
                 s.scalar(select(func.count()).select_from(PlatformPermission)),
                 s.scalar(select(func.count()).select_from(AgentProfile)))
        assert before == after
        written = {e.action for e in s.scalars(select(AuditEvent).order_by(AuditEvent.id).offset(n_events))}
    assert written == {"evidence.stored", "mailbox.message_filed"}
    for path, package in ((API / "qms_os" / "services" / "mail_sync.py", "qms_os.services.mail_sync"),
                          (API / "qms_os" / "api" / "mail_sync_routes.py", "qms_os.api.mail_sync_routes"),
                          (API / "qms_os" / "mail" / "provider.py", "qms_os.mail.provider")):
        names = _imports(path, package)
        assert not [n for n in names if any(n == f or n.startswith(f + ".") for f in FORBIDDEN_QMS)], (path, names)
