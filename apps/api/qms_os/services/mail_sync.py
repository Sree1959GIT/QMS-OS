"""Mail sync, cursors and replay (MVP-4 slice 3; ADR 0011 (c), cases M1 to M3; R-128 A, R-143). Mode ``simulated``, or
``test`` with the Gmail adapter against a local fake (slice 14b; R-157, R-161).

The owner of an **active** mailbox scope (R-127 A, R-142: granted with step-up and opted into with step-up) syncs that
scope's mailbox from the one mail provider in use (``qms_os.mail.provider``: the ``simulated`` fixture provider, or
``qms_os.mail.gmail``). Nothing else starts a sync: no agent, no schedule, no mail. In mode ``live``
(``qms_os.mail.gmail_live``; R-170, R-171) it serves the one address of the setting. An ended access and a certificate
that is not trusted are said as such, in plain words, and not as an outage (``PLAIN``).

**A provider that is not simulated needs an approved connection** (R-155, R-161, R-170): the approval in use must name
exactly this provider, mode, scope, hosts and mailbox. That is asked before anything is asked of the provider, before
every page, and again when the page commits, with the approval held until then (``connectors/gate.py``). Without it the
sync is refused (503, audited); the cursor stays, so the first sync after a pause goes on from there.

The rules (R-128 A; the choices ADR 0011 leaves open are R-143):
- **One page, one transaction.** Each provider page is applied and committed on its own: the originals it stores,
  their filings, their ``mail_sync_messages`` rows, one ``mail_sync_batches`` row and the cursor after the page. So
  the cursor never advances past an uncommitted message, and a sync stopped in the middle of a page (an error, a
  provider that stops answering, the process killed) loses that page only; the next sync asks for it again.
- **Idempotent on the provider's key.** A message revision is recorded once per (provider, mailbox, stable message
  id, revision), with a unique constraint behind the check. A change for a key already recorded is not fetched
  again, whether it comes twice in one page, again in a later page, from a replayed cursor or in a full listing
  (cases M1, M2). Not only the hash (specification section 6): two revisions with the same bytes are two records of
  one stored original; the evidence store and the filing are idempotent too.
- **Compare-and-set on the cursor.** A batch commits only if the cursor's version is still the one it read; a second
  sync of the same scope at the same time is refused (409) and keeps nothing of its page.
- **An expired cursor reconciles.** The provider's ``CursorExpired`` starts a full listing of the mailbox, applied
  page by page under the same rules, so only what is missing is added; the old cursor stays until the listing's last
  page commits with the new one. ``mail.sync.cursor_expired`` and, when the listing completes,
  ``mail.sync.reconciled`` (with what was added and what was already present) are recorded (case M3).
- **Scope.** Only changes in folders the scope covers are fetched; others are counted as ``out_of_scope`` and
  nothing of them is stored. A message in several places at once (Gmail's labels) must have them all covered (R-161).
  The scope is checked again before every page: a revoked or withdrawn scope stops the sync. A key already
  recorded in another folder is a ``conflict``: counted and audited, nothing moved or changed.
- **Refusals.** A message the parser or the synthetic-only rule refuses (R-141) is recorded once as ``refused`` with
  its reason and never stored; the cursor moves past it. A provider that is down, a missing evidence store or a
  malformed change stops the sync with an audited refusal (503 or 502); pages already committed stay.
- **Proposals (slice 4; R-129 A, R-144).** Every message revision a page stores gets its proposals from the rules
  ``mail-facts/1`` (``services/mail_proposals.py``) in the same transaction, once per (mailbox, original, rules): a
  page that is not kept keeps no proposal, and a duplicate, a replay, a full listing or a restart adds none.

Mail text never decides anything (R-108, R-129): whether a message is stored depends on its key, its folder and the
parser's structural checks only, and nothing here grants, approves, releases, signs or sends anything, whatever a
message says."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..connectors import gate
from ..evidence import service as EV
from ..evidence.contract import MAIL, EvidenceStore
from ..evidence.local import sha256_of
from ..mail.parser import MailRefused, ParsedMail, parse, require_synthetic
from ..mail.provider import (
    AccessDenied,
    CertificateNotTrusted,
    Change,
    CursorExpired,
    MailProvider,
    MailProviderRegistry,
    MessageBroken,
    MessageUnavailable,
    NoCursor,
    Page,
    ProviderMalformed,
    ProviderUnavailable,
    needs_connection,
    problem,
)
from ..models import EvidenceObject, MailboxScope, MailSyncBatch, MailSyncCursor, MailSyncMessage, User
from ..providers.contract import IntegrationMode
from ..timeutil import utcnow
from . import mail_proposals as PR
from . import mailbox as MB
from .access import LEVELS
from .common import AuditedRefusal, NotFound, ServiceError, log

INTEGRATION_MODE = IntegrationMode.SIMULATED.value                      # while no provider is configured
CLASSIFICATION = "internal"            # R-143: every synced original; its owner is the mailbox owner
MAX_BATCHES = 100
REFUSAL_REASONS = ("provider_not_configured", "store_not_configured", "provider_unavailable", "provider_malformed",
                   "message_unavailable", "provider_rate_limited", "provider_denied", "provider_other_mailbox",
                   gate.NOT_IN_USE, gate.DIFFERS, CertificateNotTrusted.reason)
# What an outage is not, in words for the owner (R-171)
PLAIN = {AccessDenied.reason: "the access to the mailbox has ended or is refused, and a new sign-in is needed",
         CertificateNotTrusted.reason: "the certificate of the mail provider is not trusted on this computer, so "
                                       "nothing was sent to it"}
STORE_REASON = "stored_with_other_metadata"
_ID = re.compile(r"[\x21-\x7e]{1,256}")                # printable ASCII, no space: a provider's opaque id
_REVISION = re.compile(r"[\x21-\x7e]{1,128}")


class SyncConflict(ServiceError):
    """Another sync of the same scope committed first: nothing of this page is kept."""
    status_code = 409


@dataclass
class _Totals:
    batches: int = 0
    seen: int = 0
    stored: int = 0
    already_present: int = 0
    refused: int = 0
    conflicts: int = 0
    out_of_scope: int = 0
    proposals: int = 0
    kinds: list[str] = field(default_factory=list)

    def add(self, b: MailSyncBatch) -> None:
        self.batches += 1
        self.kinds.append(b.kind)
        for name in ("seen", "stored", "already_present", "refused", "conflicts", "out_of_scope"):
            setattr(self, name, getattr(self, name) + getattr(b, name))


def _refuse(status: int, message: str, actor: User, scope: MailboxScope, reason: str) -> AuditedRefusal:
    assert reason in REFUSAL_REASONS, reason
    return AuditedRefusal(status, message, actor=actor, action="mail.sync.refused", entity="mailbox_scope",
                          entity_id=scope.id, reason=reason)


def _own_active_scope(s: Session, owner, scope_id) -> MailboxScope:
    """An active scope of the caller's own mailbox; anything else (an agent included) is the 404 of a missing one."""
    if not isinstance(owner, User):
        raise NotFound(MB.NOT_FOUND)
    return MB.readable_scope(s, owner, scope_id)


