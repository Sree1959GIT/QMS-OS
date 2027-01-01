"""``python -m qms_os.seed --full`` (R-183): what it refuses, what it makes, who sees it, and that the seed without it
is what it was. Synthetic only; each test seeds a SQLite file and a folder of originals of its own."""
from __future__ import annotations

import ast
import re
import sys
from datetime import date
from pathlib import Path

import pytest
from conftest import _As, user_ids
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, Text, TypeDecorator, cast, select

import qms_os
from qms_os import models as M
from qms_os import seed
from qms_os.auth.testing import TestIdentityProvider
from qms_os.complaints import service as C
from qms_os.db import Base, create_all, make_engine, make_sessionmaker
from qms_os.documents.service import contributors
from qms_os.evidence.local import LocalContentStore
from qms_os.fixtures import load
from qms_os.knowledge.store import KnowledgeBase
from qms_os.main import create_app
from qms_os.policy import PolicyConfigError, load_context
from qms_os.services import program as PS

TABLES = [*Base.metadata.sorted_tables, *KnowledgeBase.metadata.sorted_tables]
# the tables that --full fills and the plain seed leaves empty: no account, permission, scope or connection among them
FILLED = {"audit_events", "capas", "complaint_evidence", "complaints", "document_grants", "document_revision_approvals",
          "document_revisions", "documents", "evidence_objects", "message_draft_actions", "message_drafts",
          "org_position_deputies", "org_position_holders", "org_position_powers", "org_positions",
          "org_reporting_lines", "org_structure", "work_item_transitions"}


class Place:
    def __init__(self, folder: Path, monkeypatch):
        folder.mkdir()
        self.db, self.originals, self.patch = folder / "demo.db", folder / "originals", monkeypatch
        self.originals.mkdir()
        monkeypatch.setenv("QMS_MODE", "demo")
        monkeypatch.setenv("QMS_DATABASE_URL", f"sqlite:///{self.db.as_posix()}")
        monkeypatch.setenv("QMS_EVIDENCE_DIR", str(self.originals))

    def seed(self, *args: str) -> None:
        self.patch.setattr(sys, "argv", ["qms_os.seed", *args])
        seed.main()

    def engine(self):
        return make_engine(f"sqlite:///{self.db.as_posix()}")

    def rows(self) -> dict[str, list]:
        engine = self.engine()
        try:
            return rows(engine)
        finally:
            engine.dispose()

    def files(self) -> dict[str, bytes]:
        return {p.relative_to(self.originals).as_posix(): p.read_bytes()
                for p in self.originals.rglob("*") if p.is_file()}


def _moment(column) -> bool:
    kind = column.type.impl if isinstance(column.type, TypeDecorator) else column.type
    return isinstance(kind, DateTime)


def rows(engine) -> dict[str, list]:
    """Every row of every table as stored, without the moments in time; the empty tables left out."""
    out = {}
    with engine.connect() as c:
        for t in TABLES:
            kept = [cast(col, Text) for col in t.columns if not _moment(col)]
            found = c.execute(select(*kept).order_by(*t.primary_key.columns)).all()
            if found:
                out[t.name] = [tuple(r) for r in found]
    return out


@pytest.fixture
def place(tmp_path, monkeypatch) -> Place:
    return Place(tmp_path / "one", monkeypatch)


# ---------- refusals ----------

def _not_empty(p: Place, tmp: Path) -> None:
    (p.originals / "kept.txt").write_text("not the seed's", encoding="utf-8")


def _in_a_work_tree(p: Place, tmp: Path) -> None:
    (tmp / "tree" / ".git").mkdir(parents=True)
    (tmp / "tree" / "originals").mkdir()
    p.patch.setenv("QMS_EVIDENCE_DIR", str(tmp / "tree" / "originals"))


