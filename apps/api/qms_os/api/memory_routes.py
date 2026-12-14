"""Memory bank routes (MVP-4 slice 8; ADR 0011 (g); R-132 A, R-148). Mode ``test`` (the ``reference`` store); synthetic.

Every bank route names a bank in its path; the service compares it with the caller's own bank, which it derives from
the tenant, the person and the person's role. The caller's own bank is read and written, the shared lessons bank only
read; **any other bank id is the 404 of a missing bank, with no content**.

- ``GET /api/v1/memory/banks``: the caller's own bank id and the shared bank id.
- ``GET /api/v1/memory/banks/{bank_id}/recall``: the current text of every active item the caller may see.
- ``GET /api/v1/memory/banks/{bank_id}/items`` and ``.../items/{item_id}``: every item, active or expired; one item with
  every version.
- ``POST /api/v1/memory/banks/{bank_id}/items``: the person writes an item to their own bank.
- ``POST .../items/{item_id}/correct``, ``.../expire`` and ``.../restore``: the person, on their own bank, with the
  item's ``expected_version`` and ``digest`` as read.
- ``POST /api/v1/memory/lessons``, ``GET /api/v1/memory/lessons`` and ``.../lessons/{lesson_id}``: a proposed change to
  the shared bank, and the proposals the caller may read (proposer and reviewers).
- ``POST /api/v1/memory/lessons/{lesson_id}/approve`` and ``.../reject``: a reviewer, with a fresh step-up
  (``step_up_user``), not the proposer, decides the exact proposal (its ``digest``).

Agents and channel principals are refused on every route before the service is reached (R-48): an agent uses memory
only through the service (``memory/service.py``). No route deletes or searches.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from ..memory import service as MS
from ..models import User
from .deps import DB_SESSION, current_user, step_up_user

router = APIRouter(prefix="/api/v1/memory")
BANK = "/banks/{bank_id}"
ITEM = BANK + "/items/{item_id}"


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(max_length=32)
    ref: str = Field(max_length=64)


class ItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(max_length=16)
    text: str = Field(max_length=MS.TEXT_LIMIT * 2)
    classification: str = Field(max_length=16)
    source: SourceIn | None = None


class CorrectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt                      # a bool, text or float is not a version
    digest: str = Field(min_length=64, max_length=64)
    text: str = Field(max_length=MS.TEXT_LIMIT * 2)
    classification: str = Field(max_length=16)
    source: SourceIn | None = None


class StatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt
    digest: str = Field(min_length=64, max_length=64)


class LessonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "correct", "expire", "restore"]
    item_id: StrictInt | None = None
    item_digest: str | None = Field(default=None, min_length=64, max_length=64)
    text: str | None = Field(default=None, max_length=MS.TEXT_LIMIT * 2)
    classification: str | None = Field(default=None, max_length=16)
    source: SourceIn | None = None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(min_length=64, max_length=64)


def _source(body) -> dict | None:
    return None if body.source is None else body.source.model_dump()


@router.get("/banks")
def my_banks(u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.banks(s, u)


@router.get(BANK + "/recall")
def recall(bank_id: str, u: User = Depends(current_user), s: Session = DB_SESSION):
    return [MS.item_row(i) for i in MS.recall(s, u, bank_id)]


@router.get(BANK + "/items")
def list_items(bank_id: str, u: User = Depends(current_user), s: Session = DB_SESSION):
    return [MS.item_row(i) for i in MS.items(s, u, bank_id)]


@router.post(BANK + "/items")
def write_item(bank_id: str, body: ItemIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.item_row(MS.write(s, u, bank_id, kind=body.kind, text=body.text, classification=body.classification,
                                source=_source(body)))


@router.get(ITEM)
def get_item(bank_id: str, item_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    item = MS.require_item(s, u, bank_id, item_id)
    return {**MS.item_row(item), "versions": [MS.version_row(v) for v in MS.versions(s, u, bank_id, item_id)]}


@router.post(ITEM + "/correct")
def correct_item(bank_id: str, item_id: int, body: CorrectIn, u: User = Depends(current_user),
                 s: Session = DB_SESSION):
    return MS.item_row(MS.correct(s, u, bank_id, item_id, expected_version=body.expected_version, digest=body.digest,
                                  text=body.text, classification=body.classification, source=_source(body)))


@router.post(ITEM + "/expire")
def expire_item(bank_id: str, item_id: int, body: StatusIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.item_row(MS.expire(s, u, bank_id, item_id, expected_version=body.expected_version, digest=body.digest))


@router.post(ITEM + "/restore")
def restore_item(bank_id: str, item_id: int, body: StatusIn, u: User = Depends(current_user),
                 s: Session = DB_SESSION):
    return MS.item_row(MS.restore(s, u, bank_id, item_id, expected_version=body.expected_version, digest=body.digest))


@router.post("/lessons")
def propose_lesson(body: LessonIn, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.lesson_row(MS.propose_lesson(s, u, action=body.action, item_id=body.item_id,
                                           item_digest=body.item_digest, text=body.text,
                                           classification=body.classification, source=_source(body)))


@router.get("/lessons")
def list_lessons(u: User = Depends(current_user), s: Session = DB_SESSION):
    return [MS.lesson_row(p) for p in MS.lessons(s, u)]


@router.get("/lessons/{lesson_id}")
def get_lesson(lesson_id: int, u: User = Depends(current_user), s: Session = DB_SESSION):
    return MS.lesson_row(MS.require_lesson(s, u, lesson_id))


@router.post("/lessons/{lesson_id}/approve")
def approve_lesson(lesson_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return MS.lesson_row(MS.approve_lesson(s, u, lesson_id, digest=body.digest))


@router.post("/lessons/{lesson_id}/reject")
def reject_lesson(lesson_id: int, body: DecisionIn, u: User = Depends(step_up_user), s: Session = DB_SESSION):
    return MS.lesson_row(MS.reject_lesson(s, u, lesson_id, digest=body.digest))