def _cursor_row(s: Session, provider_id: str, scope_id: int) -> MailSyncCursor | None:
    """The stored cursor as the database has it now (sessions keep objects after a commit, so read it afresh)."""
    return s.scalar(select(MailSyncCursor).where(MailSyncCursor.provider_id == provider_id,
                                                 MailSyncCursor.scope_id == scope_id)
                    .execution_options(populate_existing=True))


def _check_change(c: Change) -> bool:
    return (isinstance(c, Change) and isinstance(c.message_id, str) and isinstance(c.revision, str)
            and isinstance(c.also_in, tuple) and _ID.fullmatch(c.message_id) is not None
            and _REVISION.fullmatch(c.revision) is not None and all(_folder_ok(f) for f in (c.folder, *c.also_in)))


def _folder_ok(name: str) -> bool:
    try:
        MB._folder(name)
    except ServiceError:
        return False
    return True


def _store(s: Session, store: EvidenceStore, scope: MailboxScope,
           raw: bytes) -> tuple[str | None, str | None, ParsedMail | None]:
    """(sha256, None, parsed) once the original is stored or reused, else (None, the refusal reason, None). Never
    overwrites."""
    try:
        parsed = require_synthetic(parse(raw))     # structure and .example only (R-141); the text decides nothing
    except MailRefused as e:
        return None, e.reason, None
    sha = sha256_of(raw)
    existing = s.get(EvidenceObject, sha)
    if existing is not None:
        if existing.mime != MAIL or LEVELS.index(existing.classification) < LEVELS.index(CLASSIFICATION):
            return None, STORE_REASON, None
        store.put(raw)                             # writes nothing; checks the stored copy against its hash
        return sha, None, parsed
    EV.store_object(s, store, data=raw, mime=MAIL, owner_id=scope.user_id, classification=CLASSIFICATION,
                    synthetic=True, actor=None)
    return sha, None, parsed


