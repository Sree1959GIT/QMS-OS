"""Where the long-lived access to the live test mailbox is kept: Windows Credential Manager (MVP-4 slice 14c, part 2;
R-131, R-171). Mode ``live`` in the application; the tests use an invented entry, or none.

One generic entry, named like the ``secret_ref`` of the approved connection. Windows keeps it for the Windows user this
process runs as, encrypted, and on this computer only (``CRED_PERSIST_LOCAL_MACHINE``: it is not carried along to
another one). Every program of that user can read it, which is why QMS OS runs as a Windows user of its own for the test
(``docs/SLICE-14C-DECISIONS.md``, point 3). Any other operating system is refused.

Nothing here writes a file or a log, and no error repeats what an entry holds."""
from __future__ import annotations

import sys
from typing import Protocol

NOT_WINDOWS = "the key of a live mailbox is kept in Windows Credential Manager only: this is not Windows"
MAX_BYTES = 2560                                      # CRED_MAX_CREDENTIAL_BLOB_SIZE


class KeyStoreError(Exception):
    """The store cannot be used, in fixed words."""


class KeyStore(Protocol):
    def read(self, name: str) -> bytes | None:
        """What the entry holds, or None when there is none."""

    def write(self, name: str, secret: bytes) -> None: ...

    def delete(self, name: str) -> bool:
        """Whether there was an entry to delete."""


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _GENERIC, _LOCAL_MACHINE, _NOT_FOUND = 1, 2, 1168

    class _Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    _api = ctypes.WinDLL("advapi32", use_last_error=True)
    _api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.POINTER(ctypes.POINTER(_Credential))]
    _api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    _api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _api.CredFree.argtypes = [ctypes.c_void_p]
    _api.CredReadW.restype = _api.CredWriteW.restype = _api.CredDeleteW.restype = wintypes.BOOL
    _api.CredFree.restype = None

    class WindowsKeys:
        """The generic entries of the Windows user this process runs as."""

        def read(self, name: str) -> bytes | None:
            found = ctypes.POINTER(_Credential)()
            if not _api.CredReadW(name, _GENERIC, 0, ctypes.byref(found)):
                if ctypes.get_last_error() == _NOT_FOUND:
                    return None
                raise KeyStoreError("Windows Credential Manager could not be read")
            try:
                c = found.contents
                return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
            finally:
                _api.CredFree(found)

        def write(self, name: str, secret: bytes) -> None:
            if len(secret) > MAX_BYTES:
                raise KeyStoreError("the key is too long for Windows Credential Manager")
            blob = ctypes.create_string_buffer(secret, len(secret))
            c = _Credential(Type=_GENERIC, TargetName=name, Comment="QMS OS: access to the live test mailbox",
                            CredentialBlobSize=len(secret), CredentialBlob=ctypes.cast(blob, ctypes.c_void_p),
                            Persist=_LOCAL_MACHINE, UserName="QMS OS")
            if not _api.CredWriteW(ctypes.byref(c), 0):
                raise KeyStoreError("Windows Credential Manager did not store the key")

        def delete(self, name: str) -> bool:
            if _api.CredDeleteW(name, _GENERIC, 0):
                return True
            if ctypes.get_last_error() == _NOT_FOUND:
                return False
            raise KeyStoreError("Windows Credential Manager did not delete the key")


def system_keys() -> KeyStore:
    """The store of this computer, or a refusal on anything but Windows."""
    if sys.platform == "win32":
        return WindowsKeys()
    raise KeyStoreError(NOT_WINDOWS)
