"""What the tests of the approval of technical connections share (MVP-4 slice 14a; R-155, R-156, R-160). Synthetic only.

The structure (titles are free text; the code knows none)::

    top   "Position T"   held by md; approves technical connections
     ├ c  "Position C"   held by hr_head; approves
     │  └ i "Position I" held by it_head, an account admin; proposes
     │     └ u "Position U" held by eng_pm
     └ q  "Position Q"   held by ma, the Quality Manager; no power

``qa_head`` is an account admin without a position; ``viewer`` is an org admin without one. Everybody named here has a
working sign-in. The limits: 3 working days for a step, 7 days to use an approval, Monday to Friday, Europe/Paris."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from qms_os.auth import service as AS
from qms_os.connectors import authority as A
from qms_os.db import make_sessionmaker
from qms_os.models import (
    ORG_ADMIN,
    AuditEvent,
    ConnectorApprovalStep,
    ConnectorPause,
    ConnectorVersion,
    OrgPosition,
    PlatformPermission,
    User,
    UserCredential,
)
from qms_os.structure import operator as OP
from qms_os.structure import rules as R

TC = R.TECHNICAL_CONNECTION
APPROVES, PROPOSES = f"approve {TC}", f"propose {TC}"
IT, CHIEF, TOP, BELOW, MA, IT2, ORG = "it_head", "hr_head", "md", "eng_pm", "ma", "qa_head", "viewer"
OTHER, OTHER2 = "eng_head", "mkt_head"
ACCOUNTS = (IT, CHIEF, TOP, BELOW, MA, IT2, ORG, OTHER, OTHER2)
START = datetime(2026, 3, 2, 10, 30, tzinfo=UTC)                    # a Monday, 11:30 in the time zone used here
ZONE = "Europe/Paris"
LIMITS = {"step_limit_days": 3, "use_limit_days": 7, "working_week": "1111100", "time_zone": ZONE}
ADMIN = "/api/v1/admin/connectors"
ADMIN_BASE = f"{ADMIN}/mail"
BASE = "/api/v1/connections"
CONFIG = {"provider": "sim-mail", "mode": "test", "mailbox": "intake@fixture-org.example", "scopes": ["mail-read"],
          "egress_hosts": ["imap.fixture-mail.example"], "secret_ref": "test-mail-secret"}
MODELS = {"provider": "ollama-local", "mode": "test", "endpoint": "http://127.0.0.1:11439", "models": [
    {"name": "fixture-model:1b", "digest": "sha256:" + "a1" * 32, "max_data_class": "internal"}]}      # R-168
CONFIGS = {"mail": CONFIG, "model": MODELS}
CLOCKED = ("qms_os.timeutil", "qms_os.structure.service", "qms_os.structure.operator", "qms_os.structure.cli",
           "qms_os.connectors.service", "qms_os.connectors.authority", "qms_superadmin.access_segregation")


def mail(local: str) -> str:
    return f"{local}@fixture-org.example"


def place(key: str, above: str | None, holder: str | None, *powers: str, own: int | None = None) -> dict:
    return {"key": key, "title": f"Position {key.upper()}", "department": None, "above": above, "step_limit_days": own,
            "holder": mail(holder) if holder else None, "powers": list(powers)}


BIGGER = [place("t", None, TOP, APPROVES), place("c", "t", CHIEF, APPROVES), place("i", "c", IT, PROPOSES),
          place("u", "i", BELOW), place("q", "t", MA)]
SMALLER = [place("t", None, TOP, APPROVES), place("i", "t", IT, PROPOSES)]


class Now:
    """The one clock of these modules in the tests."""
    def __init__(self, at: datetime = START):
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def to(self, *when: int) -> None:
        self.at = datetime(*when, tzinfo=UTC)


def set_clock(monkeypatch, at: datetime = START) -> Now:
    n = Now(at)
    for target in CLOCKED:
        monkeypatch.setattr(f"{target}.utcnow", n)
    return n


def set_up(s, positions=None, limits: dict | None = None, *, accounts=ACCOUNTS, admins=(IT, IT2)) -> None:
    """Accounts, the two account admins, one org admin and the structure, in the caller's transaction."""
    ids = {u.email.split("@")[0]: u.id for u in s.scalars(select(User))}
    for local in accounts:
        if s.get(UserCredential, ids[local]) is None:
            s.add(UserCredential(user_id=ids[local], status="active", totp_enrolled_at=START))
    s.flush()
    for local in admins:
        AS.grant_account_admin(s, mail(local))
    s.add(PlatformPermission(user_id=ids[ORG], permission=ORG_ADMIN))
    if positions is not False:
        document = {"positions": positions or BIGGER}
        if limits is not False:
            document["limits"] = limits or LIMITS
        OP.first_structure(s, document)


