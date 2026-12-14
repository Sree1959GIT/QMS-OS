"""The memory store interface and the ``reference`` store (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148). Mode ``test``.

``service.py`` decides every rule (which bank a caller may name, who may write, what may be written) and hands the
store **a bank id it derived itself**; the store only keeps and returns items **within the bank it is given**. Every
method takes that bank id first, and an item of another bank is never returned (``item`` gives ``None``), so a lookup
by item id cannot cross banks even if the service were wrong. A later store (Hindsight, slice 16, gated) sits behind
the same interface; the isolation stays the service's check either way.

``ReferenceStore`` keeps items in the QMS database (``memory_items``, ``memory_item_versions``): SQLite in the tests,
PostgreSQL as the target. ``store_for`` gives it for the store mode ``test`` and refuses every other store mode (a live
memory store needs its own decision). It opens no connection of its own.
"""
from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import MemoryItem, MemoryItemVersion
from ..providers.contract import IntegrationMode
from ..providers.registry import ProviderConfigError

ACTIVE, EXPIRED = "active", "expired"


class MemoryStore(Protocol):
    mode: IntegrationMode

    def add(self, s: Session, bank_id: str, item: MemoryItem) -> MemoryItem: ...

    def item(self, s: Session, bank_id: str, item_id: int, *, lock: bool = False) -> MemoryItem | None: ...

    def items(self, s: Session, bank_id: str, *, active_only: bool) -> list[MemoryItem]: ...

    def record(self, s: Session, bank_id: str, version: MemoryItemVersion) -> MemoryItemVersion: ...

    def versions(self, s: Session, bank_id: str, item_id: int) -> list[MemoryItemVersion]: ...


class ReferenceStore:
    """The ``reference`` store on the QMS database (mode ``test``)."""
    mode = IntegrationMode.TEST
    name = "reference"

    def add(self, s: Session, bank_id: str, item: MemoryItem) -> MemoryItem:
        if item.bank_id != bank_id:
            raise ValueError("an item is added only to the bank it names")
        s.add(item)
        s.flush()
        return item

    def item(self, s: Session, bank_id: str, item_id: int, *, lock: bool = False) -> MemoryItem | None:
        if type(item_id) is not int:
            return None
        q = select(MemoryItem).where(MemoryItem.id == item_id, MemoryItem.bank_id == bank_id)
        if lock:
            q = q.with_for_update()
        return s.scalar(q.execution_options(populate_existing=True))

    def items(self, s: Session, bank_id: str, *, active_only: bool) -> list[MemoryItem]:
        q = select(MemoryItem).where(MemoryItem.bank_id == bank_id)
        if active_only:
            q = q.where(MemoryItem.status == ACTIVE)
        return list(s.scalars(q.order_by(MemoryItem.id)))

    def record(self, s: Session, bank_id: str, version: MemoryItemVersion) -> MemoryItemVersion:
        if self.item(s, bank_id, version.item_id) is None:
            raise ValueError("a version is recorded only for an item of the bank it names")
        s.add(version)
        s.flush()
        return version

    def versions(self, s: Session, bank_id: str, item_id: int) -> list[MemoryItemVersion]:
        return list(s.scalars(select(MemoryItemVersion).join(MemoryItem, MemoryItem.id == MemoryItemVersion.item_id)
                              .where(MemoryItem.bank_id == bank_id, MemoryItemVersion.item_id == item_id)
                              .order_by(MemoryItemVersion.version)))


def store_for(store_mode: str | IntegrationMode = IntegrationMode.TEST) -> MemoryStore:
    """The memory store for ``store_mode``: the ``reference`` store in mode ``test``; anything else is refused."""
    if store_mode != IntegrationMode.TEST:
        raise ProviderConfigError(f"memory store mode {store_mode!r} is not approved: only the 'test' reference store "
                                  "(R-132 A, R-148)")
    return ReferenceStore()
