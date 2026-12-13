"""A stop and restart of the API process in the middle of a mail sync, on PostgreSQL (MVP-4 slice 3; ADR 0011 (c),
*Exit criteria* "duplicate mail/update replay safe"; R-128 A, R-143; the restart test of R-119 extended). Marker
``postgres``; skipped when ``QMS_TEST_POSTGRES_URL`` is unset (it runs in ``scripts\\run-pg-tests.bat`` and CI's
``postgres`` job).

Exit criterion (ADR 0011, *Slices*, row 3): "M1 to M3 and a stop and restart of the API process in the middle of a
sync leave one stored message per (provider, mailbox, message id, revision) and no second proposal; the cursor never
advances past an uncommitted message; the fixture provider's outage shows a degraded state".

The server is the real one (``tests/server_process.py``) in ``demo`` mode on 127.0.0.1, with the interim evidence
store in this test's folder and the ``simulated`` fixture mail provider. In the first run the provider stalls on its
fifth fetch (``QMS_SIMULATED_MAIL_FAULTS=stall-after-4``): the first page (three messages) is committed with its
cursor, the second page has stored one original's bytes in the content store and is waiting inside its open
transaction when the server is stopped **abruptly** (``Popen.kill``). The server is started again on the same
database and store, without the stall, and syncs again; then once more after another abrupt stop (case M2 after a
restart); then in an outage (the degraded state). From MVP-4 slice 4 (R-129 A, R-144) the proposals the rules
``mail-facts/1`` draw from each stored message are counted too: they commit with their page, so the killed page
leaves none and the restarted sync writes each set once ("no second proposal"). The test process prepares the
database (migration, synthetic
fixture, the mailbox scope granted and opted into through ``services.mailbox``, server-side sessions issued with the
server's key) and reads it; it never writes a sync row itself. The database URL is never printed."""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import pg_support as PG
import pytest

URL = PG.checked_url()
pytestmark = pytest.mark.postgres
if URL is None:
    pytest.skip(f"{PG.ENV} is not set", allow_module_level=True)

import server_process as SP  # noqa: E402
from conftest import write_test_key  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from qms_os.auth import service as AS  # noqa: E402
from qms_os.auth.keys import SecretBox, git_work_tree_of, load_key_file  # noqa: E402
from qms_os.db import make_engine, make_sessionmaker  # noqa: E402
from qms_os.evidence import local as L  # noqa: E402
from qms_os.fixtures import load  # noqa: E402
from qms_os.mail import facts as FX  # noqa: E402
from qms_os.mail import fixtures as F  # noqa: E402
from qms_os.mail import parser as P  # noqa: E402
from qms_os.mail import provider as MP  # noqa: E402
from qms_os.models import (  # noqa: E402
    ORG_ADMIN,
    AuditEvent,
    EvidenceObject,
    MailboxMessage,
    MailProposal,
    MailSyncBatch,
    MailSyncCursor,
    MailSyncMessage,
    PlatformPermission,
    User,
    UserCredential,
)
from qms_os.services import mailbox as MB  # noqa: E402
from qms_os.timeutil import utcnow  # noqa: E402

OWNER = "mkt_head"
MAILBOX = "mkt_head@fixture-org.example"
WITHIN_S = 60.0
ALL_KEYS = sorted((MP.SIMULATED_MAIL_ID, MAILBOX, m, r) for m, r in MP.FIXTURE_KEYS)
FIRST_PAGE = sorted((MP.SIMULATED_MAIL_ID, MAILBOX, c.message_id, c.revision) for c in MP.FIXTURE_CHANGES[:3])
DISTINCT_BYTES = len({MP.fixture_bytes(m, r) for m, r in MP.FIXTURE_KEYS})


def _proposals(raws) -> list[tuple[str, str, int, int]]:
    return sorted((P.parse(r).original_sha256, f.kind, f.start, f.end) for r in set(raws)
                  for f in FX.extract(P.parse(r)))


FIRST_PAGE_PROPOSALS = _proposals(MP.fixture_bytes(c.message_id, c.revision) for c in MP.FIXTURE_CHANGES[:3])
ALL_PROPOSALS = _proposals(MP.fixture_bytes(m, r) for m, r in MP.FIXTURE_KEYS)


