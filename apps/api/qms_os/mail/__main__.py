"""python -m qms_os.mail COMMAND  (synthetic fixtures only; MVP-4 slice 1; R-126 A, R-141)

  write-fixtures DIR   write every synthetic message of qms_os.mail.fixtures as NAME.eml into DIR, a folder outside
                       every Git work tree (the messages are never committed)
  parse FILE           parse one message and print the parsed form as canonical JSON, with its digest; a refused
                       message prints its reason and exits with 1

Neither command opens a database, a mailbox or a network connection. Store a message as an original with
``python -m qms_os.evidence put FILE --mime message/rfc822 ... --synthetic``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..auth.keys import git_work_tree_of
from . import fixtures
from .parser import MailRefused, parse


def write_fixtures(folder: str) -> list[Path]:
    out = Path(folder)
    if not out.is_absolute():
        raise ValueError("the folder must be an absolute path")
    tree = git_work_tree_of(out if out.exists() else out.parent)
    if tree is not None:
        raise ValueError(f"refusing a folder inside the Git work tree {tree}: synthetic mail is never committed")
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name in fixtures.BUILDERS:
        path = out / f"{name}.eml"
        path.write_bytes(fixtures.message(name))
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m qms_os.mail")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write-fixtures", help="write the synthetic messages to a folder outside any Git work tree")
    w.add_argument("folder")
    p = sub.add_parser("parse", help="parse one message and print the result as JSON")
    p.add_argument("file")
    args = ap.parse_args(argv)
    if args.cmd == "write-fixtures":
        try:
            paths = write_fixtures(args.folder)
        except ValueError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        for path in paths:
            print(f"wrote {path}")
        return 0
    try:
        parsed = parse(Path(args.file).read_bytes())
    except MailRefused as e:
        print(f"refused ({e.reason}): {e}", file=sys.stderr)
        return 1
    print(json.dumps(parsed.as_dict(), sort_keys=True))          # ASCII escapes: safe on any console encoding
    print(f"digest {parsed.digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
