"""
Tests of tools/hidden_desktop.py, the tool every real-window test runs through.

Safe to start from the user's desktop: each window here is made by a child process on a hidden desktop, and that
child refuses to make one when it finds itself on the default desktop.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

import psutil
import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import hidden_desktop  # noqa: E402

PYTHON = sys.executable

MAKE_WINDOW = r"""
import ctypes, sys, time
from ctypes import wintypes
sys.path.insert(0, sys.argv[2])
import hidden_desktop
name = hidden_desktop.desktop_name()
if name.lower() == "default":
    print("refused: on the default desktop", flush=True)
    sys.exit(99)
user32 = ctypes.WinDLL("user32")
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
WS_OVERLAPPEDWINDOW_VISIBLE = 0x10CF0000
hwnd = user32.CreateWindowExW(0, "STATIC", sys.argv[1], WS_OVERLAPPEDWINDOW_VISIBLE, 100, 100, 300, 200,
                              None, None, None, None)
print(f"desktop={name} window={bool(hwnd)} visible={bool(user32.IsWindowVisible(hwnd))}", flush=True)
time.sleep(30)
"""


def default_desktop_titles() -> set[str]:
    """Titles of every top-level window on the caller's desktop (the default one in a normal test run)."""
    user32 = ctypes.WinDLL("user32")
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    titles: set[str] = set()

    def collect(hwnd: int, _: int) -> bool:
        buffer = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buffer, 512)
        titles.add(buffer.value)
        return True

    user32.EnumWindows(callback_type(collect), 0)
    return titles


def test_output_and_exit_code_pass_through() -> None:
    code = "import sys; print('to out'); print('to err', file=sys.stderr); sys.exit(3)"
    result = hidden_desktop.run([PYTHON, "-c", code], timeout=60)
    assert result.returncode == 3
    assert result.stdout.strip() == b"to out"
    assert result.stderr.strip() == b"to err"


def test_command_line_passes_output_and_exit_code() -> None:
    code = "import sys; print('hello'); print('oops', file=sys.stderr); sys.exit(5)"
    result = subprocess.run([PYTHON, str(TOOLS / "hidden_desktop.py"), "--timeout", "60", "--", PYTHON, "-c", code],
                            capture_output=True, timeout=90)
    assert result.returncode == 5
    assert result.stdout.strip() == b"hello"
    assert result.stderr.strip() == b"oops"


def test_command_runs_on_another_desktop() -> None:
    code = "import sys; sys.path.insert(0, sys.argv[1]); import hidden_desktop; print(hidden_desktop.desktop_name())"
    result = hidden_desktop.run([PYTHON, "-c", code, str(TOOLS)], timeout=60)
    name = result.stdout.decode().strip()
    assert result.returncode == 0
    assert name and name.lower() != "default"
    assert name != hidden_desktop.desktop_name()


def test_timeout_ends_the_command() -> None:
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        hidden_desktop.run([PYTHON, "-c", "import time; print('started', flush=True); time.sleep(60)"], timeout=2)
    assert time.monotonic() - started < 20
    assert b"started" in (caught.value.output or b"")


def test_command_line_timeout_gives_exit_code_124() -> None:
    result = subprocess.run([PYTHON, str(TOOLS / "hidden_desktop.py"), "--timeout", "2", "--",
                             PYTHON, "-c", "import time; time.sleep(60)"], capture_output=True, timeout=60)
    assert result.returncode == hidden_desktop.TIMEOUT_EXIT_CODE
    assert b"timeout" in result.stderr


def test_grandchild_ends_with_the_job() -> None:
    code = ("import subprocess, sys; "
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); "
            "print(p.pid, flush=True)")
    result = hidden_desktop.run([PYTHON, "-c", code], timeout=60)
    assert result.returncode == 0
    grandchild = int(result.stdout.decode().strip())
    deadline = time.monotonic() + 10
    while psutil.pid_exists(grandchild) and time.monotonic() < deadline:
        try:
            if psutil.Process(grandchild).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.1)
    assert not psutil.pid_exists(grandchild)


def test_window_made_inside_is_not_on_the_default_desktop() -> None:
    assert hidden_desktop.desktop_name().lower() == "default", "run this test from the user's desktop"
    title = f"hidden-desktop-test-{uuid.uuid4().hex}"
    with hidden_desktop.HiddenDesktop() as desktop:
        process = desktop.start([PYTHON, "-c", MAKE_WINDOW, title, str(TOOLS)])
        deadline = time.monotonic() + 30
        while b"window=" not in process.stdout and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        line = process.stdout.decode()
        assert "window=True visible=True" in line, line + process.stderr.decode()
        assert title not in default_desktop_titles()
        process.kill()
    assert process.returncode is not None


def test_desktop_close_ends_running_processes() -> None:
    with hidden_desktop.HiddenDesktop() as desktop:
        process = desktop.start([PYTHON, "-c", "import time; time.sleep(120)"])
        pid = process.pid
        assert process.poll() is None
    assert process.returncode is not None
    assert not psutil.pid_exists(pid)