class Rig:
    """One database, one evidence store and one key file, shared by every server process of the test."""

    def __init__(self, tmp_path: Path):
        assert git_work_tree_of(tmp_path) is None, (
            "the evidence store refuses a folder inside a Git work tree; run with QMS_TEMP_ROOT outside the "
            "repository (scripts\\env.bat)")
        self.dir = tmp_path
        self.store_dir = L.init_store(tmp_path / "store", "demo")
        self.key_file = write_test_key(tmp_path / "auth.key")
        self.engine = make_engine(URL)
        self.runs = 0
        PG.rebuild_schema(self.engine)
        with self.session() as s:
            load(s)
            s.flush()
            people = {u.email.split("@")[0]: u for u in s.scalars(select(User))}
            s.add(PlatformPermission(user_id=people["viewer"].id, permission=ORG_ADMIN))
            s.flush()
            scope = MB.grant(s, people["viewer"], people[OWNER].id, MAILBOX, None)
            MB.opt_in(s, people[OWNER], scope.id)
            s.commit()
            self.sid = scope.id
            self.uid = {k: u.id for k, u in people.items()}
        self.headers = {who: self._session(self.uid[who]) for who in (OWNER, "ma")}

    def _session(self, user_id: int) -> dict[str, str]:
        ctx = AS.AuthContext(box=SecretBox(load_key_file(self.key_file)), now=utcnow)
        with self.session() as s:
            if s.get(UserCredential, user_id) is None:
                s.add(UserCredential(user_id=user_id, status="active", totp_enrolled_at=utcnow()))
            issued = AS.issue_session(s, ctx, s.get(User, user_id), "password_totp", mfa=True)
            s.commit()
        return {"Cookie": f"qms_session={issued.token}", "X-QMS-CSRF": issued.csrf}

    def session(self):
        return make_sessionmaker(self.engine)()

    def start(self, faults: str | None = None):
        self.runs += 1
        log_dir = self.dir / f"run{self.runs}"
        log_dir.mkdir()
        env = SP.child_env(URL, self.key_file)
        env.pop(MP.FAULTS_ENV, None)
        env[L.EVIDENCE_ENV] = str(self.store_dir)
        if faults is not None:
            env[MP.FAULTS_ENV] = faults
        return _Started(self, SP.running_server(env, log_dir))

    def files(self) -> list[str]:
        return list(L.LocalContentStore(self.store_dir, qms_mode="demo").iter_hashes())

    def state(self) -> dict:
        with self.session() as s:
            keys = sorted((m.provider_id, m.mailbox_ref, m.provider_message_id, m.revision)
                          for m in s.scalars(select(MailSyncMessage)))
            cursor = s.scalar(select(MailSyncCursor).where(MailSyncCursor.scope_id == self.sid))
            return {"keys": keys,
                    "objects": s.scalar(select(func.count()).select_from(EvidenceObject)),
                    "filings": s.scalar(select(func.count()).select_from(MailboxMessage)),
                    "batches": s.scalar(select(func.count()).select_from(MailSyncBatch)),
                    "cursor": None if cursor is None else (cursor.cursor, cursor.version),
                    "proposals": sorted((p.sha256, p.kind, p.span_start, p.span_end)
                                        for p in s.scalars(select(MailProposal)))}

    def close(self):
        self.engine.dispose()


class _Started:
    def __init__(self, rig: Rig, cm):
        self.rig, self.cm = rig, cm

    def __enter__(self) -> Client:
        server = self.cm.__enter__()
        SP.assert_demo_health(server, SP.wait_for_health(server))
        return Client(server, self.rig)

    def __exit__(self, *exc):
        return self.cm.__exit__(*exc)


