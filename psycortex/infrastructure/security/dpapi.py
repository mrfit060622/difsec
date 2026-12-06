"""Windows DPAPI (CryptProtectData/CryptUnprotectData) wrapper for encrypting credentials at
rest in the `credenciais` table (see infrastructure/db/models.py:CredentialModel).

Deliberately not a symmetric-key scheme (e.g. Fernet): DPAPI derives its encryption key from the
Windows machine/service-account secret store, so there is no master key file or environment
variable to generate, rotate, back up, or accidentally leak — the encrypted blob is only ever
useful on this machine, decryptable by any process running as a local account (CRYPTPROTECT_
LOCAL_MACHINE), which matches running the app as a Windows Service (scripts/windows-service.ps1)
under a service account that may differ from whoever seeded the credentials interactively.

Windows-only by construction (ctypes.windll doesn't exist elsewhere) — consistent with this
deployment's target (see README's "Run as a Windows Service" section).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes

_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_CRYPTPROTECT_LOCAL_MACHINE = 0x4
_FLAGS = _CRYPTPROTECT_UI_FORBIDDEN | _CRYPTPROTECT_LOCAL_MACHINE


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _to_blob(data: bytes, keepalive: list) -> _DataBlob:
    # keepalive holds a reference to the buffer so it isn't garbage-collected before the WinAPI
    # call reads it — ctypes.cast() alone doesn't keep the original buffer alive.
    buf = ctypes.create_string_buffer(data, len(data))
    keepalive.append(buf)
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _from_blob(blob: _DataBlob) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def encrypt(plaintext: bytes) -> bytes:
    keepalive: list = []
    in_blob = _to_blob(plaintext, keepalive)
    out_blob = _DataBlob()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, _FLAGS, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(f"CryptProtectData failed: {ctypes.WinError()}")
    return _from_blob(out_blob)


def decrypt(ciphertext: bytes) -> bytes:
    keepalive: list = []
    in_blob = _to_blob(ciphertext, keepalive)
    out_blob = _DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, _FLAGS, ctypes.byref(out_blob)
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed: {ctypes.WinError()}")
    return _from_blob(out_blob)