def _apply(s: Session, store: EvidenceStore, provider: MailProvider, owner: User, scope: MailboxScope,
           batch: MailSyncBatch, changes: tuple[Change, ...], live_mailbox: str | None) -> int:
    """Apply one page's changes; returns how many proposals the page wrote (slice 4)."""
    pid = provider.spec.provider_id
    proposals = 0
    for c in changes:
        batch.seen += 1
        if not all(MB.covers(scope, scope.mailbox_ref, f) for f in (c.folder, *c.also_in)):
            batch.out_of_scope += 1
            continue
        existing = s.scalar(select(MailSyncMessage).where(
            MailSyncMessage.provider_id == pid, MailSyncMessage.mailbox_ref == scope.mailbox_ref,
            MailSyncMessage.provider_message_id == c.message_id, MailSyncMessage.revision == c.revision))
        if existing is not None:
            if existing.folder != c.folder:
                batch.conflicts += 1
                log(s, owner, "mail.sync.conflict", "mailbox_scope", scope.id, provider_id=pid,
                    message_id=c.message_id, revision=c.revision, reason="folder_differs")
            else:
                batch.already_present += 1
            continue
        sha: str | None
        reason: str | None
        parsed: ParsedMail | None
        try:
            raw = provider.fetch(scope.mailbox_ref, c.message_id, c.revision)
        except MessageUnavailable:
            raise _refuse(502, "the mail provider could not give a message it listed; nothing of this page is kept",
                          owner, scope, "message_unavailable") from None
        except MessageBroken as e:                # it will not get better: recorded once, and the cursor moves on
            sha, reason, parsed = None, e.reason, None
        else:
            if not isinstance(raw, bytes):
                raise _refuse(502, "the mail provider gave a malformed message", owner, scope, "provider_malformed")
            sha, reason, parsed = _store(s, store, scope, raw)
        row = MailSyncMessage(provider_id=pid, mailbox_ref=scope.mailbox_ref, provider_message_id=c.message_id,
                              revision=c.revision, folder=c.folder, batch_id=batch.id)
        if sha is None:
            row.outcome, row.reason = "refused", reason
            batch.refused += 1
        else:
            filing, _ = MB.file_message(s, scope.mailbox_ref, c.folder, sha, live_mailbox=live_mailbox)
            row.outcome, row.sha256, row.mailbox_message_id = "stored", sha, filing.id
            batch.stored += 1
            assert parsed is not None
            proposals += PR.derive(s, scope.mailbox_ref, parsed, batch.id)
        s.add(row)
        s.flush()
    return proposals


def _advance(s: Session, cursor: MailSyncCursor | None, provider_id: str, scope: MailboxScope,
             new_cursor: str | None) -> None:
    """Set the cursor in this page's transaction, only if no other sync committed since it was read."""
    if cursor is None:
        s.add(MailSyncCursor(provider_id=provider_id, scope_id=scope.id, cursor=new_cursor, version=1,
                             updated_at=utcnow()))
        try:
            s.flush()
        except IntegrityError:                  # another sync wrote the first cursor of this scope first
            raise SyncConflict("another sync of this mailbox scope committed first; nothing of this page is kept") \
                from None
        return
    done = s.execute(update(MailSyncCursor)
                     .where(MailSyncCursor.id == cursor.id, MailSyncCursor.version == cursor.version)
                     .values(cursor=new_cursor, version=cursor.version + 1, updated_at=utcnow())
                     .execution_options(synchronize_session=False))
    if done.rowcount != 1:  # type: ignore[attr-defined]
        raise SyncConflict("another sync of this mailbox scope committed first; nothing of this page is kept")


def _still_active(s: Session, owner: User, scope_id: int) -> MailboxScope:
    """The scope read again inside this page's transaction, locked on PostgreSQL until the page commits (an opt-out
    or a revocation waits for it, then counts for the next page); not active any more: the page is not kept."""
    scope = s.scalar(select(MailboxScope).where(MailboxScope.id == scope_id).with_for_update()
                     .execution_options(populate_existing=True))
    if scope is None or scope.user_id != owner.id or not MB.is_active(s, scope):
        raise NotFound(MB.NOT_FOUND)
    return scope


def _connected(s: Session, provider: MailProvider, owner: User, scope: MailboxScope, *, hold: bool = False) -> None:
    """Every provider but the fixture one is used only through an approved connection that is in use now (R-161)."""
    if not needs_connection(provider):
        return
    reason = gate.refusal(s, provider.spec, scope.mailbox_ref, hold=hold)
    if reason is not None:
        raise _refuse(503, "the connection to this mailbox has no approval in use; nothing is fetched until it has",
                      owner, scope, reason)
    _hand_key(s, provider, scope.mailbox_ref)


