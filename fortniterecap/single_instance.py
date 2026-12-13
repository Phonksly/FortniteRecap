"""One running app per data folder, and the way a second start talks to it.

The first instance owns a named Windows mutex and two named events, "show" and "quit". A second start finds the mutex
taken, sets "show" (the first instance brings its window to the front) and exits. `--quit` sets "quit" and waits until
the first instance has ended. The names hold a hash of the data folder's path, so an instance that uses another data
folder (a test with its own LOCALAPPDATA) never meets the real one.
"""

import ctypes
import hashlib
import os
import threading
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
INFINITE = 0xFFFFFFFF
ASFW_ANY = 0xFFFFFFFF

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenEventW.restype = wintypes.HANDLE
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL,
                                             wintypes.DWORD]
_kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]


def base_name(data_dir: Path) -> str:
    """The prefix of the mutex and event names: the app's name and a hash of the data folder's full path."""
    key = os.path.normcase(os.path.abspath(data_dir))
    return "Local\\FortniteRecap-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


class Instance:
    """The first instance's mutex and events. Keep it alive until the app has ended: Windows frees the names then."""

    def __init__(self, mutex: int, show: int, quit_: int) -> None:
        """Wrap the handles made by `claim`; a third, unnamed event stops the listening thread."""
        self._mutex = mutex
        self._events = (wintypes.HANDLE * 3)(show, quit_, _kernel32.CreateEventW(None, True, False, None))

    def listen(self, on_show: Callable[[], None], on_quit: Callable[[], None]) -> None:
        """Start a thread that calls on_show or on_quit when another start asks for it; `close` ends the thread."""
        threading.Thread(target=self._wait, args=(on_show, on_quit), name="instance", daemon=True).start()

    def _wait(self, on_show: Callable[[], None], on_quit: Callable[[], None]) -> None:
        """Wait for the show and quit events until `close` sets the stop event."""
        while True:
            which = _kernel32.WaitForMultipleObjects(3, self._events, False, INFINITE)
            if which == WAIT_OBJECT_0:
                on_show()
            elif which == WAIT_OBJECT_0 + 1:
                on_quit()
            else:
                return

    def close(self) -> None:
        """Stop listening and give the name free. Call it once, on the thread that called `claim`, at the very end."""
        _kernel32.SetEvent(self._events[2])
        _kernel32.ReleaseMutex(self._mutex)
        _kernel32.CloseHandle(self._mutex)


def claim(data_dir: Path) -> Instance | None:
    """Become the one instance for this data folder; None when another instance runs (it was asked to show itself)."""
    name = base_name(data_dir)
    # The events exist before the mutex, so a second start that sees the mutex always finds them.
    show = _kernel32.CreateEventW(None, False, False, name + "-show")
    quit_ = _kernel32.CreateEventW(None, False, False, name + "-quit")
    mutex = _kernel32.CreateMutexW(None, True, name)
    already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if not (show and quit_ and mutex):
        raise ctypes.WinError(ctypes.get_last_error())
    if not already_running:
        return Instance(mutex, show, quit_)
    # Our start was the user's action, so we may let the first instance take the foreground.
    _user32.AllowSetForegroundWindow(ASFW_ANY)
    _kernel32.SetEvent(show)
    for handle in (mutex, show, quit_):
        _kernel32.CloseHandle(handle)
    return None


def ask_to_quit(data_dir: Path, timeout_s: float = 30.0) -> bool:
    """Ask the running instance to quit and wait until it has ended. True when none runs any more."""
    name = base_name(data_dir)
    mutex = _kernel32.OpenMutexW(SYNCHRONIZE, False, name)
    if not mutex:
        return True
    try:
        event = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, name + "-quit")
        if event:
            _kernel32.SetEvent(event)
            _kernel32.CloseHandle(event)
        result = _kernel32.WaitForSingleObject(mutex, int(timeout_s * 1000))
        if result in (WAIT_OBJECT_0, WAIT_ABANDONED):
            _kernel32.ReleaseMutex(mutex)
            return True
        return False
    finally:
        _kernel32.CloseHandle(mutex)
