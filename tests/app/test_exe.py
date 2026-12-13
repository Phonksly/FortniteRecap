"""
The web view's own settings, and the built exe from the inside.

The settings test runs the source (it reads the settings back from the real web view). The exe tests need `--exe`:
the exe starts with no Python on its PATH and none of Python's variables; it is a windowed program (so no reader
process can flash a console), it holds its icon, it runs its own Python from its unpack folder, it reads a replay in
a reader process of its own, and a clean quit leaves no process and no unpack folder behind.
"""
from __future__ import annotations

import ctypes
import json
import shutil
import struct
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[2]
PROBE = Path(__file__).with_name("web_view_probe.py")
IMAGE_SUBSYSTEM_WINDOWS_GUI = 2
APP_PROCESSES = {"fortniterecap.exe", "msedgewebview2.exe"}


def test_web_view_is_a_window_not_a_browser(app_test) -> None:
    process = app_test.desktop.start([sys.executable, str(PROBE), str(app_test.demos)], env=app_test.env,
                                     cwd=str(ROOT))
    assert process.wait(90) == 0, process.stderr.decode(errors="replace")[-2000:]
    seen = json.loads(process.stdout.decode().strip().splitlines()[-1])
    assert seen["pageLoaded"]
    assert seen["settings"] and not any(seen["settings"].values()), f"a browser feature is on: {seen['settings']}"
    assert seen["allowExternalDrop"] is False, "a file dropped on the window would replace the page"
    assert seen["pageStays"], "the page let itself be replaced by another address"
    assert seen["newWindowRequests"] == 2 and seen["browserOpened"] == [], seen
    # The copy button in the real web view: Python gets the name with the window as the clipboard's owner, the button
    # shows its check, and nothing opens in the browser (checked above).
    assert seen["copied"] == [["Quiet Walrus", True]], seen
    assert seen["checkShown"] is True


class Navigation:
    """A stand-in for WebView2's navigation-starting arguments."""

    def __init__(self, uri: str) -> None:
        self.Uri = uri
        self.Cancel = False


@pytest.mark.parametrize("uri, allowed", [
    ("file:///C:/Temp%20Folder/_MEI123/fortniterecap/ui/index.html", True),
    ("file:///C:/TEMPFO~1/_MEI9/FortniteRecap/UI/index.html", True),
    ("file:///c:/somewhere/fortniterecap/ui/index.html", True),
    ("https://example.com/fortniterecap/ui/index.html", False),
    ("https://fortnitetracker.com/profile/all/0123456789abcdef0123456789abcdef", False),
    ("file:///C:/replays/match.replay", False),
    ("about:blank", False),
])
def test_only_the_page_may_load(uri: str, allowed: bool) -> None:
    from fortniterecap.app import App

    navigation = Navigation(uri)
    App._on_navigation_starting(None, navigation)
    assert navigation.Cancel is (not allowed)


@pytest.fixture
def exe(exe_path: Path | None) -> Path:
    """The exe under test; these tests are skipped without --exe."""
    if exe_path is None:
        pytest.skip("needs --exe")
    return exe_path


def test_exe_is_windowed_and_holds_its_icon(exe: Path) -> None:
    data = exe.read_bytes()[:4096]
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe:pe + 4] == b"PE\0\0"
    subsystem = struct.unpack_from("<H", data, pe + 24 + 68)[0]  # the optional header's Subsystem field
    assert subsystem == IMAGE_SUBSYSTEM_WINDOWS_GUI, "a console program would open a console window"
    shell32 = ctypes.WinDLL("shell32")
    shell32.ExtractIconExW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    assert shell32.ExtractIconExW(str(exe), -1, None, None, 0) >= 1, "the exe has no icon"


def test_exe_reads_a_replay_with_its_own_python_and_quits_clean(app_test, exe: Path, replays_dir: Path) -> None:
    replay = min(replays_dir.glob("*.replay"), key=lambda p: p.stat().st_size, default=None)
    if replay is None:
        pytest.skip("the --replays folder has no replay")
    app_test.demos.mkdir(parents=True)
    shutil.copy(replay, app_test.demos / "UnsavedReplay-2026.01.01-20.00.00.replay")
    assert "python" not in app_test.env["PATH"].lower() and "VIRTUAL_ENV" not in app_test.env

    started = time.monotonic()
    app = app_test.start()
    names: set[str] = set()
    exe_pids: set[int] = set()
    stop = threading.Event()

    def watch() -> None:  # every process of the app's family while it reads: a console would show as conhost.exe
        while not stop.is_set():
            for process in app_test.family(app):
                try:
                    name = process.name().lower()
                except psutil.NoSuchProcess:
                    continue
                names.add(name)
                if name == "fortniterecap.exe":
                    exe_pids.add(process.pid)
            time.sleep(0.01)

    watcher = threading.Thread(target=watch)
    watcher.start()
    try:
        app_test.wait_view(lambda v: True, timeout=30, what="at all")
        first_view_s = time.monotonic() - started
        app_test.wait_view(lambda v: any(i["kind"] == "match" for i in v["sidebar"]), what="with the replay read")
    finally:
        stop.set()
        watcher.join()
    assert len(list((app_test.data / "cache" / "matches").glob("*.json"))) == 1
    assert names <= APP_PROCESSES, f"another program ran: {names - APP_PROCESSES}"
    assert len(exe_pids) >= 3, "the replay must be read in a reader process (boot, app and reader)"

    pythons = set()
    for process in app_test.family(app):
        try:
            pythons.update(m.path for m in process.memory_maps() if Path(m.path).name.lower().startswith("python3"))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    assert pythons and all(Path(p).is_relative_to(app_test.temp) for p in pythons), \
        f"the exe used a Python outside its unpack folder: {pythons}"

    app_test.quit_and_check_gone(app)
    assert list(app_test.temp.iterdir()) == [], "a clean quit leaves no unpack folder"
    print(f"\nexe {exe.stat().st_size / 1e6:.1f} MB, launch to first view {first_view_s:.2f} s")