def _hand_key(s: Session, provider: MailProvider, mailbox: str | None) -> None:
    """Tells a provider that keeps its key by name which name the approval in use gives (R-171)."""
    use_key = getattr(provider, "use_key", None)
    if use_key is not None:
        use_key(gate.key_name(s, provider.spec, mailbox))


def sync(s: Session, store: EvidenceStore | None, registry: MailProviderRegistry, owner, scope_id,
         *, max_batches: int = MAX_BATCHES) -> dict:
    """Sync one active scope of the caller's own mailbox until the provider has no more changes (or ``max_batches``
    pages). Commits page by page; returns counts only, never a subject, sender or text. ``more`` is true only when the
    sync stopped at its limit of pages and the last one announced another."""
    scope = _own_active_scope(s, owner, scope_id)
    provider = registry.provider()
    if provider is None:
        raise _refuse(503, "no mail provider is configured", owner, scope, "provider_not_configured")
    # the live address is read by a live provider for it and by no other: no fixture mail is filed under it (R-170)
    if not scope.mailbox_ref.endswith(".example") and scope.mailbox_ref != registry.live_mailbox:
        raise _refuse(503, "no mail provider is configured for this mailbox", owner, scope, "provider_not_configured")
    if store is None:
        raise _refuse(503, "no evidence store is configured", owner, scope, "store_not_configured")
    _connected(s, provider, owner, scope)                        # before anything is asked of the provider
    trouble = problem(provider)
    if trouble is not None:
        raise _refuse(503, f"{PLAIN.get(trouble, 'the mail provider is unavailable')}; nothing was synced", owner,
                      scope, trouble if trouble in PLAIN else "provider_unavailable")
    pid, owner_id, sid = provider.spec.provider_id, owner.id, scope.id
    totals, full, page_token, reconcile = _Totals(), False, None, {"added": 0, "already_present": 0}
    more = True
    while more and totals.batches < max_batches:
        s.expire_all()                                           # every page reads the database afresh
        owner = s.get(User, owner_id)
        assert owner is not None
        scope = _own_active_scope(s, owner, sid)                 # re-checked before every page
        _connected(s, provider, owner, scope)
        cursor = _cursor_row(s, pid, sid)
        before = cursor.cursor if cursor is not None else None
        try:
            if full:
                page: Page = provider.full_listing(scope.mailbox_ref, page_token)
            else:
                page = provider.changes(scope.mailbox_ref, before)
        except CursorExpired as e:
            if full:
                raise _refuse(502, "the mail provider refused its own page token", owner, scope,
                              "provider_malformed") from None
            if not isinstance(e, NoCursor):
                log(s, owner, "mail.sync.cursor_expired", "mailbox_scope", sid, provider_id=pid)
            s.commit()
            full, page_token = True, None
            continue
        except ProviderUnavailable as e:
            raise _refuse(503, f"{PLAIN.get(e.reason, 'the mail provider is unavailable')}; committed pages are kept",
                          owner, scope, e.reason) from None
        except ProviderMalformed as e:
            raise _refuse(502, "the mail provider gave a malformed page", owner, scope, e.reason) from None
        if not isinstance(page, Page) or not all(_check_change(c) for c in page.changes) \
                or (page.cursor is not None and not (isinstance(page.cursor, str) and 0 < len(page.cursor) <= 512)):
            raise _refuse(502, "the mail provider gave a malformed page", owner, scope, "provider_malformed")
        new_cursor = page.cursor if page.cursor is not None else before
        if not page.changes and new_cursor == before and not full:
            more = False                                         # also after a page that promised another (R-169, 4)
            break                                                # nothing new: no batch row, no cursor change
        batch = MailSyncBatch(provider_id=pid, scope_id=sid, started_by_id=owner_id, kind="full" if full else "delta",
                              cursor_before=before, cursor_after=new_cursor, seen=0, stored=0, already_present=0,
                              refused=0, conflicts=0, out_of_scope=0, committed_at=utcnow())
        try:
            s.add(batch)
            s.flush()
            try:
                proposed = _apply(s, store, provider, owner, scope, batch, page.changes, registry.live_mailbox)
            except ProviderUnavailable as e:
                raise _refuse(503, f"{PLAIN.get(e.reason, 'the mail provider stopped answering')}; this page is not "
                              "kept, committed pages are", owner, scope, e.reason) from None
            except ProviderMalformed as e:
                raise _refuse(502, "the mail provider gave a malformed message", owner, scope, e.reason) from None
            _still_active(s, owner, sid)                         # checked again just before the page commits
            _connected(s, provider, owner, scope, hold=True)
            _advance(s, cursor, pid, scope, new_cursor)
            if full:
                reconcile["added"] += batch.stored
                reconcile["already_present"] += batch.already_present
                if page.next_page is None:
                    log(s, owner, "mail.sync.reconciled", "mailbox_scope", sid, provider_id=pid, **reconcile)
            s.commit()
        except IntegrityError:
            s.rollback()
            raise SyncConflict("another sync of this mailbox scope committed first; nothing of this page is kept") \
                from None
        totals.add(batch)
        totals.proposals += proposed
        if full:
            page_token = page.next_page
            if page_token is None:
                full = False
        more = page.more
    return {"scope_id": sid, "provider_id": pid, "integration_mode": provider.spec.integration_mode.value,
            "batches": totals.batches,
            "kinds": totals.kinds, "seen": totals.seen, "stored": totals.stored,
            "already_present": totals.already_present, "refused": totals.refused, "conflicts": totals.conflicts,
            "out_of_scope": totals.out_of_scope, "proposals": totals.proposals,
            "reconciled": "full" in totals.kinds and not full, "more": more}


