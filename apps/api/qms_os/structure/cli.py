"""Commands for the organisation's structure, run on the host by the operator (MVP-4 slices 13b and 13c; R-154, R-158,
R-159).

    python -m qms_os.structure first-structure --file PATH     # a JSON file kept outside Git; see below
    python -m qms_os.structure show                            # the topmost position, by id
    python -m qms_os.structure top-holder EMAIL                # replaces the current holder now
    python -m qms_os.structure end-top-holder
    python -m qms_os.structure top-deputy EMAIL --to DAY [--from DAY]
    python -m qms_os.structure end-top-deputy EMAIL
    python -m qms_os.structure top-details --title T [--department CODE] [--step-limit-days N]
    python -m qms_os.structure top-power on|off                # may it approve technical connections
    python -m qms_os.structure new-top --title T --holder EMAIL     # moves the Quality Manager directly under it
    python -m qms_os.structure set-role EMAIL --role MA|MD     # the first one, or the topmost holder's own role
    python -m qms_os.structure set-head EMAIL --department CODE     # the topmost holder only

Everything else is proposed by an org admin and approved by the holder of the topmost position in the application. Each
command asks for the word ``yes`` and writes an audit event (actor kind ``operator``, channel ``cli``), refusals
included. They need only the database named by QMS_DATABASE_URL.

The file for ``first-structure`` (synthetic example)::

    {"positions": [
       {"key": "top", "title": "Top position (fixture)", "department": null, "above": null, "step_limit_days": null,
        "holder": "md@fixture-org.example", "powers": ["approve technical_connection"]},
       {"key": "it", "title": "Position A (fixture)", "department": null, "above": "top", "step_limit_days": null,
        "holder": null, "powers": ["propose technical_connection"]}],
     "limits": {"step_limit_days": 3, "use_limit_days": 7, "working_week": "1111100",
                "time_zone": "UTC"},
     "holidays": [{"day": "2027-01-01", "name": "Fixture holiday"}]}
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.permissions import holds_org_admin
from ..auth.service import ACCOUNT_ADMIN
from ..db import make_engine, make_sessionmaker, prepare_schema
from ..models import OrgStructure, User
from ..services.common import RuleViolation, ServiceError
from ..timeutil import utcnow
from . import operator as OP
from . import rules as R
from . import service as S

MAX_FILE_BYTES = 1_000_000


def _warnings(s: Session) -> list[str]:
    """What would leave nobody able to approve a change."""
    top = R.topmost(s)
    held = R.holder(s, top.id, utcnow()) if top is not None else None
    if held is None:
        return ["Note: the topmost position is vacant, so nobody can approve a change."]
    u = s.get(User, held.person_id)
    out = []
    if u is not None and u.platform_role == ACCOUNT_ADMIN:
        out.append("Note: the holder of the topmost position is an account admin, who takes no part in changing the "
                   "structure: nobody can approve a change.")
    if u is not None and holds_org_admin(s, u.id):
        out.append("Note: the holder of the topmost position is an org admin; a change they propose has nobody to "
                   "approve it.")
    return out


def run(maker: Any, command: str, action: Callable[[Session], Any], *, read_line: Callable[[str], str],
        write: Callable[[str], None]) -> int:
    if read_line(f"{command}: this changes who decides on the organisation's structure. Type yes to go on: ") != "yes":
        write("Nothing was changed.")
        return 1
    with maker() as s:
        try:
            action(s)
            s.commit()
        except (ServiceError, IntegrityError) as e:
            s.rollback()
            OP._log(s, "refused", None, attempted=command, reason=getattr(e, "reason", "rule"))
            s.commit()
            write(f"Refused: {e if isinstance(e, ServiceError) else 'another change was made at the same time'}")
            return 1
        write("Done.")
        for line in _warnings(s):
            write(line)
    return 0


def show(maker: Any, write: Callable[[str], None]) -> int:
    with maker() as s:
        row, top = s.get(OrgStructure, 1), R.topmost(s)
        if row is None or top is None:
            write("There is no structure yet.")
            return 0
        held = R.holder(s, top.id, utcnow())
        write(f"Structure version {row.version}; topmost position {top.id}, "
              f"{'vacant' if held is None else f'held by person {held.person_id}'}.")
        for line in _warnings(s):
            write(line)
    return 0


def _read(path: str) -> Any:
    p = Path(path)
    try:
        if p.stat().st_size > MAX_FILE_BYTES:
            raise RuleViolation("the file is too large")
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuleViolation("the file could not be read as JSON") from None


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m qms_os.structure")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("first-structure", help="make the first structure from a file").add_argument("--file", required=True)
    sub.add_parser("show", help="the topmost position and whether it is held")
    sub.add_parser("top-holder", help="give the topmost position to this person now").add_argument("email")
    sub.add_parser("end-top-holder", help="end the current holding of the topmost position now")
    d = sub.add_parser("top-deputy", help="a deputy for the topmost position between two days")
    d.add_argument("email")
    d.add_argument("--from", dest="starts_on")
    d.add_argument("--to", dest="ends_on", required=True)
    sub.add_parser("end-top-deputy", help="end this person's terms as deputy").add_argument("email")
    t = sub.add_parser("top-details", help="title, department and own time limit of the topmost position")
    t.add_argument("--title", required=True)
    t.add_argument("--department")
    t.add_argument("--step-limit-days", type=int)
    sub.add_parser("top-power", help="may the topmost position approve technical connections").add_argument(
        "state", choices=("on", "off"))
    r = sub.add_parser("set-role", help="the first Quality Manager (MA) or top management (MD), or the "
                                        "topmost holder's own role")
    r.add_argument("email")
    r.add_argument("--role", required=True, choices=S.GIVEN_ROLES)
    h = sub.add_parser("set-head", help="the holder of the topmost position becomes the head of this department")
    h.add_argument("email")
    h.add_argument("--department", required=True)
    n = sub.add_parser("new-top", help="a new topmost position above the present one")
    n.add_argument("--title", required=True)
    n.add_argument("--holder", required=True)
    return ap


def main(argv: list[str] | None = None, *, maker: Any = None, read_line: Callable[[str], str] = input,
         write: Callable[[str], None] = print) -> int:
    a = _parser().parse_args(argv)
    if maker is None:
        engine = make_engine()
        prepare_schema(engine)
        maker = make_sessionmaker(engine)
    if a.cmd == "show":
        return show(maker, write)
    actions: dict[str, Callable[[Session], Any]] = {
        "first-structure": lambda s: OP.first_structure(s, _read(a.file)),
        "top-holder": lambda s: OP.set_holder(s, a.email),
        "end-top-holder": OP.end_holder,
        "top-deputy": lambda s: OP.add_deputy(s, a.email, a.starts_on, a.ends_on),
        "end-top-deputy": lambda s: OP.end_deputy(s, a.email),
        "top-details": lambda s: OP.set_details(s, a.title, a.department, a.step_limit_days),
        "top-power": lambda s: OP.set_approval_power(s, a.state == "on"),
        "new-top": lambda s: OP.new_topmost(s, a.title, a.holder),
        "set-role": lambda s: OP.set_role(s, a.email, a.role),
        "set-head": lambda s: OP.set_head(s, a.email, a.department),
    }
    return run(maker, a.cmd, actions[a.cmd], read_line=read_line, write=write)
