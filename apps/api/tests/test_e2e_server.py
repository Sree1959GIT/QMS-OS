"""The browser tests' server (tests/e2e_server.py; R-98): no shared SQLite connection between worker threads, and crash
evidence in the server log.

CI ``main`` run #100 and pull request #51 run 48053461632 attempt 1 lost the server to a segmentation fault: the
in-memory ``sqlite://`` engine (``StaticPool``) hands one ``sqlite3`` connection to every FastAPI worker thread, and the
browser's concurrent requests used it from two threads at once.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import e2e_server
from sqlalchemy import select, text
from sqlalchemy.pool import StaticPool

from qms_os import models
from qms_os.db import make_sessionmaker

THREADS = 8
SECONDS = 2.0


def test_engine_gives_each_thread_its_own_connection(tmp_path: Path) -> None:
    engine = e2e_server.build_engine(tmp_path)
    try:
        assert not isinstance(engine.pool, StaticPool)
        assert (tmp_path / e2e_server.DB_FILE).is_file()
        seen: dict[int, int] = {}
        barrier = threading.Barrier(THREADS)

        def grab(n: int) -> None:
            with engine.connect() as conn:
                barrier.wait(timeout=10)  # every thread holds a connection at the same moment
                seen[n] = id(conn.connection.dbapi_connection)

        ts = [threading.Thread(target=grab, args=(n,)) for n in range(THREADS)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert len(set(seen.values())) == THREADS
    finally:
        engine.dispose()


def test_concurrent_sessions_on_the_fixture_complete_without_error(tmp_path: Path) -> None:
    """The access pattern that crashed the in-memory engine (8 threads, sessions reading and committing at once)."""
    engine = e2e_server.build_engine(tmp_path)
    sessions = make_sessionmaker(engine)
    tables = [m for m in vars(models).values() if isinstance(m, type) and hasattr(m, "__table__")][:12]
    errors: list[str] = []
    done = [0]
    stop = time.monotonic() + SECONDS

    def work() -> None:
        while time.monotonic() < stop:
            try:
                with sessions() as s:
                    for t in tables:
                        s.execute(select(t).limit(20)).all()
                    s.execute(text("SELECT count(*) FROM sqlite_master")).scalar()
                    s.commit()
                done[0] += 1
            except Exception as exc:  # noqa: BLE001 - collected and asserted below
                errors.append(f"{type(exc).__name__}: {exc}")

    try:
        ts = [threading.Thread(target=work) for _ in range(THREADS)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        engine.dispose()
    assert errors == []
    assert done[0] >= THREADS


def test_server_log_receives_the_fatal_signal_traceback(tmp_path: Path) -> None:
    """A real SIGSEGV in a child process: the log keeps the versions line and faulthandler's dump (R-98)."""
    log = tmp_path / "e2e-server.log"
    tests_dir = Path(__file__).resolve().parent
    code = ("import sys, faulthandler; sys.path.insert(0, sys.argv[1]); import e2e_server; "
            "e2e_server.open_server_log(sys.argv[2]); faulthandler._sigsegv()")
    proc = subprocess.run([sys.executable, "-c", code, str(tests_dir), str(log)], capture_output=True, timeout=120,
                          cwd=tests_dir.parent)
    assert proc.returncode != 0
    content = log.read_text(encoding="utf-8")
    assert content.startswith("e2e server pid=")
    assert "faulthandler=True" in content
    assert "Fatal Python error: Segmentation fault" in content
    assert "Current thread" in content or "Thread 0x" in content


def test_the_database_holds_the_records_the_record_screens_show(tmp_path: Path) -> None:
    """MVP-3 slice 7 (R-122): FXD-01 to FXD-07 and, made through the skills service, an approved and a proposed skill
    version and a proposed role profile; every digest a full SHA-256; no original stored."""
    engine = e2e_server.build_engine(tmp_path)
    try:
        with make_sessionmaker(engine)() as s:
            docs = {d.doc_ref: d.status for d in s.scalars(select(models.Document))}
            assert docs == {**{f"FXD-0{n}": "active" for n in range(1, 7)}, "FXD-07": "obsolete"}
            versions = [(v.status, v.allowed_data_class, len(v.digest))
                        for v in s.scalars(select(models.SkillVersion).order_by(models.SkillVersion.id))]
            assert versions == [("approved", "internal", 64), ("proposed", "confidential", 64)]
            profiles = [(p.profile_key, p.status, len(p.digest)) for p in s.scalars(select(models.AgentRoleProfile))]
            assert profiles == [("quality", "proposed", 64)]
            assert s.scalar(text("select count(*) from evidence_objects")) == 0
    finally:
        engine.dispose()


def test_a_run_that_left_mail_originals_does_not_stop_the_next_one(tmp_path: Path, monkeypatch) -> None:
    """The store keeps its originals read-only and Windows does not delete such files, so a server killed by Playwright
    would leave a folder in which the next one cannot start (R-163)."""
    monkeypatch.setattr(e2e_server.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(e2e_server.L, "git_work_tree_of", e2e_server.L.git_work_tree_of)    # put back afterwards
    folder = e2e_server.fresh_folder(1)
    e2e_server.evidence_store(folder).put(b"left behind (fixture)")
    assert e2e_server.fresh_folder(1) == folder and list(folder.iterdir()) == []