# ---------- status ----------

UP, DOWN, NOT_CONFIGURED, NOT_APPROVED = "up", "down", "not_configured", "not_approved"
OK, DEGRADED = "ok", "degraded"
SYNC_REFUSED = "sync_refused"


def provider_status(s: Session, registry: MailProviderRegistry, store: EvidenceStore | None,
                    mailbox: str | None = None) -> dict:
    """The degraded state (specification journey 6): whether the mail provider is up, down or not configured and
    whether the evidence store is configured, read when asked; providers and states only, nothing of any mailbox. A
    provider that needs an approved connection (for this ``mailbox``, if one is given) and has none is
    ``not_approved``, and is not asked anything."""
    p = registry.provider()
    if p is None:
        prov: dict = {"status": NOT_CONFIGURED}
    else:
        allowed = not needs_connection(p) or gate.refusal(s, p.spec, mailbox) is None
        trouble = None
        if allowed:
            _hand_key(s, p, mailbox)
            trouble = problem(p)
        prov = {"status": NOT_APPROVED if not allowed else UP if trouble is None else DOWN,
                "provider_id": p.spec.provider_id, "provider_version": p.version,
                "integration_mode": p.spec.integration_mode.value}
        if trouble in PLAIN:
            prov["problem"] = trouble                            # why it is down, when it is no outage (R-171)
    effects = [SYNC_REFUSED] if prov["status"] != UP or store is None else []
    return {"integration_mode": prov.get("integration_mode", INTEGRATION_MODE),
            "state": DEGRADED if effects else OK, "mail_provider": prov,
            "evidence_store": {"status": "configured" if store is not None else NOT_CONFIGURED}, "effects": effects}


def scope_status(s: Session, registry: MailProviderRegistry, store: EvidenceStore | None, owner, scope_id) -> dict:
    """What the owner sees of one active scope's sync: the provider's state, whether a cursor is held, and the
    committed batches' counts. No cursor value, subject, sender or text."""
    scope = _own_active_scope(s, owner, scope_id)
    status = provider_status(s, registry, store, scope.mailbox_ref)
    p = registry.provider()
    pid = p.spec.provider_id if p is not None else None
    cursor = _cursor_row(s, pid, scope.id) if pid else None
    batches = list(s.scalars(select(MailSyncBatch).where(MailSyncBatch.scope_id == scope.id,
                                                         MailSyncBatch.provider_id == pid)
                             .order_by(MailSyncBatch.id))) if pid else []
    recorded = dict(s.execute(select(MailSyncMessage.outcome, func.count()).where(
        MailSyncMessage.provider_id == pid, MailSyncMessage.mailbox_ref == scope.mailbox_ref)
        .group_by(MailSyncMessage.outcome)).tuples().all()) if pid else {}
    last = batches[-1] if batches else None
    return {**status, "scope_id": scope.id, "cursor": "held" if cursor is not None and cursor.cursor else "none",
            "batches": len(batches), "messages_stored": recorded.get("stored", 0),
            "messages_refused": recorded.get("refused", 0),
            "last_batch": None if last is None else {
                "kind": last.kind, "committed_at": last.committed_at, "seen": last.seen, "stored": last.stored,
                "already_present": last.already_present, "refused": last.refused, "conflicts": last.conflicts,
                "out_of_scope": last.out_of_scope}}