@pytest.mark.parametrize("change, expected", [
    (lambda p, tmp: p.patch.setenv("QMS_MODE", "test"), "demo mode only"),
    (lambda p, tmp: p.patch.setenv("QMS_MODE", "operational"), "set QMS_MODE=demo"),
    (lambda p, tmp: p.patch.setenv("QMS_DATABASE_URL", "postgresql+psycopg://u@127.0.0.1:1/demo"), "SQLite"),
    (lambda p, tmp: p.patch.delenv("QMS_EVIDENCE_DIR"), "set QMS_EVIDENCE_DIR"),
    (lambda p, tmp: p.patch.setenv("QMS_EVIDENCE_DIR", " "), "set QMS_EVIDENCE_DIR"),
    (lambda p, tmp: p.patch.setenv("QMS_EVIDENCE_DIR", str(tmp / "missing")), "a folder that exists"),
    (lambda p, tmp: p.patch.setenv("QMS_EVIDENCE_DIR", "originals"), "absolute path"),
    (_not_empty, "not empty"),
    (_in_a_work_tree, "Git work tree"),
    (lambda p, tmp: p.patch.setenv("QMS_LIVE_MAILBOX_FILE", str(tmp / "box.txt")), "QMS_LIVE_MAILBOX_FILE"),
    (lambda p, tmp: p.patch.setenv("QMS_LIVE_MAIL_PROVIDER", "off"), "QMS_LIVE_MAIL_PROVIDER"),
], ids=["test", "operational", "postgresql", "no-folder", "blank-folder", "missing-folder", "relative-folder",
        "folder-not-empty", "work-tree", "live-mailbox", "live-provider"])
def test_a_refusal_changes_neither_the_database_nor_the_folder(place, tmp_path, change, expected):
    place.seed()
    change(place, tmp_path)
    before = place.db.read_bytes(), place.files(), sorted(tmp_path.rglob("*"))
    with pytest.raises((SystemExit, PolicyConfigError), match=expected) as refused:
        place.seed("--full")
    assert not isinstance(refused.value, SystemExit) or refused.value.code not in (0, None)
    assert (place.db.read_bytes(), place.files(), sorted(tmp_path.rglob("*"))) == before


def test_full_and_demo_together_are_refused(place):
    """In the --demo programme one person proposes and approves."""
    with pytest.raises(SystemExit) as refused:
        place.seed("--demo", "--full")
    assert refused.value.code == 2
    assert not place.db.exists() and place.files() == {}


def test_a_second_run_is_refused_until_the_folder_is_a_new_one(place):
    place.seed("--full")
    before = place.db.read_bytes(), place.files()
    with pytest.raises(SystemExit, match="not empty"):
        place.seed("--full")
    assert (place.db.read_bytes(), place.files()) == before


# ---------- without --full ----------

@pytest.mark.parametrize("args", [(), ("--demo",)], ids=["plain", "demo"])
def test_without_full_the_seed_is_what_it_was(place, args):
    place.patch.setitem(sys.modules, "qms_demo", None)            # importing it now fails
    place.seed(*args)
    plain = make_engine("sqlite://")
    create_all(plain)
    with make_sessionmaker(plain)() as s:
        users = load(s)
        if args:
            ctx, today = load_context("demo"), date.today()                                    # noqa: DTZ011
            PS.approve_program(s, users["ma"], PS.create_program(s, users["ma"], 2026, ctx, today).id, ctx, today)
        s.commit()
    assert place.rows() == rows(plain)
    assert place.files() == {}
    plain.dispose()


# ---------- with --full ----------

def test_the_same_run_gives_the_same_data_except_times(tmp_path, monkeypatch):
    found = []
    for name in ("one", "two"):
        p = Place(tmp_path / name, monkeypatch)
        p.seed("--full")
        found.append((p.rows(), p.files()))
    assert found[0] == found[1]


def test_it_fills_these_tables_only_and_makes_no_account_permission_scope_or_connection(place):
    place.seed("--full")
    full = place.rows()
    plain = make_engine("sqlite://")
    create_all(plain)
    with make_sessionmaker(plain)() as s:
        load(s)
        s.commit()
    before = rows(plain)
    plain.dispose()
    assert {t for t in full if full[t] != before.get(t)} == FILLED
    assert not FILLED & set(before)
    text = repr(full) + "".join(b.decode() for b in place.files().values())
    assert all(a.endswith(".example") for a in re.findall(r"[\w.+-]+@[\w.-]+\w", text))


@pytest.fixture
def seen(place):
    place.seed("--full")
    engine = place.engine()
    store = LocalContentStore(place.originals, qms_mode="test")
    client = TestClient(create_app(engine=engine, today=date.today, mode="test", evidence_store=store,
                                   identity_provider=TestIdentityProvider()))
    people = user_ids(engine)

    def ask(who: str, path: str):
        return _As(client, {TestIdentityProvider.header: str(people[who])}).get(f"/api/v1/{path}")
    yield ask
    engine.dispose()


