"""Per-user Windows credentials for an exact, previously checked SSH host key."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256
import sys


SUPPORTED = sys.platform == "win32"
_GENERIC = 1
_LOCAL_MACHINE = 2  # Persist for the same Windows user on this computer only.
_NOT_FOUND = 1168
_MAX_BLOB = 5 * 512


@dataclass(frozen=True)
class PasswordReply:
    value: str = field(repr=False)
    remember: bool = False


def target(host, key):
    # Windows compares credential names case-insensitively. Hex preserves every
    # fingerprint bit even when two base64 representations differ only by case.
    digest = sha256(key.asbytes()).hexdigest()
    return f"RV1103-Workstation/SSH/root@{host.lower()}:22/SHA256-{digest}"


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


@lru_cache(maxsize=1)
def _api():
    if not SUPPORTED:
        raise OSError("Windows Credential Manager unavailable")
    api = ctypes.WinDLL("advapi32.dll", use_last_error=True)
    pointer = ctypes.POINTER(_Credential)
    lookup = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredReadW.argtypes = lookup + [ctypes.POINTER(pointer)]
    api.CredWriteW.argtypes = [pointer, wintypes.DWORD]
    api.CredDeleteW.argtypes = lookup
    api.CredReadW.restype = api.CredWriteW.restype = api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def read(host, key):
    api = _api()
    result = ctypes.POINTER(_Credential)()
    if not api.CredReadW(target(host, key), _GENERIC, 0, ctypes.byref(result)):
        err = ctypes.get_last_error()
        if err == _NOT_FOUND:
            return None
        raise ctypes.WinError(err)
    try:
        item = result.contents
        size = item.CredentialBlobSize
        if (item.UserName != "root" or not item.CredentialBlob or not 0 < size <= _MAX_BLOB
                or size % 2):
            raise OSError("Invalid workstation credential")
        return ctypes.wstring_at(item.CredentialBlob, size // 2)
    finally:
        if result.contents.CredentialBlob:
            ctypes.memset(result.contents.CredentialBlob, 0, result.contents.CredentialBlobSize)
        api.CredFree(result)


def save(host, key, password):
    api = _api()
    data = bytearray(password, "utf-16-le")
    try:
        if not 0 < len(data) <= _MAX_BLOB:
            raise OSError("Invalid workstation credential length")
        blob = (ctypes.c_ubyte * len(data)).from_buffer(data)
        item = _Credential(Type=_GENERIC, TargetName=target(host, key), UserName="root",
                           Comment=f"RV1103 SSH · {key.fingerprint}", Persist=_LOCAL_MACHINE,
                           CredentialBlob=ctypes.addressof(blob), CredentialBlobSize=len(data))
        if not api.CredWriteW(ctypes.byref(item), 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        data[:] = b"\0" * len(data)


def forget(host, key):
    api = _api()
    if api.CredDeleteW(target(host, key), _GENERIC, 0):
        return True
    err = ctypes.get_last_error()
    if err == _NOT_FOUND:
        return False
    raise ctypes.WinError(err)
