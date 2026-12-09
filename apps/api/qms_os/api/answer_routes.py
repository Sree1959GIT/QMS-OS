"""The cited-answer route (MVP-2; ADR 0009 (d); R-89, R-99). Signed-in humans only (``current_user``: agents and
Telegram principals are refused, as for the document routes); the asker's access set comes from the authenticated
session, never from the question. Answers are read-only and integration mode ``test``; no model is called.

The response is ``Answer.body()``: it holds no request id, so the no-authorised-source reply is byte-equal whether
nothing matched or the matching document is hidden from the asker (R-44)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from ..answers import service as A
from ..models import User
from ..retrieval.contract import RetrievalAdapter
from ..services import access as ACC
from .deps import current_user, get_session, today

router = APIRouter(prefix="/api/v1/answers")


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    historical: bool = False
    as_of: date | None = None

    @model_validator(mode="after")
    def _as_of_needs_historical(self):
        if self.as_of is not None and not self.historical:
            raise ValueError("as_of is only allowed with historical search")
        return self


def retrieval_adapter(request: Request, s: Session = Depends(get_session)) -> RetrievalAdapter:
    """The configured adapter (``app.state.retrieval_adapter``, a factory taking the session; tests only), else
    ``answers.service.default_adapter``."""
    factory = request.app.state.retrieval_adapter
    return factory(s) if factory is not None else A.default_adapter(s)


@router.post("")
def ask(body: QuestionIn, request: Request, u: User = Depends(current_user), s: Session = Depends(get_session),
        d: date = Depends(today), adapter: RetrievalAdapter = Depends(retrieval_adapter)):
    ans = A.answer(s, adapter, ACC.effective_access(s, u), body.question, actor=u, on=d, historical=body.historical,
                   as_of=body.as_of, store=request.app.state.evidence_store)
    return ans.body()
