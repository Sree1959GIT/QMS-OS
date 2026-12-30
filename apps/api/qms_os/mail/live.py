"""The one setting for a live test mailbox: ``QMS_LIVE_MAILBOX_FILE`` (MVP-4 slice 14c, part 1; R-131, R-170).

It names a file outside the repository that holds exactly one plain lower-case e-mail address and nothing else. For that
one address, and no other, a connection proposal may name mode ``live`` (``connectors/service.py``) and a mailbox scope
may name the mailbox (``services/mailbox.py``). The rule for messages does not change: every address and message id in a
mail stays under ``.example`` (R-141).

The file is read once, when the application starts, and the address is handed on from there; nothing here keeps it.
Demo mode only. Anything else is a start-up error, and **no error repeats the file's content or its path**. Without the
setting everything is as before. The setting offers no provider and opens no connection."""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from ..auth.keys import git_work_tree_of
from ..policy import Mode
from ..providers.registry import ProviderConfigError

LIVE_MAILBOX_ENV = "QMS_LIVE_MAILBOX_FILE"
ADDRESS_LIMIT = 200                                   # as ``mailbox_ref`` and the mailbox of a connection
_NAME = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ADDRESS = re.compile(rf"(?=[^@]{{1,64}}@)[a-z0-9_+-]+(?:\.[a-z0-9_+-]+)*"
                      rf"@(?:{_NAME}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])")


def _only_address(data: bytes) -> str | None:
    """The one address of the file, with at most one line end after it, or None for anything else."""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    text = text.removesuffix("\n").removesuffix("\r")
    if len(text) > ADDRESS_LIMIT or not _ADDRESS.fullmatch(text) or text.endswith(".example"):
        return None
    return text


def live_mailbox(mode: Mode, env: Mapping[str, str]) -> str | None:
    """The address ``QMS_LIVE_MAILBOX_FILE`` stands for, None without the setting, or a start-up error."""
    raw = env.get(LIVE_MAILBOX_ENV)
    if raw is None:
        return None
    if mode is not Mode.DEMO:
        raise ProviderConfigError(f"{LIVE_MAILBOX_ENV} is for demo mode only")
    try:
        path = Path(raw)
        absolute, inside = path.is_absolute(), path.is_absolute() and git_work_tree_of(path) is not None
        data = b""
        if absolute and not inside:
            with open(path, "rb") as f:
                data = f.read(ADDRESS_LIMIT + 3)
    except (OSError, ValueError):
        raise ProviderConfigError(f"the file named by {LIVE_MAILBOX_ENV} is missing or unreadable") from None
    if not absolute:
        raise ProviderConfigError(f"{LIVE_MAILBOX_ENV} must be the absolute path of a file")
    if inside:
        raise ProviderConfigError(f"the file named by {LIVE_MAILBOX_ENV} must be outside every Git work tree")
    address = _only_address(data)
    if address is None:
        raise ProviderConfigError(f"the file named by {LIVE_MAILBOX_ENV} must hold exactly one plain lower-case e-mail "
                                  "address, not under .example, and nothing else")
    return address
