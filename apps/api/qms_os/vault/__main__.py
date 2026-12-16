"""python -m qms_os.vault COMMAND  (synthetic fixtures only, mode ``test``; R-133 A, R-149)

  init-vaults DIR               create the vaults folder and its marker file (outside any Git work tree)
  sync (--agent ID | --all)     read hand-edited notes back as proposals, then export the agent's vault;
                                --all includes revoked agents, whose notes are removed

``sync`` needs QMS_VAULT_DIR, QMS_EVIDENCE_DIR and QMS_DATABASE_URL. Both commands refuse operational mode. The edits
read back are committed before any file is written. Nothing here approves a proposal.
"""
from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import select

from ..db import make_engine, make_sessionmaker, prepare_schema
from ..evidence.contract import StoreRefused
from ..evidence.local import EVIDENCE_ENV, LocalContentStore
from ..models import AgentProfile
from ..policy import load_context
from ..services.common import ServiceError
from . import service as V
from .folder import VAULT_ENV, VaultFolder, VaultRefused, init_vaults


def _need(env, name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise VaultRefused(f"set {name}")
    return value


def main(argv: list[str] | None = None, env=None) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(prog="python -m qms_os.vault")
    sub = ap.add_subparsers(dest="cmd", required=True)
    init = sub.add_parser("init-vaults", help="create the vaults folder and its marker file")
    init.add_argument("folder")
    sync = sub.add_parser("sync", help="read hand edits back as proposals, then export")
    which = sync.add_mutually_exclusive_group(required=True)
    which.add_argument("--agent", type=int)
    which.add_argument("--all", action="store_true")
    args = ap.parse_args(argv)
    try:
        mode = load_context(env=env).mode.value
        if args.cmd == "init-vaults":
            print(f"created {init_vaults(args.folder, mode)}")
            return 0
        folder = VaultFolder(_need(env, VAULT_ENV), qms_mode=mode)
        store = LocalContentStore(_need(env, EVIDENCE_ENV), qms_mode=mode)
        engine = make_engine(_need(env, "QMS_DATABASE_URL"))
        prepare_schema(engine)
        with make_sessionmaker(engine)() as s:
            s.info.update(actor_kind="operator", channel="cli")
            ids = list(s.scalars(select(AgentProfile.id).order_by(AgentProfile.id))) if args.all else [args.agent]
            for agent_id in ids:
                edits = V.read_back(s, store, folder, agent_id)
                s.commit()
                r = V.export(s, store, folder, agent_id)
                s.commit()
                for e in edits:
                    print(f"agent {agent_id}: edit of revision {e.revision_id} {e.outcome}"
                          + (f" ({e.reason})" if e.reason else "")
                          + (f" as proposal {e.proposal_id}" if e.proposal_id else ""))
                print(f"agent {agent_id}: {len(r.written)} written, {len(r.unchanged)} unchanged, {len(r.removed)} "
                      f"removed, {len(r.left_out)} left out, {len(r.held)} held, {len(r.other_files)} other files")
        engine.dispose()
        return 0
    except (VaultRefused, StoreRefused, ServiceError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
