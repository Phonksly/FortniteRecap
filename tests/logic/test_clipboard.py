"""
The clipboard of the copy button (clipboard.py): text put there reads back the same, and a clipboard that another
program holds open gives False.

The clipboard belongs to a window station, so the copies run in a child process that moves to a window station of
its own first: the user's clipboard is never touched (its sequence number, which counts every change, stays the same).
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CHILD = r"""
import ctypes, json, sys, threading
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.CreateWindowStationW.restype = wintypes.HANDLE
user32.CreateWindowStationW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
user32.SetProcessWindowStation.argtypes = [wintypes.HANDLE]
user32.CreateDesktopW.restype = wintypes.HANDLE
user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.c_void_p]
user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]

station = user32.CreateWindowStationW(None, 0, 0x37F, None)  # WINSTA_ALL_ACCESS
assert station and user32.SetProcessWindowStation(station), ctypes.get_last_error()
desktop = user32.CreateDesktopW("clipboard-test", None, None, 0, 0x10000000, None)  # GENERIC_ALL
assert desktop and user32.SetThreadDesktop(desktop), ctypes.get_last_error()

sys.path.insert(0, sys.argv[1])
from fortniterecap import clipboard


def read():
    assert user32.OpenClipboard(None)
    try:
        memory = user32.GetClipboardData(clipboard.CF_UNICODETEXT)
        pointer = kernel32.GlobalLock(memory)
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(memory)
    finally:
        user32.CloseClipboard()


answers = [[clipboard.copy_text(text), read()] for text in json.loads(sys.argv[2])]

# Another program holds the clipboard open: here a message-only window of another thread, which counts the same way.
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID]
user32.DestroyWindow.argtypes = [wintypes.HWND]
HWND_MESSAGE = wintypes.HWND(-3)
opened, release = threading.Event(), threading.Event()
def hold():
    user32.SetThreadDesktop(desktop)
    window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None)
    assert window and user32.OpenClipboard(window)
    opened.set()
    release.wait()
    user32.CloseClipboard()
    user32.DestroyWindow(window)
holder = threading.Thread(target=hold)
holder.start()
opened.wait()
busy = clipboard.copy_text("while it is held")
release.set()
holder.join()
print(json.dumps({"answers": answers, "busy": busy, "after": read()}))
"""

TEXTS = ["Quiet Walrus", "Ñandú Äpfel 東京 \U0001F98A", "a" * 300]


def test_text_reads_back_the_same_and_the_users_clipboard_is_untouched() -> None:
    sequence = ctypes.windll.user32.GetClipboardSequenceNumber
    before = sequence()
    done = subprocess.run([sys.executable, "-c", CHILD, str(ROOT), json.dumps(TEXTS)], capture_output=True,
                          text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["answers"] == [[True, text] for text in TEXTS]
    assert seen["busy"] is False, "a clipboard held by another program gives False"
    assert seen["after"] == TEXTS[-1], "a failed copy leaves the clipboard as it was"
    assert sequence() == before, "the user's clipboard was changed"
