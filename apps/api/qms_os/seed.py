"""Create a local DEMO database from the synthetic fixture.

    QMS_MODE=demo python -m qms_os.seed            # fresh database with the synthetic org only
    QMS_MODE=demo python -m qms_os.seed --demo     # plus a drafted/approved synthetic 2026 programme
    QMS_MODE=demo python -m qms_os.seed --full     # plus invented records for the walk in docs/DEMO.md (R-183)

Refuses to run unless QMS_MODE is demo or test: it creates a fictional organisation and must never
be mixed with an operational database. ``--full`` has conditions of its own (``qms_demo/full.py``), all checked before
the database is touched.
"""
from __future__ import annotations

import argparse
import os
from datetime import date

from .db import Base, create_all, default_url, is_sqlite, make_engine, make_sessionmaker
from .evidence.local import EVIDENCE_ENV, LocalContentStore, init_store
from .fixtures import load
from .knowledge.store import KnowledgeBase
from .policy import PolicyConfigError, load_context
from .services import program as PS


def main() -> None:
    ap = argparse.ArgumentParser()
    more = ap.add_mutually_exclusive_group()      # in the --demo programme one person proposes and approves
    more.add_argument("--demo", action="store_true", help="also draft and approve a synthetic 2026 audit programme")
    more.add_argument("--full", action="store_true",
                      help="also fill the demo with invented records; needs an empty QMS_EVIDENCE_DIR")
    args = ap.parse_args()
    ctx = load_context()
    if not ctx.synthetic:
        raise PolicyConfigError("the seed creates a synthetic organisation; set QMS_MODE=demo to use it")
    if not is_sqlite(default_url()):
        # it rebuilds the schema from the models; a PostgreSQL schema comes only from Alembic migrations
        raise SystemExit("the seed supports SQLite databases only; unset QMS_DATABASE_URL or use a sqlite URL")
    store = None
    if args.full:
        from qms_demo import full  # not part of the application: loaded for --full only

        why = full.refusal(ctx.mode)
        if why is not None:
            raise SystemExit(f"refused, nothing was changed: {why}")
        store = LocalContentStore(init_store(os.environ[EVIDENCE_ENV].strip(), ctx.mode.value), qms_mode=ctx.mode.value)
    engine = make_engine()
    Base.metadata.drop_all(engine)
    KnowledgeBase.metadata.drop_all(engine)
    create_all(engine)
    with make_sessionmaker(engine)() as s:
        users = load(s)
        if args.demo:
            # noqa reason: the demo programme uses the local business date, not a stored timestamp
            prog = PS.create_program(s, users["ma"], 2026, ctx, date.today())  # noqa: DTZ011
            PS.approve_program(s, users["ma"], prog.id, ctx, date.today())  # noqa: DTZ011
        if store is not None:
            full.load_full(s, users, store, date.today())  # noqa: DTZ011
        s.commit()
    print(f"Seeded {engine.url} ({ctx.mode} mode, synthetic organisation)")


if __name__ == "__main__":
    main()
