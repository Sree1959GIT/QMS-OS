"""Invented records for the local demo (``python -m qms_os.seed --full``; ``docs/DEMO.md``, R-183). Synthetic only.

Every record is made by the service that makes it in the application, in the order and by the people its rules demand:
the structure by the operator's function, a document by the head of its department, its approval by the Quality Manager,
each step of a complaint by the person the step is for. Nothing here changes a rule or writes a record past one; what a
rule refuses stops the seed. The people are those of ``qms_os/fixtures.py``; no account, no permission of a person, no
mailbox scope and no connection is made here: these need a signed-in admin (``docs/DEMO.md`` shows them by hand).

This package is not part of the application: only ``qms_os/seed.py`` imports it, and only for ``--full``, so the routes
stay the one door of the application to complaints and message drafts (``tests/test_demo_full.py``).

The one thing written directly is the table of what each role may read of documents (``document_grants``, R-93): no
service or screen makes it, and without it nobody reads a document. It is the same table as for the test documents.

The audit trail of these records says ``human`` and ``cli``: the services accept a person only, and the channel tells
that no browser was used. The same day gives the same records; only moments in time differ. Three kinds of dates count
from the day of the run: the due dates, the last day of the deputy, and the moments themselves.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from qms_os.auth.keys import git_work_tree_of
from qms_os.complaints import service as C
from qms_os.documents import service as D
from qms_os.documents.fixtures import GRANTS, NOTE
from qms_os.drafts import service as DS
from qms_os.evidence.local import EVIDENCE_ENV, LocalContentStore
from qms_os.evidence.service import store_object
from qms_os.fixtures import MAIL_DOMAIN
from qms_os.mail.live import LIVE_MAILBOX_ENV, LIVE_PROVIDER_ENV
from qms_os.models import Capa, Complaint, DocumentGrant, DocumentRevision, User
from qms_os.policy import Mode
from qms_os.structure import operator as OP

APPROVE, PROPOSE = "approve technical_connection", "propose technical_connection"
DEPUTY_DAYS = 90
CUSTOMER = "buyer.a@customer-a.example"

# key, title, department, above, holder, powers; the Quality Manager reports to the topmost position (R-159)
POSITIONS: tuple[tuple[str, str, str | None, str | None, str | None, tuple[str, ...]], ...] = (
    ("top", "Managing Director (fixture)", None, None, "md", (APPROVE,)),
    ("quality", "Quality Manager (fixture)", "qa", "top", "ma", ()),
    ("inspection", "Head of Quality Inspection (fixture)", "qa", "quality", "qa_head", ()),
    ("engineering", "Head of Engineering (fixture)", "eng", "top", "eng_head", ()),
    ("sales", "Head of Sales (fixture)", "mkt", "top", "mkt_head", ()),
    ("purchasing", "Head of Purchasing (fixture)", "pur", "top", "pur_head", ()),
    ("warehouse", "Warehouse Supervisor (fixture)", "pur", "purchasing", None, ()),
    ("it", "IT Administrator (fixture)", "ita", "top", "it_head", (PROPOSE,)),
)
LIMITS = {"step_limit_days": 3, "use_limit_days": 7, "working_week": "1111100", "time_zone": "UTC"}


# ---------- before anything is written ----------

def refusal(mode: Mode, env: Mapping[str, str] | None = None) -> str | None:
    """Why ``--full`` may not run here, or None. It reads settings and looks into one folder; it changes nothing."""
    env = os.environ if env is None else env
    if mode is not Mode.DEMO:
        return f"--full is for demo mode only (QMS_MODE is {mode.value})"
    for name in (LIVE_MAILBOX_ENV, LIVE_PROVIDER_ENV):
        if name in env:
            return f"--full is for invented mail only: unset {name}"
    raw = env.get(EVIDENCE_ENV, "").strip()
    if not raw:
        return f"--full stores two invented documents: set {EVIDENCE_ENV} to an empty folder"
    folder = Path(raw)
    if not folder.is_absolute() or not folder.is_dir():
        return f"{EVIDENCE_ENV} must be the absolute path of a folder that exists"
    if git_work_tree_of(folder) is not None:
        return f"{EVIDENCE_ENV} must be outside every Git work tree"
    if any(folder.iterdir()):
        return f"the folder of {EVIDENCE_ENV} is not empty, and the seed never empties one: name a new, empty folder"
    return None


# ---------- the records ----------

def load_full(s: Session, users: dict[str, User], store: LocalContentStore, today: date) -> None:
    """Everything, into a database that holds the base fixture and nothing else."""
    _structure(s, today)
    s.info.update(actor_kind="human", channel="cli")          # the operator's function left its own there
    procedure = _documents(s, users, store)
    _complaints(s, users, procedure, today)
    _drafts(s, users)


def _structure(s: Session, today: date) -> None:
    OP.first_structure(s, {"limits": LIMITS, "positions": [
        {"key": key, "title": title, "department": department, "above": above, "step_limit_days": None,
         "holder": None if holder is None else f"{holder}@{MAIL_DOMAIN}", "powers": list(powers)}
        for key, title, department, above, holder, powers in POSITIONS]})
    OP.add_deputy(s, f"eng_head@{MAIL_DOMAIN}", None, (today + timedelta(days=DEPUTY_DAYS)).isoformat())


def _document(s: Session, store: LocalContentStore, author: User, *, ref: str, title: str, text: str,
              effective: date) -> DocumentRevision:
    """Revision 1 of a new document of the author's own department, submitted: it waits for somebody else's approval."""
    assert author.department_id is not None
    original, _ = store_object(s, store, data=f"# {title}\n\n{NOTE}\n\n{text}\n".encode(), mime="text/markdown",
                               owner_id=author.id, classification="internal", synthetic=True, actor=author)
    doc = D.create_document(s, author, doc_ref=ref, title=title, owning_department_id=author.department_id,
                            classification="internal")
    r = D.create_revision(s, author, doc.id, revision_label="1", evidence_sha256=original.sha256,
                          classification="internal", effective_date=effective)
    return D.submit_revision(s, author, r.id)


def _documents(s: Session, users: dict[str, User], store: LocalContentStore) -> DocumentRevision:
    for role, ceiling in GRANTS.items():
        s.add(DocumentGrant(role=role, max_classification=ceiling))
    s.flush()
    procedure = _document(
        s, store, users["qa_head"], ref="DEMO-01", title="Handling of customer complaints (fixture)",
        text="Each complaint gets an owner within two working days. The owner proposes an action, somebody else "
             "approves it, and a third person checks whether it helped.", effective=date(2026, 1, 15))
    assert procedure.submitted_digest is not None
    D.approve_revision(s, users["ma"], procedure.id, digest=procedure.submitted_digest)
    _document(s, store, users["eng_head"], ref="DEMO-02", title="Torque check at the test rig (fixture)",
              text="Check the torque of all eight bolts before each test run and write the values down.",
              effective=date(2027, 2, 1))
    return procedure


def _complaints(s: Session, users: dict[str, User], procedure: DocumentRevision, today: date) -> None:
    """Five complaints in five states and one CAPA. All are registered by the Head of Sales; the Quality Manager names
    the owners, approves and closes; an auditor who is neither owner nor approver verifies."""
    ma = users["ma"]

    def register(summary: str, detail: str) -> Complaint:
        return C.register(s, users["mkt_head"], summary=f"{summary} (fixture)", detail=detail,
                          evidence=[{"kind": "document_revision", "ref_id": procedure.id}])

    def step(item: Complaint | Capa, who: User, action: str, **fields: Any) -> None:
        kind = (C.COMPLAINT if isinstance(item, Complaint) else C.CAPA).name
        C.transition(s, who, kind, item.id, action, expected_version=item.version,
                     digest=C.record_digest(s, kind, item), today=today, fields=fields)

    def propose(item: Complaint | Capa, owner: User, proposal: str, days: int) -> None:
        step(item, ma, "triage", owner_id=owner.id)
        step(item, owner, "propose", proposal=proposal, due_date=today + timedelta(days=days))

    def submit(item: Complaint | Capa, owner: User, proposal: str, days: int) -> None:
        propose(item, owner, proposal, days)
        step(item, owner, "check_evidence")
        step(item, owner, "submit")

    register("Delivery note names the wrong article",                                                # detected
             "The customer received the right gaskets, but the delivery note names another article.")

    bolts = register("Two bolts were loose on arrival",                                              # human_review
                     "The customer found two loose bolts on a test rig and tightened them.")
    submit(bolts, users["eng_head"], "Check the torque of all bolts before the rig leaves the hall.", 14)

    tubes = register("Ten tubes were 5 mm too short",                                                # executed
                     "The customer measured ten tubes that are 5 mm shorter than ordered.")
    submit(tubes, users["pur_head"], "Send ten new tubes and measure every incoming lot of this supplier.", 21)
    step(tubes, ma, "approve")
    step(tubes, users["pur_head"], "execute", note="New tubes were sent; the last three lots were measured.")

    box = register("A box was wet inside",                                                           # closed
                   "One of four boxes was wet inside. The parts were not damaged.")
    submit(box, users["eng_head"], "Pack the parts in a closed bag.", 10)
    step(box, ma, "approve")
    step(box, users["eng_head"], "execute", note="Closed bags are used since this delivery.")
    step(box, users["qa_auditor"], "verify", note="Four later deliveries were checked: all dry.")
    step(box, ma, "close")

    late = register("Third late delivery in two months",                                             # proposed
                    "The customer waited four days longer than promised, for the third time.")
    propose(late, users["pur_head"], "Order the raw material two weeks earlier.", 30)
    step(late, ma, "raise_capa", summary="Raw material arrives too late (fixture)",
         detail="Three late deliveries have the same cause: the order for raw material goes out too late.")
    (capa,) = C.capas_of(s, late)
    propose(capa, users["pur_head"], "Agree on a fixed stock of raw material with the supplier.", 60)


def _drafts(s: Session, users: dict[str, User]) -> None:
    author = users["mkt_head"]
    DS.create(s, author, recipients=[CUSTOMER], subject="Your ten tubes (fixture)", attachments=[],
              body="Dear customer,\n\nten new tubes are on their way to you. We are sorry for the trouble.\n\n"
                   "Kind regards,\nHead of Sales")
    old = DS.create(s, author, recipients=[CUSTOMER], subject="Your late delivery (fixture)", attachments=[],
                    body="Dear customer,\n\nyour delivery will be late again.\n\nKind regards,\nHead of Sales")
    DS.discard(s, author, old.id, expected_version=old.version, digest=DS.digest(old))
