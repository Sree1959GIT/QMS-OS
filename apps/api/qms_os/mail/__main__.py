"""python -m qms_os.mail COMMAND  (synthetic messages only; MVP-4 slices 1 and 14c; R-126 A, R-141, R-171)

  write-fixtures DIR   write every synthetic message of qms_os.mail.fixtures as NAME.eml into DIR, a folder outside
                       every Git work tree (the messages are never committed)
  parse FILE           parse one message and print the parsed form as canonical JSON, with its digest; a refused
                       message prints its reason and exits with 1

  write-upload DIR     write the 200 invented messages for the live test mailbox into DIR, a new or empty folder
                       outside every Git work tree, in folders of 1, 49 and three times 50, with their SHA-256

None of these opens a database, a mailbox or a network connection. Store a message as an original with
``python -m qms_os.evidence put FILE --mime message/rfc822 ... --synthetic``.

For the live test mailbox (``docs/LIVE-MAILBOX-TEST.md``; ``live_access.py``), in demo mode with
QMS_LIVE_MAILBOX_FILE only; the last two also need QMS_DATABASE_URL and Windows:

  check-google         check the certificate and host name of Google's two hosts; sends nothing, needs no key
  sign-in              get the read-only access of an approved connection and store it in Credential Manager
  withdraw             end that access at Google and delete the entry
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ..auth.keys import git_work_tree_of
from ..policy import PolicyConfigError
from ..providers.registry import ProviderConfigError
from . import fixtures, live_access, upload_set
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
    u = sub.add_parser("write-upload", help="write the invented messages for the live test mailbox to a new folder")
    u.add_argument("folder")
    sub.add_parser("check-google", help="check the certificates of Google's two hosts; sends nothing")
    sub.add_parser("sign-in", help="get and store the access of the approved live connection")
    sub.add_parser("withdraw", help="end that access at Google and delete the stored entry")
    args = ap.parse_args(argv)
    if args.cmd in ("check-google", "sign-in", "withdraw"):
        try:
            return live_access.run(args.cmd, os.environ)
        except (ProviderConfigError, PolicyConfigError) as e:
            print(f"Refused: {e}", file=sys.stderr)
            return 1
    if args.cmd == "write-upload":
        try:
            stages = upload_set.write(args.folder)
        except ValueError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 1
        for name, size in stages:
            print(f"wrote {name}: {size} message{'' if size == 1 else 's'}")
        print(f"wrote {upload_set.SUMS}: the SHA-256 of every message")
        return 0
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