class Connections:
    """The API as the people of the structure use it, for one connector, and short ways to change who may do what."""

    def __init__(self, api, engine, now: Now, connector: str = "mail"):
        self.connector, self.admin = connector, f"{ADMIN}/{connector}"
        self.api, self.engine, self.now, self.users = api, engine, now, api.users
        self.db = make_sessionmaker(engine)

    def as_(self, who: str | int):
        return self.api.as_(who)

    def pos(self, key: str) -> int:
        with self.db() as s:
            return s.scalar(select(OrgPosition.id).where(OrgPosition.title == f"Position {key.upper()}"))

    def write(self, fn):
        """One change, as its own request: committed, or rolled back when it refuses."""
        with self.db() as s:
            s.info["actor_kind"] = "human"
            out = fn(s)
            s.commit()
            return out

    # ----- the IT admin -----

    def overview(self, who: str = IT) -> dict:
        r = self.api.as_(who).get(self.admin)
        assert r.status_code == 200, r.text
        return r.json()

    def latest(self) -> int:
        with self.db() as s:
            return max((v.version for v in s.scalars(select(ConnectorVersion)
                        .where(ConnectorVersion.connector == self.connector))), default=0)

    def try_propose(self, who: str = IT, position: str | int = "i", expected: int | None = None, **changes):
        return self.api.as_(who).post(f"{self.admin}/versions", {
            "position_id": self.pos(position) if isinstance(position, str) else position,
            "expected_version": self.latest() if expected is None else expected,
            "configuration": {**CONFIGS[self.connector], **changes}})

    def propose(self, who: str = IT, position: str = "i", **changes) -> dict:
        r = self.try_propose(who, position, **changes)
        assert r.status_code == 200, r.text
        return r.json()

    def activate(self, v: dict, who: str = IT, **body):
        return self.api.as_(who).post(f"{self.admin}/versions/{v['version']}/activate", {"digest": v["digest"], **body})

    def revoke(self, v: dict, who: str = IT):
        return self.api.as_(who).post(f"{self.admin}/versions/{v['version']}/revoke")

    # ----- approvers -----

    def act(self, what: str, v: dict, who: str = CHIEF, **body):
        if what != "revoke":
            body = {"digest": v["digest"], **({"reason": "Not needed now (fixture)"} if what == "reject" else {}),
                    **body}
        return self.api.as_(who).post(f"{BASE}/{self.connector}/versions/{v['version']}/{what}", body)

    def done(self, what: str, v: dict, who: str = CHIEF) -> dict:
        r = self.act(what, v, who)
        assert r.status_code == 200, r.text
        return r.json()

    def in_use(self, who: str = CHIEF) -> dict:
        """A version approved by ``who`` and activated."""
        v = self.propose()
        self.done("approve", v, who)
        r = self.activate(v)
        assert r.status_code == 200 and r.json()["state"] == "active", r.text
        return r.json()

    def waiting(self, who: str = CHIEF) -> dict:
        r = self.api.as_(who).get(BASE)
        assert r.status_code == 200, r.text
        return r.json()

    # ----- how it stands -----

    def see(self, v: dict) -> dict:
        return next(x for x in self.overview(IT2)["versions"] if x["version"] == v["version"])

    def state(self, v: dict) -> str:
        return self.see(v)["state"]

    def turn(self, v: dict) -> int | None:
        return self.see(v)["turn_position_id"]

    def usable(self) -> int | None:
        from qms_os.connectors import service as CS
        with self.db() as s:
            v = CS.usable(s, self.connector)
            return v.version if v is not None else None

    def record(self) -> int:
        with self.db() as s:
            n = A.settle(s)
            s.commit()
            return n

    def rows(self, model=ConnectorVersion) -> list[dict]:
        with self.db() as s:
            return [{c.name: getattr(v, c.name) for c in model.__table__.columns}
                    for v in s.scalars(select(model).order_by(model.id))]

    def tables(self) -> list:
        return [self.rows(m) for m in (ConnectorVersion, ConnectorApprovalStep, ConnectorPause)]

    def events(self, *names: str) -> list[AuditEvent]:
        with self.db() as s:
            found = s.scalars(select(AuditEvent).where(AuditEvent.action.startswith("connector_version."))
                              .order_by(AuditEvent.id))
            return [e for e in found if not names or e.action.split(".")[1] in names]

    # ----- the structure and the people, each through the function that really changes them -----

    def _changed(self, kind: str, **fields) -> None:
        base = "/api/v1/org/structure/changes"
        r = self.api.as_(ORG).post(base, {"kind": kind, "fields": fields})
        assert r.status_code == 200, r.text
        c = r.json()
        with self.db() as s:
            from qms_os.models import OrgStructure
            version = s.get(OrgStructure, 1).version
        r = self.api.as_(TOP).post(f"{base}/{c['id']}/approve", {"digest": c["digest"], "expected_version": version})
        assert r.status_code == 200, r.text

    def hold(self, key: str, who: str, *, replaces: bool = False, start: str | None = None,
             end: str | None = None) -> None:
        self._changed("add_holder", position_id=self.pos(key), person_id=self.users[who], starts_on=start,
                      ends_on=end, replaces_current=replaces)

    def deputise(self, key: str, who: str, end: str, start: str | None = None) -> None:
        self._changed("add_deputy", position_id=self.pos(key), person_id=self.users[who], starts_on=start, ends_on=end)

    def change(self, kind: str, **fields) -> None:
        self._changed(kind, **fields)

    def end(self, what: str, key: str, who: str | None = None, action: str = "approve") -> None:
        """Ends the current holding of a position, or its power, at once."""
        from qms_os.models import OrgPositionHolder, OrgPositionPower
        with self.db() as s:
            p = self.pos(key)
            if what == "holding":
                row = s.scalar(select(OrgPositionHolder.id).where(OrgPositionHolder.position_id == p,
                                                                  OrgPositionHolder.closed_at.is_(None))
                               .order_by(OrgPositionHolder.id.desc()))
            else:
                row = s.scalar(select(OrgPositionPower.id).where(OrgPositionPower.position_id == p,
                                                                 OrgPositionPower.action == action,
                                                                 OrgPositionPower.closed_at.is_(None)))
        r = self.api.as_(ORG).post(f"/api/v1/org/structure/{'holdings' if what == 'holding' else 'powers'}/{row}/end")
        assert r.status_code == 200, r.text

    def operator(self, fn) -> None:
        with self.db() as s:
            fn(s)
            s.commit()

    def account(self, who: str, on: bool, by: str = IT2) -> None:
        r = self.api.as_(by).post(f"/api/v1/admin/accounts/{self.users[who]}/{'enable' if on else 'disable'}")
        assert r.status_code == 200, r.text

    def person(self, who: str, on: bool) -> None:
        r = self.api.as_(ORG).post(f"/api/v1/org/people/{self.users[who]}/{'reactivate' if on else 'deactivate'}")
        assert r.status_code == 200, r.text


def refused(r, status: int, reason: str | None) -> None:
    assert (r.status_code, r.json().get("reason")) == (status, reason), r.text
