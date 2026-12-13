"""
AES-ECB decryption through Windows CNG (bcrypt.dll) via ctypes, for Fortnite replay chunks.

Standard library only: CNG ships with every supported Windows and ctypes is part of Python, so the app needs no
crypto package. Every call opens its own algorithm provider ("AES", ChainingModeECB) and its own key, and destroys
both before it returns, even on errors; the open costs about 3 us, noise next to the decryption itself.

Never put key bytes in a log or an exception message: errors here carry lengths and NTSTATUS codes only.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import POINTER, byref, c_char_p, c_long, c_uint, c_ulong, c_void_p, c_wchar_p

BLOCK_SIZE = 16

# CNG takes ULONG sizes; anything this large is a bug, not a replay chunk.
_MAX_INPUT = 0xFFFFFFF0

_ALGORITHM = "AES"
_CHAINING_MODE_PROPERTY = "ChainingMode"
_CHAINING_MODE_ECB = "ChainingModeECB"


_lib = None  # bcrypt.dll with its prototypes, loaded at the first decryption


def _bcrypt_path() -> str:
    """Full path of the system bcrypt.dll, so a stray copy next to the executable is never picked up."""
    try:
        kernel32 = ctypes.WinDLL("kernel32")
        get_system_directory = kernel32.GetSystemDirectoryW
        get_system_directory.argtypes = (c_wchar_p, c_uint)
        get_system_directory.restype = c_uint
        buf = ctypes.create_unicode_buffer(512)
        n = get_system_directory(buf, len(buf))
        if 0 < n < len(buf):
            return os.path.join(buf.value, "bcrypt.dll")
    except (AttributeError, OSError):
        pass
    return "bcrypt.dll"


def _prototype(fn, *argtypes):
    fn.argtypes = argtypes
    fn.restype = c_long  # NTSTATUS
    return fn


def _load():
    # A private WinDLL instance: the prototypes set here never leak into ctypes.windll.bcrypt users.
    lib = ctypes.WinDLL(_bcrypt_path())
    _prototype(lib.BCryptOpenAlgorithmProvider, POINTER(c_void_p), c_wchar_p, c_wchar_p, c_ulong)
    _prototype(lib.BCryptSetProperty, c_void_p, c_wchar_p, c_void_p, c_ulong, c_ulong)
    _prototype(lib.BCryptGenerateSymmetricKey,
               c_void_p, POINTER(c_void_p), c_void_p, c_ulong, c_char_p, c_ulong, c_ulong)
    _prototype(lib.BCryptDecrypt, c_void_p, c_char_p, c_ulong, c_void_p, c_void_p, c_ulong,
               c_void_p, c_ulong, POINTER(c_ulong), c_ulong)
    _prototype(lib.BCryptDestroyKey, c_void_p)
    _prototype(lib.BCryptCloseAlgorithmProvider, c_void_p, c_ulong)
    return lib


def _bcrypt():
    global _lib
    if _lib is None:
        _lib = _load()
    return _lib


def _check(function: str, status: int) -> None:
    """A failed CNG call as an OSError with its NTSTATUS code."""
    if status != 0:
        raise OSError(f"{function} failed with NTSTATUS 0x{status & 0xFFFFFFFF:08X}")


def decrypt_ecb(data, key) -> bytes:
    """AES-ECB decrypt, no padding removed. len(data) must be a multiple of 16; the key is the replay's 32-byte key
    (replay_file checks its length)."""
    key = bytes(key)
    if not isinstance(data, bytes):
        data = bytes(data)
    size = len(data)
    if size % BLOCK_SIZE:
        raise ValueError(f"AES-ECB input must be a multiple of {BLOCK_SIZE} bytes, got {size}")
    if size > _MAX_INPUT:
        raise ValueError(f"AES-ECB input too large: {size} bytes")
    if size == 0:
        return b""

    lib = _bcrypt()
    alg = c_void_p()
    _check("BCryptOpenAlgorithmProvider", lib.BCryptOpenAlgorithmProvider(byref(alg), _ALGORITHM, None, 0))
    try:
        mode = ctypes.create_unicode_buffer(_CHAINING_MODE_ECB)  # the property value includes its terminator
        _check("BCryptSetProperty", lib.BCryptSetProperty(
            alg, _CHAINING_MODE_PROPERTY, ctypes.cast(mode, c_void_p), ctypes.sizeof(mode), 0))
        key_handle = c_void_p()
        # pbKeyObject NULL + cbKeyObject 0: CNG owns the key object memory and frees it in BCryptDestroyKey.
        _check("BCryptGenerateSymmetricKey", lib.BCryptGenerateSymmetricKey(
            alg, byref(key_handle), None, 0, key, len(key), 0))
        try:
            out = ctypes.create_string_buffer(size)
            written = c_ulong(0)
            # dwFlags 0: no padding, ECB takes no IV.
            _check("BCryptDecrypt", lib.BCryptDecrypt(key_handle, data, size, None, None, 0, out, size,
                                                      byref(written), 0))
            if written.value != size:
                raise OSError(f"BCryptDecrypt wrote {written.value} bytes, expected {size}")
            return out.raw
        finally:
            lib.BCryptDestroyKey(key_handle)
    finally:
        lib.BCryptCloseAlgorithmProvider(alg, 0)
