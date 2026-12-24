"""Local administration commands (run on the host by the operator).

    python -m qms_os.auth generate-key --out PATH        # new AES-GCM key file; never overwrites
    python -m qms_os.auth bootstrap-admin --email E --name N
    python -m qms_os.auth grant-account-admin EMAIL      # asks you to type the e-mail address again
    python -m qms_os.auth revoke-account-admin EMAIL
    python -m qms_os.auth grant-org-admin EMAIL          # asks you to type the e-mail address again
    python -m qms_os.auth revoke-org-admin EMAIL
    python -m qms_os.auth demo-account EMAIL             # demo mode and SQLite only; a fixture person

``bootstrap-admin`` creates the first account admin. It runs only while no active account admin exists, asks for
the password interactively (never from arguments or the environment), requires a confirming authenticator code, and
prints the recovery codes once. It needs QMS_AUTH_KEY_FILE and the database named by QMS_DATABASE_URL.

``grant-account-admin`` and ``revoke-account-admin`` change the ``account_admin`` platform role of a person with an
active account; there is no API route for this. Revoking the last active account admin is refused. Each change writes
an audit event (actor kind "operator", channel "cli"). They need only the database named by QMS_DATABASE_URL.

``grant-org-admin`` and ``revoke-org-admin`` do the same for the org admin permission (R-30, R-39); one person cannot
hold both account admin and org admin (R-40), or be both account admin and Quality Manager (``MA``; R-159).

``demo-account`` (demo mode only, SQLite only) gives an existing fixture person (an address under
``fixture-org.example``) who has no account a sign-in, asking for the password and a confirming authenticator code as
``bootstrap-admin`` does and printing the recovery codes once. It grants no platform role or permission and writes
``auth.demo_account.created`` (actor kind "operator", channel "cli"). It bypasses the two-admin invitation, so it is
refused in operational and test mode (``docs/DEMO.md``). It needs QMS_MODE=demo, QMS_AUTH_KEY_FILE and the SQLite
database named by QMS_DATABASE_URL.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable, Mapping

from ..db import is_sqlite, make_engine, make_sessionmaker, prepare_schema
from ..policy import Mode, PolicyConfigError, resolve_mode
from ..services.common import AuthFailure, RuleViolation
from .keys import KEY_ENV, SecretBox, generate_key_file, load_key_file
from .limits import AuthConfigError
from .permissions import grant_org_admin, revoke_org_admin
from .service import (
    AuthContext,
    bootstrap_admin,
    create_demo_account,
    find_user,
    grant_account_admin,
    revoke_account_admin,
)


def run_bootstrap(maker, ctx: AuthContext, email: str, name: str, *, read_secret: Callable[[str], str],
                  read_line: Callable[[str], str], write: Callable[[str], None]) -> int:
    password = read_secret("New password: ")
    if read_secret("Repeat password: ") != password:
        write("The passwords do not match; nothing was changed.")
        return 1

    def confirm(setup: dict) -> str:
        write("Add this account to an authenticator app, then enter the current code.")
        write(f"  set-up link: {setup['otpauth_uri']}")
        write(f"  or key:      {setup['secret']}")
        return read_line("Authenticator code: ")

    with maker() as s:
        s.info["actor_kind"], s.info["channel"] = "human", "cli"
        try:
            user, codes = bootstrap_admin(s, ctx, email=email, name=name, password=password, confirm_code=confirm)
        except (RuleViolation, AuthFailure) as e:
            s.rollback()
            write(f"Refused: {e}")
            return 1
        s.commit()
    write(f"Account admin created for {user.email}. Recovery codes (shown once; store them offline):")
    for c in codes:
        write(f"  {c}")
    return 0


def demo_refusal(env: Mapping[str, str]) -> str | None:
    """Why ``demo-account`` must not run here, or None: only demo mode, only a SQLite database (as the seed)."""
    try:
        mode = resolve_mode(env.get("QMS_MODE"))
    except PolicyConfigError as e:
        return str(e)
    if mode is not Mode.DEMO:
        return f"demo accounts exist only in demo mode (QMS_MODE is {mode.value})"
    url = env.get("QMS_DATABASE_URL")             # unset: the default local SQLite file (qms_os.db.default_url)
    if url and not is_sqlite(url):
        return "demo accounts need the SQLite demo database made by `python -m qms_os.seed`"
    return None


def run_demo_account(maker, ctx: AuthContext, email: str, *, env: Mapping[str, str],
                     read_secret: Callable[[str], str], read_line: Callable[[str], str],
                     write: Callable[[str], None]) -> int:
    refusal = demo_refusal(env)
    if refusal is not None:
        write(f"Refused: {refusal}")
        return 1
    password = read_secret("New password: ")
    if read_secret("Repeat password: ") != password:
        write("The passwords do not match; nothing was changed.")
        return 1

    def confirm(setup: dict) -> str:
        write("Add this account to an authenticator app, then enter the current code.")
        write(f"  set-up link: {setup['otpauth_uri']}")
        write(f"  or key:      {setup['secret']}")
        return read_line("Authenticator code: ")

    with maker() as s:
        s.info["actor_kind"], s.info["channel"] = "operator", "cli"
        try:
            user, codes = create_demo_account(s, ctx, email=email, password=password, confirm_code=confirm)
        except (RuleViolation, AuthFailure) as e:
            s.rollback()
            write(f"Refused: {e}")
            return 1
        s.commit()
    write(f"Demo account created for {user.email} (no role or permission granted). Recovery codes (shown once):")
    for c in codes:
        write(f"  {c}")
    return 0


def run_grant(maker, email: str, *, read_line: Callable[[str], str], write: Callable[[str], None],
              what: str = "account admin") -> int:
    """Grant account_admin (or, with ``what="org admin"``, the org admin permission) after the operator types the
    e-mail address a second time."""
    grant = grant_org_admin if what == "org admin" else grant_account_admin
    label = "the org admin permission" if what == "org admin" else "the account_admin role"
    with maker() as s:
        person = find_user(s, email)
        if person is not None:
            typed = read_line(f"Grant {label} to {person.email}? Type the e-mail address again to confirm: ")
            if typed.strip().lower() != person.email.lower():
                write("The e-mail address did not match; nothing was changed.")
                return 1
        try:
            user = grant(s, email)
        except RuleViolation as e:
            s.rollback()
            write(f"Refused: {e}")
            return 1
        s.commit()
    write(f"{user.email} is now an {what}.")
    return 0


def run_revoke(maker, email: str, *, write: Callable[[str], None], what: str = "account admin") -> int:
    revoke = revoke_org_admin if what == "org admin" else revoke_account_admin
    with maker() as s:
        try:
            user = revoke(s, email)
        except RuleViolation as e:
            s.rollback()
            write(f"Refused: {e}")
            return 1
        s.commit()
    write(f"{user.email} is no longer an {what}.")
    return 0


def _database():
    engine = make_engine()
    prepare_schema(engine)
    return make_sessionmaker(engine)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m qms_os.auth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate-key", help="write a new authentication key file (never overwrites)")
    g.add_argument("--out", required=True)
    b = sub.add_parser("bootstrap-admin", help="create the first account admin")
    b.add_argument("--email", required=True)
    b.add_argument("--name", required=True)
    gr = sub.add_parser("grant-account-admin", help="give a person with an active account the account_admin role")
    gr.add_argument("email")
    rv = sub.add_parser("revoke-account-admin", help="remove the account_admin role (never the last active one)")
    rv.add_argument("email")
    go = sub.add_parser("grant-org-admin", help="give a person with an active account the org admin permission")
    go.add_argument("email")
    ro = sub.add_parser("revoke-org-admin", help="remove the org admin permission")
    ro.add_argument("email")
    da = sub.add_parser("demo-account", help="demo mode only: an account for an existing fixture person")
    da.add_argument("email")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "generate-key":
            path = generate_key_file(args.out)
            print(f"Key written to {path}. Keep it outside Git and back it up separately from the database.")
            return 0
        if args.cmd == "grant-account-admin":
            return run_grant(_database(), args.email, read_line=input, write=print)
        if args.cmd == "revoke-account-admin":
            return run_revoke(_database(), args.email, write=print)
        if args.cmd == "grant-org-admin":
            return run_grant(_database(), args.email, read_line=input, write=print, what="org admin")
        if args.cmd == "revoke-org-admin":
            return run_revoke(_database(), args.email, write=print, what="org admin")
        key_file = os.environ.get(KEY_ENV)
        if not key_file:
            raise AuthConfigError(f"set {KEY_ENV} to the authentication key file")
        ctx = AuthContext(box=SecretBox(load_key_file(key_file)))
        if args.cmd == "demo-account":
            refusal = demo_refusal(os.environ)       # before the database is opened or its schema prepared
            if refusal is not None:
                print(f"Refused: {refusal}")
                return 1
            return run_demo_account(_database(), ctx, args.email, env=os.environ, read_secret=getpass.getpass,
                                    read_line=input, write=print)
        return run_bootstrap(_database(), ctx, args.email, args.name, read_secret=getpass.getpass,
                             read_line=input, write=print)
    except AuthConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
