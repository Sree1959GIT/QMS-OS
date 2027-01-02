"""The audit trail is fixed in the database (slice P1-1, R-184): an event can be written, never changed, deleted,
replaced or emptied away, by the application's models or by plain SQL. The tests run on SQLite and, in the full
PostgreSQL suite, on the migrated PostgreSQL database; what only PostgreSQL has (the migration, the clean-up helper of
the tests) is in ``test_postgres.py``. Synthetic only."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from qms_os.db import create_all, make_engine, make_sessionmaker
from qms_os.models import AUDIT_FIXED_PG, AUDIT_FIXED_SQLITE, AuditEvent

API = Path(__file__).resolve().parents[1]
RULE = r"audit_events is append-only: no event is changed or deleted \(R-184\)"
ROWS = text("SELECT id, at, actor_id, action, entity, entity_id, CAST(detail AS TEXT), actor_kind, channel "
            "FROM audit_events ORDER BY id")
NEW = ("INTO audit_events (id, at, action, entity, detail) VALUES (:id, '2026-01-02 08:00:00', 'forged', 'x', '{}')")


def rows(engine) -> list:
    with engine.connect() as c:
        return c.execute(ROWS).all()


@pytest.fixture
def trail(engine):
    """The engine of the other tests, with three events more."""
    with make_sessionmaker(engine)() as s:
        s.add_all([AuditEvent(action=f"test.{n}", entity="x", entity_id=n, detail={"n": n}, actor_kind="system",
                              channel="test") for n in (1, 2, 3)])
        s.commit()
    assert len(rows(engine)) >= 3
    return engine


def orm_change(s):
    s.scalars(select(AuditEvent)).first().action = "forged"
    s.flush()


def orm_delete(s):
    s.delete(s.scalars(select(AuditEvent)).first())
    s.flush()


BY_ORM = {"change": orm_change, "delete": orm_delete,
          "change-all": lambda s: s.execute(update(AuditEvent).values(action="forged")),
          "empty": lambda s: s.execute(delete(AuditEvent))}


@pytest.mark.parametrize("how", BY_ORM)
def test_the_models_cannot_change_delete_or_empty_the_trail(trail, how):
    before = rows(trail)
    with make_sessionmaker(trail)() as s, pytest.raises(DBAPIError, match=RULE):
        BY_ORM[how](s)
    assert rows(trail) == before


def by_sql(dialect: str) -> list[str]:
    both = ["UPDATE audit_events SET action = 'forged'", "UPDATE audit_events SET detail = '{}' WHERE id = 1",
            "UPDATE audit_events SET id = id + 100", "UPDATE audit_events SET action = action",
            "DELETE FROM audit_events WHERE id = 1", "DELETE FROM audit_events"]
    if dialect == "postgresql":
        return [*both, "TRUNCATE audit_events", "TRUNCATE audit_events RESTART IDENTITY CASCADE",
                "TRUNCATE users CASCADE", "TRUNCATE departments CASCADE",
                f"INSERT {NEW} ON CONFLICT (id) DO UPDATE SET action = 'forged'".replace(":id", "1")]
    return [*both, *(f"{verb} {NEW}".replace(":id", "1") for verb in ("INSERT OR REPLACE", "REPLACE")),
            f"INSERT {NEW} ON CONFLICT (id) DO UPDATE SET action = 'forged'".replace(":id", "1")]


def test_plain_sql_cannot_change_delete_replace_or_empty_the_trail(trail):
    before = rows(trail)
    for sql in by_sql(trail.dialect.name):
        with pytest.raises(DBAPIError, match=RULE), trail.begin() as c:
            c.exec_driver_sql(sql)
        assert rows(trail) == before, sql


def test_a_new_event_is_written_by_the_models_and_by_plain_sql(trail):
    before = rows(trail)
    with make_sessionmaker(trail)() as s:
        s.add(AuditEvent(action="test.new", entity="x"))
        s.commit()
    free = max(r[0] for r in rows(trail)) + 1000
    with trail.begin() as c:
        c.execute(text(f"INSERT {NEW}"), {"id": free})
        if trail.dialect.name == "sqlite":                       # over a free id, OR REPLACE is a plain new event
            c.execute(text(f"INSERT OR REPLACE {NEW}"), {"id": free + 1})
    after = rows(trail)
    assert after[:len(before)] == before
    assert len(after) == len(before) + (3 if trail.dialect.name == "sqlite" else 2)


# each trigger, and a statement that only this trigger refuses
NEEDED = {
    "postgresql": {"audit_events_no_change": ("UPDATE audit_events SET action = 'forged'", "DELETE FROM audit_events"),
                   "audit_events_no_truncate": ("TRUNCATE audit_events", "TRUNCATE users CASCADE")},
    "sqlite": {"audit_events_no_update": ("UPDATE audit_events SET action = 'forged'",),
               "audit_events_no_delete": ("DELETE FROM audit_events",),
               "audit_events_no_replace": (f"INSERT OR REPLACE {NEW}".replace(":id", "1"),)},
}


def test_each_trigger_is_needed(trail):
    """A kept mutation: without one trigger, what it refuses goes through and the events differ; then it is undone."""
    dialect = trail.dialect.name
    made = {re.match(r"CREATE TRIGGER (\w+)", s).group(1): s
            for s in (AUDIT_FIXED_PG if dialect == "postgresql" else AUDIT_FIXED_SQLITE) if "CREATE TRIGGER" in s}
    assert set(made) == set(NEEDED[dialect])
    on = " ON audit_events" if dialect == "postgresql" else ""
    for name, statements in NEEDED[dialect].items():
        for sql in statements:
            before = rows(trail)
            with trail.connect() as c:
                c.exec_driver_sql("BEGIN" if dialect == "sqlite" else "SELECT 1")
                c.exec_driver_sql(f"DROP TRIGGER {name}{on}")
                c.exec_driver_sql(sql)
                assert c.execute(ROWS).all() != before, (name, sql)
                c.rollback()
            assert rows(trail) == before
            with pytest.raises(DBAPIError, match=RULE), trail.begin() as c:
                c.exec_driver_sql(sql)


def test_a_sqlite_file_that_exists_already_does_not_get_the_triggers(tmp_path):
    """Said openly in R-184: the triggers are made with the table, so such a file has to be made anew."""
    engine = make_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    create_all(engine)

    def triggers() -> set[str]:
        with engine.connect() as c:
            return set(c.scalars(text("SELECT name FROM sqlite_master WHERE type = 'trigger' "
                                      "AND tbl_name = 'audit_events'")))
    assert triggers() == set(NEEDED["sqlite"])
    with engine.begin() as c:
        for name in NEEDED["sqlite"]:
            c.exec_driver_sql(f"DROP TRIGGER {name}")
    create_all(engine)
    assert triggers() == set()
    engine.dispose()


SWITCHED_OFF = re.compile(r"disable (always |replica )?(trigger|rule)|enable (always|replica) trigger|drop trigger|"
                          r"alter trigger|session_replication_role|writable_schema|drop function", re.I)


def switches(path: Path) -> list[str]:
    """What in one file could switch off or drop a trigger: in its text, with quotes, plus signs and line ends taken out
    so that a statement split over several strings is found too, and in its string constants."""
    source = path.read_text(encoding="utf-8")
    strings = [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return [m.group(0) for t in (source, *strings) for m in SWITCHED_OFF.finditer(re.sub(r"[\s\"'+\\]+", " ", t))]


def test_no_code_of_the_application_switches_a_trigger_off():
    folders = ("qms_os", "qms_demo", "qms_superadmin", "migrations")
    files = [p for folder in folders for p in (API / folder).rglob("*.py")]
    assert len(files) > 100
    assert {p.name: switches(p) for p in files if switches(p)} == {}


def test_the_search_finds_the_one_helper_that_does(tmp_path):
    helper = API / "tests" / "pg_support.py"
    assert switches(helper)
    assert re.findall(r"ALTER TABLE [^\"]*", helper.read_text(encoding="utf-8")) == [
        "ALTER TABLE audit_events DISABLE TRIGGER audit_events_no_truncate",
        "ALTER TABLE audit_events ENABLE TRIGGER audit_events_no_truncate"]
    for n, src in enumerate(('x = "ALTER TABLE t DISABLE " + "TRIGGER ALL"', 'x = ("DROP "\n     "TRIGGER t")',
                             'x = "SET session_replication_role = replica"', 'x = "disable\\n trigger user"')):
        f = tmp_path / f"{n}.py"
        f.write_text(src, encoding="utf-8")
        assert switches(f), src
