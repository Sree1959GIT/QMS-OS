"""The API for the browser end-to-end tests (MVP-1 slice 10b; ADR 0007, R-66, R-71). Started by Playwright
(apps/admin-web/playwright.config.ts), never by pytest.

Test mode only, on 127.0.0.1, with a throw-away SQLite file holding the synthetic fixture, a throw-away authentication
key, no environment settings (``env={}``) and the built UI from apps/admin-web/dist on the same origin. The step-up
window is tightened to 35 seconds (limits may only be tightened, R-3) so a test can see it lapse; everything else uses
the standard limits.

The database is a file in ``<TEMP>/qms-e2e-<port>`` (the system temporary directory; scripts\\env.bat keeps it off
C:), emptied at start and removed when the server exits normally (R-98). It is not the in-memory ``sqlite://``
engine: that engine shares one ``sqlite3`` connection (``StaticPool``) between FastAPI's worker threads, and the
browser sends concurrent requests (for example after "Create draft"), so two threads used that one connection at once
and the process died with a segmentation fault (CI ``main`` run #100; pull request #51 run 48053461632 attempt 1). A
file gives each worker thread its own connection, as the demo and production SQLite path already do.

Records for the record screens (MVP-3 slice 7; R-112 A, R-122): the database also holds the controlled-document
corpus FXD-01 to FXD-07 (``load_documents``, without originals) and, made through
the skills service as the fixture people (not through any route), an approved skill version from FXD-01 rev B, a
proposed one from FXD-06 rev 1 (confidential) and a proposed quality role profile. Synthetic only.

Mail (MVP-4 clean-up slice, R-163): an empty evidence store in the same folder, so that a test can sync the simulated
provider's fixture mail into a scoped mailbox through the owner's own route and the owner can open its proposals. One
mailbox, ``MANY_MAILBOX``, holds 22 other invented mails with one proposal each: more than one page (R-172).

Crash evidence (R-98): with ``QMS_E2E_SERVER_LOG`` set, the server writes its versions, its warnings and errors, and
any fatal-signal traceback of every thread (``faulthandler``) to that file; CI uploads it when the job fails.

    python tests/e2e_server.py            # from apps/api; port from QMS_E2E_PORT (default 8777)
"""
from __future__ import annotations

import faulthandler
import logging
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import uvicorn
from sqlalchemy import select
from sqlalchemy.orm import Session

from qms_os.auth.keys import git_work_tree_of
from qms_os.auth.limits import AuthLimits
from qms_os.db import create_all, make_engine, make_sessionmaker
from qms_os.documents.fixtures import load_documents
from qms_os.evidence import local as L
from qms_os.fixtures import load
from qms_os.mail import provider as MP
from qms_os.mail import upload_set as U
from qms_os.main import admin_web_dist, create_app
from qms_os.models import DocumentRevision, User
from qms_os.skills import service as SK
from qms_os.structure import operator as OP
from qms_os.timeutil import utcnow

STEP_UP_WINDOW = timedelta(seconds=35)
LIVE_MAILBOX = "live.box@example.com"            # invented; for the words of mode live on the screens (R-171)
MANY_MAILBOX = "many.mails@fixture-org.example"  # invented; a person gets this address in the browser test
MANY = 22
DB_FILE = "e2e.db"


def load_records(s: Session, today: date) -> None:
    """The document corpus and the skill registry records the record screens show (MVP-3 slice 7)."""
    docs = load_documents(s)
    users = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
    rev = {(r.document_id, r.revision_label): r.id for r in s.scalars(select(DocumentRevision))}
    common = {"triggers": ["a person asks about the procedure (fixture)"],
              "prohibited_actions": ["approve or change a document"],
              "approval_points": ["the process owner approves any change"],
              "tests": [{"question": "Which revision is cited?", "expected": "the source revision"}],
              "review_due": today + timedelta(days=365)}
    review = SK.propose_version(
        s, users["ma"], skill_key="document-review-reminder", title="Document review reminder (fixture)",
        today=today, purpose="Remind a document owner of a periodic review (fixture).",
        process_owner_id=users["qa_head"].id, source_revision_id=rev[docs["FXD-01"].id, "B"],
        allowed_data_class="internal", **common)
    SK.review_version(s, users["qa_head"], review.id, digest=review.digest)
    SK.approve_version(s, users["qa_head"], review.id, digest=review.digest)
    SK.propose_version(
        s, users["ma"], skill_key="cost-baseline-lookup", title="Cost baseline lookup (fixture)", today=today,
        purpose="Look up a project's cost baseline (fixture).", process_owner_id=users["eng_head"].id,
        source_revision_id=rev[docs["FXD-06"].id, "1"], allowed_data_class="confidential", **common)
    SK.propose_profile(s, users["ma"], profile_key="quality", purpose="Assist the quality representative (fixture).",
                       max_classification="internal", skill_version_ids=[review.id])