LISTS = {
    "documents": {"ma": [1, 2], "md": [1, 2], "qa_head": [1, 2], "eng_head": [1, 2], "viewer": []},
    # the Quality Manager, top management and the person who registered them: all; owners: their own; a trained auditor:
    # what waits for a check, and what they checked
    "complaints": {"ma": [1, 2, 3, 4, 5], "md": [1, 2, 3, 4, 5], "mkt_head": [1, 2, 3, 4, 5], "eng_head": [2, 3, 4],
                   "pur_head": [3, 5], "qa_head": [3], "qa_auditor": [3, 4], "it_head": [3], "untrained_auditor": [],
                   "eng_pm": [], "viewer": []},
    "capas": {"ma": [1], "md": [1], "pur_head": [1], "mkt_head": [], "qa_head": [], "viewer": []},
    "message-drafts": {"mkt_head": [1, 2], "ma": [], "md": [], "qa_head": [], "viewer": []},
}


def test_each_list_shows_its_records_to_the_right_people_and_nothing_to_the_others(seen):
    for path, expected in LISTS.items():
        assert {who: [r["id"] for r in seen(who, path).json()] for who in expected} == expected, path
    assert {r["id"]: r["status"] for r in seen("ma", "complaints").json()} == {
        1: "detected", 2: "human_review", 3: "executed", 4: "closed", 5: "proposed"}
    assert [r["status"] for r in seen("ma", "capas").json()] == ["proposed"]
    assert [r["status"] for r in seen("mkt_head", "message-drafts").json()] == ["draft", "discarded"]
    for path in ("documents/1", "complaints/1", "capas/1", "message-drafts/1"):
        assert seen("viewer", path).status_code == 404, path

    def revisions(who: str, document: int):
        return [(r["status"], r["submitted"]) for r in seen(who, f"documents/{document}").json()["revisions"]]
    assert revisions("ma", 1) == [("approved", False)] and revisions("ma", 2) == [("draft", True)]
    assert revisions("qa_head", 2) == []                         # a draft is for its author and who may approve it
    original = seen("qa_head", "documents/1").json()["revisions"][0]["evidence_sha256"]
    assert "Handling of customer complaints" in seen("qa_head", f"evidence/{original}/content").text


def test_the_structure_has_limits_and_a_deputy_and_shows_each_holder_their_own_line(seen):
    top = seen("md", "org/structure").json()
    assert (len(top["positions"]), top["limits"]["working_week"]) == (8, "1111100")
    titles = {p["title"]: p for p in top["positions"]}
    assert titles["Managing Director (fixture)"]["deputies"]
    assert titles["Warehouse Supervisor (fixture)"]["holder"] is None
    own = [p["title"] for p in seen("qa_head", "org/structure").json()["positions"]]
    assert own == ["Managing Director (fixture)", "Quality Manager (fixture)", "Head of Quality Inspection (fixture)"]
    assert seen("viewer", "org/structure").status_code in (403, 404)


def test_nobody_approved_their_own_proposal(place):
    place.seed("--full")
    engine = place.engine()
    with make_sessionmaker(engine)() as s:
        approvals = list(s.scalars(select(M.DocumentRevisionApproval)))
        assert len(approvals) == 1
        for a in approvals:
            assert a.approver_id not in contributors(s, s.get(M.DocumentRevision, a.revision_id))
        decided = 0
        for kind, model in (("complaint", M.Complaint), ("capa", M.Capa)):
            for item in s.scalars(select(model)):
                by = {t.action: t.actor_id for t in C.transitions_of(s, kind, item)}
                for action in {"approve", "verify", "close"} & set(by):
                    assert by[action] not in (by["propose"], item.owner_id), (kind, item.id, action)
                    decided += 1
                assert "verify" not in by or by["verify"] != by["approve"]
        assert decided == 4                                      # two approvals, one check, one closing
        assert not s.scalars(select(M.AuditEvent).where(M.AuditEvent.action.like("%refused%"))).all()
        assert {(e.actor_kind, e.channel) for e in s.scalars(select(M.AuditEvent))} == {("human", "cli"),
                                                                                        ("operator", "cli")}
    engine.dispose()


def test_only_the_seed_imports_the_demo_records_and_nothing_imports_the_seed():
    """The routes stay the one door of the application to complaints and drafts (``test_complaints.py``,
    ``test_drafts.py``): the demo records are outside the package, and only the command reaches them."""
    package = Path(qms_os.__file__).parent
    demo, seeds = set(), set()
    for path in package.rglob("*.py"):
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                [n.module or "", *(a.name for a in n.names)] if isinstance(n, ast.ImportFrom) else []
            if any(name.split(".")[0] == "qms_demo" for name in names):
                demo.add(path.relative_to(package).as_posix())
            if any(name.split(".")[-1] == "seed" for name in names):
                seeds.add(path.relative_to(package).as_posix())
    assert (demo, seeds) == ({"seed.py"}, set())
