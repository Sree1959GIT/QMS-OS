"""Delivery of approved outbox rows (MVP-4 slice 7; ADR 0011 (k); R-136 A, R-147). Mode ``simulated``: nothing leaves
the host.

``deliver`` takes one outbox row, locked: a row already delivered is left as it is (a replayed delivery sends nothing
again); a row whose draft is not approved, or whose envelope is not its digest, is refused. Otherwise the sender is
given the row's idempotency key and exact envelope, and the row records the sender's mode, the external message id it
returned and the time, once. ``deliver_pending`` does this for every pending row, oldest first. Delivery is a service
call only: no route, CLI or scheduler runs it in this slice.

**The sender.** ``SimulatedSender`` is the only one, and ``deliver`` refuses any sender whose mode is not
``simulated``. It records the delivery in ``simulated_deliveries`` once per idempotency key, in the caller's
transaction, and returns an external message id derived from the key: the same key always gives the same id, and a key
it has already recorded records nothing new. It opens no connection, and this module imports nothing that could
(``tests/test_drafts.py``). A live sender is not approved anywhere in MVP-4 (R-136 C).
"""
from __future__ import annotations

import hashlib
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import MessageDraft, OutboxMessage, SimulatedDelivery
from ..providers.contract import IntegrationMode
from ..providers.registry import ProviderConfigError
from ..services.common import NotFound, ServiceError, log
from ..timeutil import utcnow

SENDER_SCHEMA = "simulated-sender/1"
PENDING, DELIVERED = "pending", "delivered"


class DeliveryRefused(ServiceError):
    status_code = 409


class Sender(Protocol):
    mode: IntegrationMode

    def send(self, s: Session, *, idempotency_key: str, envelope_json: str, digest: str) -> str:
        """Deliver the envelope once per idempotency key; return the external message id."""
        ...


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SimulatedSender:
    """Records instead of sending (see the module docstring)."""
    mode = IntegrationMode.SIMULATED

    def send(self, s: Session, *, idempotency_key: str, envelope_json: str, digest: str) -> str:
        if _sha(envelope_json) != digest:
            raise DeliveryRefused("the envelope is not the digest it was approved with")
        known = s.scalar(select(SimulatedDelivery).where(SimulatedDelivery.idempotency_key == idempotency_key))
        if known is not None:
            if known.envelope_digest != digest:
                raise DeliveryRefused("this idempotency key was recorded with another envelope")
            return known.external_message_id
        external = "sim-" + _sha(f"{SENDER_SCHEMA}:{idempotency_key}")[:32]
        s.add(SimulatedDelivery(idempotency_key=idempotency_key, external_message_id=external, envelope_digest=digest))
        s.flush()
        return external


def _simulated_only(sender: Sender) -> None:
    if getattr(sender, "mode", None) is not IntegrationMode.SIMULATED:
        raise ProviderConfigError("only the simulated sender exists in MVP-4 (R-136 A): a live sender is not approved")


def deliver(s: Session, sender: Sender, outbox_id: int) -> bool:
    """Deliver one outbox row; ``True`` if it was delivered now, ``False`` if it had been delivered already."""
    _simulated_only(sender)
    ob = s.get(OutboxMessage, outbox_id, with_for_update=True, populate_existing=True) \
        if type(outbox_id) is int else None
    if ob is None:
        raise NotFound("outbox row not found")
    if ob.status == DELIVERED:
        return False
    draft = s.get(MessageDraft, ob.draft_id)
    if draft is None or draft.status != "approved" or draft.decided_by_id != draft.sender_id \
            or ob.approved_by_id != draft.sender_id:
        raise DeliveryRefused("only the outbox row of a draft its person approved is delivered")
    if _sha(ob.envelope_json) != ob.digest:
        raise DeliveryRefused("the outbox row's envelope is not its digest")
    external = sender.send(s, idempotency_key=ob.idempotency_key, envelope_json=ob.envelope_json, digest=ob.digest)
    ob.status, ob.sender_mode, ob.external_message_id, ob.delivered_at = (DELIVERED, sender.mode.value, external,
                                                                          utcnow())
    s.flush()
    log(s, None, "outbox.delivered", "outbox", ob.id, draft_id=ob.draft_id, digest=ob.digest,
        idempotency_key=ob.idempotency_key, external_message_id=external, sender_mode=sender.mode.value)
    return True


def deliver_pending(s: Session, sender: Sender) -> list[int]:
    """Deliver every pending outbox row, oldest first; returns the ids delivered now."""
    _simulated_only(sender)
    pending = list(s.scalars(select(OutboxMessage.id).where(OutboxMessage.status == PENDING)
                             .order_by(OutboxMessage.id)))
    return [i for i in pending if deliver(s, sender, i)]