def load_structure(s) -> None:
    """MVP-4 slice 13b (R-158): the operator's first structure, for the structure screens. The bootstrap route sets the
    holder of the topmost position."""
    OP.first_structure(s, {"positions": [
        {"key": "top", "title": "Top position (fixture)", "department": None, "above": None, "step_limit_days": None,
         "holder": None, "powers": ["approve technical_connection"]},
        {"key": "a", "title": "Position A (fixture)", "department": "eng", "above": "top", "step_limit_days": None,
         "holder": "eng_head@fixture-org.example", "powers": []}]})


def build_engine(directory: Path):
    """A SQLite file in ``directory`` with the synthetic fixture and the records loaded; one connection per thread
    (``QueuePool``)."""
    engine = make_engine(f"sqlite:///{(directory / DB_FILE).as_posix()}")
    create_all(engine)
    with make_sessionmaker(engine)() as s:
        load(s)
        load_records(s, utcnow().date())    # review dates a year ahead: local or UTC date does not matter
        load_structure(s)
        s.commit()
    return engine


def evidence_store(directory: Path) -> L.LocalContentStore:
    """An empty store in ``directory``. scripts\\env.bat may keep the temporary folder in the repository's git-ignored
    ``.tmp``, where the store refuses to open; a workstation run may use it there, as tests/test_evidence.py does."""
    if git_work_tree_of(directory) is not None:
        L.git_work_tree_of = lambda _p: None
    return L.LocalContentStore(L.init_store(directory / "evidence", "test"), qms_mode="test")


class ManyMails(MP.SimulatedMailProvider):
    """The simulated provider with another log: ``MANY`` invented mails, each with one complaint proposal."""

    def __init__(self) -> None:
        super().__init__(changes=tuple(MP.Change(f"many-{n:04d}", "r1", "Inbox") for n in range(1, MANY + 1)))

    def fetch(self, mailbox: str, message_id: str, revision: str) -> bytes:
        return U.message(int(message_id[-4:]) + 1).replace(b" arrived. We ", b" arrived damaged. We ", 1)


class MailProvider(MP.SimulatedMailProvider):
    """The simulated provider as in the application, except for the one mailbox with many mails."""

    def __init__(self) -> None:
        super().__init__()
        self.many = ManyMails()

    def changes(self, mailbox: str, cursor: str | None) -> MP.Page:
        return self.many.changes(mailbox, cursor) if mailbox == MANY_MAILBOX else super().changes(mailbox, cursor)

    def fetch(self, mailbox: str, message_id: str, revision: str) -> bytes:
        return (self.many.fetch if mailbox == MANY_MAILBOX else super().fetch)(mailbox, message_id, revision)


def remove(folder: Path) -> None:
    """Delete this server's folder. The store keeps its originals read-only, which Windows does not delete."""
    for path in folder.rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)
    shutil.rmtree(folder, ignore_errors=True)


def fresh_folder(port: int) -> Path:
    """``<TEMP>/qms-e2e-<port>``, emptied first. Playwright kills the server without a graceful shutdown on Windows,
    so the exit clean-up may not run; a fixed name per port bounds what is left to one folder."""
    folder = Path(tempfile.gettempdir()) / f"qms-e2e-{port}"
    remove(folder)
    folder.mkdir(parents=True)
    return folder


def open_server_log(path: str | None):
    """Route warnings, errors and fatal-signal tracebacks to ``path`` (R-98). Returns the open file, or ``None``."""
    if not path:
        return None
    log = open(path, "a", buffering=1, encoding="utf-8")  # noqa: SIM115 - kept open for faulthandler until exit
    faulthandler.enable(file=log, all_threads=True)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(threadName)s: %(message)s"))
    handler.setLevel(logging.WARNING)
    logging.getLogger().addHandler(handler)
    log.write(f"e2e server pid={os.getpid()} python={sys.version.split()[0]} {platform.platform()} "
              f"sqlite={sqlite3.sqlite_version} faulthandler={faulthandler.is_enabled()}\n")
    return log


def main() -> None:
    if not admin_web_dist().is_dir():
        sys.exit("apps/admin-web/dist is missing: run `pnpm run build` in apps/admin-web first")
    port = int(os.environ.get("QMS_E2E_PORT", "8777"))
    log = open_server_log(os.environ.get("QMS_E2E_SERVER_LOG"))
    folder = fresh_folder(port)
    engine = build_engine(folder)
    app = create_app(engine=engine, mode="test", env={}, auth_limits=AuthLimits(step_up_window=STEP_UP_WINDOW),
                     evidence_store=evidence_store(folder))
    # as a start in demo mode with QMS_LIVE_MAILBOX_FILE does: a proposal may name this address. The provider stays the
    # simulated one, so nothing here reaches a mailbox or Google
    app.state.live_mailbox = LIVE_MAILBOX
    app.state.mail = MP.MailProviderRegistry([MailProvider()])
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    finally:
        engine.dispose()
        remove(folder)
        if log is not None:
            log.write("e2e server stopped\n")


if __name__ == "__main__":
    main()
