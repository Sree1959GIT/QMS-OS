"""The folder that holds the vaults (MVP-4 slice 9; R-133 A, R-149): synthetic only, integration mode ``test``.

Layout: ``<root>/<vault id>/revision-<id>.md``. The root is an existing absolute folder outside every Git work tree
(as R-50's store) holding the marker file written by ``python -m qms_os.vault init-vaults``; operational mode is
refused. A path is built only from a vault id the server derived and a revision id; no document title, reference or
caller-supplied name is ever in it, and a vault folder that is a link to somewhere else is refused.

Unlike an evidence original, a note is replaced and removed: it is derived and can be rebuilt. Only files named as
above are touched; anything else a person keeps in a vault folder is left alone. This module decides no access.
"""
from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

from ..auth.keys import git_work_tree_of

VAULT_ENV = "QMS_VAULT_DIR"
MARKER = "QMS-SYNTHETIC-VAULTS.txt"
MARKER_TEXT = ("QMS OS agent vaults (R-133): derived notes from synthetic fixtures only. Never place real organisation "
               "documents here.\n")
VAULT_ID = re.compile(r"v1\.local\.a([1-9][0-9]{0,17})\.[a-z]{1,16}")


class VaultRefused(Exception):
    """The vaults cannot be used here: operational mode, a folder inside a Git work tree, a missing marker or a link."""


def _outside_git(p: Path) -> None:
    tree = git_work_tree_of(p)
    if tree is not None:
        raise VaultRefused(f"refusing vaults inside the Git work tree {tree}; choose a folder outside it")


def _absolute(root: str | os.PathLike, qms_mode: str) -> Path:
    if qms_mode == "operational":
        raise VaultRefused("vaults hold synthetic fixtures only; operational mode is refused (R-133)")
    p = Path(root)
    if not p.is_absolute():
        raise VaultRefused("the vaults folder must be an absolute path")
    return p


def init_vaults(root: str | os.PathLike, qms_mode: str) -> Path:
    p = _absolute(root, qms_mode)
    _outside_git(p.parent if not p.exists() else p)
    p.mkdir(parents=True, exist_ok=True)
    with open(p / MARKER, "x", encoding="utf-8") as f:
        f.write(MARKER_TEXT)
    return p.resolve()


class VaultFolder:
    integration_mode = "test"

    def __init__(self, root: str | os.PathLike, *, qms_mode: str):
        p = _absolute(root, qms_mode)
        if not p.is_dir() or not (p / MARKER).is_file():
            raise VaultRefused(f"{p} is not a vaults folder; create it with python -m qms_os.vault init-vaults")
        _outside_git(p)
        self.root = p.resolve()

    def _vault(self, vault_id: str) -> Path:
        if not VAULT_ID.fullmatch(vault_id):
            raise VaultRefused("not a vault id")
        p = self.root / vault_id
        if p.resolve() != p:
            raise VaultRefused(f"the vault folder {vault_id} is a link; refusing to follow it")
        return p

    @staticmethod
    def name_of(revision_id: int) -> str:
        return f"revision-{int(revision_id)}.md"

    def path_of(self, vault_id: str, revision_id: int) -> Path:
        return self._vault(vault_id) / self.name_of(revision_id)

    def read(self, vault_id: str, revision_id: int) -> bytes | None:
        """The note's bytes as they are now, or None if there is no such file or it is a link."""
        p = self.path_of(vault_id, revision_id)
        if not p.is_file() or p.resolve() != p:
            return None
        return p.read_bytes()

    def write(self, vault_id: str, revision_id: int, data: bytes) -> None:
        final = self.path_of(vault_id, revision_id)
        final.parent.mkdir(exist_ok=True)
        tmp = final.parent / f".{uuid.uuid4().hex}.part"
        try:
            with open(tmp, "xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, final)
        finally:
            tmp.unlink(missing_ok=True)

    def remove(self, vault_id: str, revision_id: int) -> bool:
        """Remove the note (a link is removed, not followed); whether there was one."""
        try:
            self.path_of(vault_id, revision_id).unlink()
        except FileNotFoundError:
            return False
        return True

    def vaults_of(self, agent_id: int) -> list[str]:
        """The ids of the folders that belong to one agent, in any role."""
        return sorted(p.name for p in self.root.iterdir()
                      if (m := VAULT_ID.fullmatch(p.name)) and int(m.group(1)) == agent_id)

    def names(self, vault_id: str) -> list[str]:
        p = self._vault(vault_id)
        return sorted(f.name for f in p.iterdir()) if p.is_dir() else []

    def drop_if_empty(self, vault_id: str) -> None:
        p = self._vault(vault_id)
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()
