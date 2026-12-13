"""
Puts text on the Windows clipboard, for the copy button of a player row. The page asks for it through the bridge, so
copying does not depend on the web view's clipboard permission or on the page having the focus.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
OPEN_TRIES = 10  # another program may hold the clipboard open for a moment
OPEN_WAIT_S = 0.02

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


def copy_text(text: str, owner: int = 0) -> bool:
    """Put ``text`` on the clipboard as Unicode text, in place of what was there. ``owner`` is the window that owns
    the clipboard's content (the app's window). False when the clipboard stays busy or Windows refuses."""
    data = text.encode("utf-16-le", "surrogatepass") + b"\0\0"
    for _ in range(OPEN_TRIES):
        if _user32.OpenClipboard(owner):
            break
        time.sleep(OPEN_WAIT_S)
    else:
        return False
    try:
        if not _user32.EmptyClipboard():
            return False
        memory = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not memory:
            return False
        pointer = _kernel32.GlobalLock(memory)
        if not pointer:
            _kernel32.GlobalFree(memory)
            return False
        ctypes.memmove(pointer, data, len(data))
        _kernel32.GlobalUnlock(memory)
        if not _user32.SetClipboardData(CF_UNICODETEXT, memory):
            _kernel32.GlobalFree(memory)
            return False
        return True  # the clipboard owns the memory now
    finally:
        _user32.CloseClipboard()
