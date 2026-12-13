"""
Reads one finished replay in a process of its own and returns its match (``recap.build_recap``).

The Oodle decompressor (``ooz``) can crash its process on a damaged replay, so the parser never runs in the window's
process. The reader process runs at a low priority so a read never costs the game frames, shows no error box when it
crashes, and is ended when it takes too long. It uses multiprocessing's "spawn" with a module-level target, which
also works inside a one-file PyInstaller exe once ``multiprocessing.freeze_support()`` runs first.
"""
from __future__ import annotations

import ctypes
import multiprocessing
import threading
import time
from ctypes import wintypes
from multiprocessing.connection import Connection
from pathlib import Path

READ_TIMEOUT_S = 300.0  # a replay takes 0.3 to 3.2 s to read, longer at idle priority; this long means stuck
POLL_S = 0.25
JOIN_S = 5.0

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
IDLE_PRIORITY_CLASS = 0x00000040
SEM_FAILCRITICALERRORS = 0x0001
SEM_NOGPFAULTERRORBOX = 0x0002


def _quiet_process(background: bool) -> None:
    """Lowers this process's priority (the idle class for background reads) and turns off Windows' error boxes, so
    a crash in the decompressor ends the process silently."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetErrorMode.argtypes = [wintypes.UINT]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX)
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(),
                              IDLE_PRIORITY_CLASS if background else BELOW_NORMAL_PRIORITY_CLASS)


def _read_in_process(path: str, background: bool, conn: Connection) -> None:
    """The reader process: parses one replay and sends ("ok", match) or ("error", message) back."""
    try:
        _quiet_process(background)
        from fortniterecap.recap import build_recap
        from fortniterecap.replay_parser import parse_replay
        conn.send(("ok", build_recap(parse_replay(path))))
    except Exception as ex:
        text = ex.strerror if isinstance(ex, OSError) and ex.strerror else str(ex)
        conn.send(("error", f"{type(ex).__name__}: {text}"))
    finally:
        conn.close()


def read_replay(path: Path, *, background: bool = False, timeout_s: float = READ_TIMEOUT_S,
                cancel: threading.Event | None = None) -> tuple[str, object]:
    """
    Reads one finished replay in a new process: ("ok", match) or ("error", message). A crash or a read that takes
    longer than ``timeout_s`` is an error, never an exception. ``background`` runs the reader at the idle priority
    (the first start reads every replay in the folder while a match may be running). When ``cancel`` is set (the app
    quits), the reader process is ended within a fraction of a second. Blocks: call it from a thread.
    """
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_read_in_process, args=(str(path), background, send), daemon=True,
                          name="replay-reader")
    process.start()
    send.close()
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                process.terminate()
                return ("error", f"reading took longer than {timeout_s:g} s")
            if cancel is not None and cancel.is_set():
                process.terminate()
                return ("error", "reading was cancelled")
            if receive.poll(min(POLL_S, remaining)):
                return receive.recv()
            if not process.is_alive():
                if receive.poll(0):  # it sent its result right before it ended
                    return receive.recv()
                return ("error", f"the replay reader ended without a result (exit code {process.exitcode})")
    except (EOFError, OSError):
        return ("error", "the replay reader ended without a result")
    finally:
        receive.close()
        process.join(JOIN_S)
        if process.is_alive():
            process.terminate()
            process.join(JOIN_S)