class Client:
    def __init__(self, server: SP.Server, rig: Rig):
        self.server, self.rig = server, rig
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy

    def call(self, method: str, path: str, who: str = OWNER) -> tuple[int, dict]:
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.port}{path}",
                                     data=b"{}" if method == "POST" else None, method=method,
                                     headers={**self.rig.headers[who], "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def send_without_reading(self, path: str, who: str = OWNER) -> http.client.HTTPConnection:
        """Send a POST and never read its response (the sync is stopped before it could answer)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        conn.request("POST", path, body=b"{}", headers={**self.rig.headers[who], "Content-Type": "application/json"})
        return conn

    def kill(self) -> None:
        self.server.proc.kill()
        self.server.proc.wait(timeout=SP.STOP_TIMEOUT_S)


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    r.close()


def test_a_stop_in_the_middle_of_a_sync_loses_only_the_open_page_and_the_restarted_sync_resumes_once(rig):
    sync = f"/api/v1/mailbox-scopes/{rig.sid}/sync"
    attachments = L.sha256_of(F.message("attachments"))

    # run 1: page 1 commits; page 2 stores one original's bytes, then the provider stalls; the server is killed
    with rig.start(faults="stall-after-4") as c:
        conn = c.send_without_reading(sync)
        deadline = time.monotonic() + WITHIN_S
        while time.monotonic() < deadline and not (rig.state()["batches"] == 1 and attachments in rig.files()):
            time.sleep(0.05)
        assert rig.state()["batches"] == 1 and attachments in rig.files(), (
            f"the sync did not reach the stall within {WITHIN_S:.0f}s\n{c.server.stderr()}")
        time.sleep(0.5)                                          # the fifth fetch is waiting inside page 2
        c.kill()
        conn.close()
    stopped = rig.state()
    assert len(FIRST_PAGE_PROPOSALS) == 3 and len(ALL_PROPOSALS) == 7
    assert stopped == {"keys": FIRST_PAGE, "objects": 3, "filings": 3, "batches": 1, "cursor": ("fxc1.1.3", 1),
                       "proposals": FIRST_PAGE_PROPOSALS}
    with rig.session() as s:                         # its bytes are in the store, but nothing refers to them
        assert s.get(EvidenceObject, attachments) is None
        assert s.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "mail.sync.refused")) \
            == 0

    # run 2: the restarted server resumes from the committed cursor; nothing lost, nothing twice
    with rig.start() as c:
        code, status = c.call("GET", "/api/v1/mail-sync/status", "ma")
        assert code == 200 and status["state"] == "ok", status
        code, body = c.call("POST", sync)
        assert code == 200, body
        assert (body["batches"], body["stored"], body["already_present"]) == (3, len(ALL_KEYS) - 3, 1), body
        assert body["proposals"] == len(ALL_PROPOSALS) - len(FIRST_PAGE_PROPOSALS), body
        done = rig.state()
        assert done == {"keys": ALL_KEYS, "objects": DISTINCT_BYTES, "filings": DISTINCT_BYTES, "batches": 4,
                        "cursor": (f"fxc1.1.{len(MP.FIXTURE_CHANGES)}", 4), "proposals": ALL_PROPOSALS}
        code, again = c.call("POST", sync)
        assert code == 200 and (again["batches"], again["stored"]) == (0, 0), again
        c.kill()
    assert rig.state() == done

    # run 3 (M2 after a restart): the held cursor replayed by a fresh server and provider stores nothing new
    with rig.start() as c:
        code, body = c.call("POST", sync)
        assert code == 200 and (body["batches"], body["stored"]) == (0, 0), body
        code, mine = c.call("GET", sync)
        assert code == 200 and (mine["cursor"], mine["batches"], mine["messages_stored"]) == ("held", 4,
                                                                                              len(ALL_KEYS))
    assert rig.state() == done

    # run 4: the provider's outage shows a degraded state, refuses the sync and changes nothing
    with rig.start(faults="outage") as c:
        code, status = c.call("GET", "/api/v1/mail-sync/status", "ma")
        assert code == 200 and (status["state"], status["effects"], status["mail_provider"]["status"]) == (
            "degraded", ["sync_refused"], "down"), status
        code, refused = c.call("POST", sync)
        assert code == 503, refused
    assert rig.state() == done
    with rig.session() as s:
        assert [e.detail for e in s.scalars(select(AuditEvent).where(AuditEvent.action == "mail.sync.refused"))] == \
            [{"reason": "provider_unavailable"}]
