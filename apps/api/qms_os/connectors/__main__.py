"""``python -m qms_os.connectors record``: writes down which steps, proposals and approvals of a technical connection
have run out by now, and which connectors stand still (MVP-4 slice 14a; ADR 0012, R-160). It decides nothing: every
read and every action works this out for itself, whether or not this command ever runs."""
from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from ..db import make_engine, make_sessionmaker, prepare_schema
from .authority import settle


def main(argv: list[str] | None = None, *, maker: Any = None, write: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="python -m qms_os.connectors")
    ap.add_argument("cmd", choices=("record",))
    ap.parse_args(argv)
    if maker is None:
        engine = make_engine()
        prepare_schema(engine)
        maker = make_sessionmaker(engine)
    with maker() as s:
        s.info["channel"] = "cli"
        n = settle(s)
        s.commit()
    write(f"Open versions of connectors looked at: {n}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
