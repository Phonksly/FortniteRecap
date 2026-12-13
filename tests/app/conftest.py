"""
Helpers for the tests of the real window.

These tests open real windows, so they run only on a hidden desktop. Run them like this, from the repo root:

    .venv\\Scripts\\python.exe tools\\hidden_desktop.py -- .venv\\Scripts\\python.exe -m pytest tests/app -q

Add `--exe dist\\FortniteRecap.exe` to run the same tests against the built exe, and `--replays DIR` (a folder with a
few small finished replays, copied there for the test) for the flow tests. When pytest finds itself on the user's
desktop, it stops before any of these tests runs (test_hidden_desktop.py may run anywhere).

Each app gets its own LOCALAPPDATA in a temp folder, so its data, its settings (the sound is off) and its default
Demos folder are the test's own, and its one-instance name never meets a real app. FORTNITERECAP_NO_UPDATE_CHECK
turns the update check off, and its web requests go to a proxy address where nothing listens, so a skin download fails
at once and nothing reaches the network.

The exe starts with no Python folder on its PATH and without Python's or the venv's variables (as on a user's PC),
and with TEMP in the test's folder, so a test can see that a clean quit leaves no unpack folder behind.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Callable

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import hidden_desktop  # noqa: E402

PROBE = Path(__file__).with_name("window_probe.py")
DEAD_PROXY = "http://127.0.0.1:9"  # nothing listens there, so every web request fails at once
ANYWHERE = {"test_hidden_desktop.py"}
NEEDS_USER_DESKTOP = {"test_window_made_inside_is_not_on_the_default_desktop"}  # compares with the user's desktop


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Refuse to open a window on the user's desktop; on a hidden one, skip the test that needs the user's desktop."""
    on_user_desktop = hidden_desktop.desktop_name().lower() == "default"
    window_tests = [item for item in items if item.path.parent == Path(__file__).parent
                    and item.path.name not in ANYWHERE]
    if window_tests and on_user_desktop:
        pytest.exit("tests/app open real windows: run them through tools/hidden_desktop.py (see tests/app/conftest.py)",
                    returncode=2)
    if not on_user_desktop:
        for item in items:
            if item.name in NEEDS_USER_DESKTOP:
                item.add_marker(pytest.mark.skip(reason="needs the user's desktop: run test_hidden_desktop.py alone"))


def is_python_folder(folder: str) -> bool:
    """A PATH entry that would let a program find a Python: it holds python.exe or a Python DLL, or names Python."""
    if "python" in folder.lower() or ".venv" in folder.lower():
        return True
    path = Path(folder)
    try:
        return (path / "python.exe").exists() or any(path.glob("python3*.dll"))
    except OSError:
        return False


def exe_environment(env: dict[str, str]) -> dict[str, str]:
    """The environment for the exe: no Python folder on PATH and none of Python's or the venv's variables, so the exe
    must bring its own Python (a user's PC has none)."""
    clean = {name: value for name, value in env.items()
             if not name.upper().startswith("PYTHON") and name.upper() not in ("VIRTUAL_ENV", "PYVENV_LAUNCHER__")}
    clean["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p and not is_python_folder(p))
    return clean


class AppUnderTest:
    """One test's app: its folders, its environment, and the processes it started on one hidden desktop."""

    def __init__(self, base: Path, exe: Path | None, desktop: hidden_desktop.HiddenDesktop) -> None:
        self.base = base
        self.exe = exe
        self.desktop = desktop
        self.local = base / "local"
        self.data = self.local / "FortniteRecap"
        self.demos = self.local / "FortniteGame" / "Saved" / "Demos"
        self.view_file = base / "view.json"
        self.local.mkdir(parents=True, exist_ok=True)
        self.env = dict(os.environ)
        for name in ("NO_PROXY", "no_proxy"):
            self.env.pop(name, None)
        self.env.update(LOCALAPPDATA=str(self.local), FORTNITERECAP_VIEW_FILE=str(self.view_file),
                        FORTNITERECAP_NO_UPDATE_CHECK="1", HTTP_PROXY=DEAD_PROXY, HTTPS_PROXY=DEAD_PROXY)
        self.temp = base / "temp"  # the exe unpacks itself here; a clean quit must leave it empty
        if exe is not None:
            self.temp.mkdir()
            self.env = exe_environment(self.env)
            self.env.update(TEMP=str(self.temp), TMP=str(self.temp))
        self.main: hidden_desktop.HiddenProcess | None = None  # the running app (not a second start, not --quit)

    def command(self, *args: str) -> list[str]:
        """The app's command line: the exe, or this Python running the package."""
        if self.exe is not None:
            return [str(self.exe), *args]
        return [sys.executable, "-m", "fortniterecap", *args]

    def start(self, *args: str) -> hidden_desktop.HiddenProcess:
        """Start the app (or a second start, or --quit) on the test's desktop."""
        process = self.desktop.start(self.command(*args), env=self.env, cwd=str(ROOT))
        if "--quit" not in args and (self.main is None or not psutil.pid_exists(self.main.pid)):
            self.main = process
        return process

    def view(self) -> dict | None:
        """The last view the app gave its page, or None before the first."""
        try:
            return json.loads(self.view_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def settings(self) -> dict:
        """The app's settings file."""
        return json.loads((self.data / "settings.json").read_text(encoding="utf-8"))

    def save_settings(self, values: dict) -> None:
        """Write the app's settings file before a start."""
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "settings.json").write_text(json.dumps(values), encoding="utf-8")

    def wait_view(self, test: Callable[[dict], bool], timeout: float = 60, what: str = "") -> dict:
        """Poll the view file every 20 ms until a view passes the test."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            view = self.view()
            if view is not None and test(view):
                return view
            self._check_alive()
            time.sleep(0.02)
        raise AssertionError(f"no view {what} within {timeout} s; last view: {json.dumps(self.view())[:600]}")

    def _check_alive(self) -> None:
        """Fail at once when the app ended by itself."""
        if self.main is not None and not psutil.pid_exists(self.main.pid):
            raise AssertionError(f"the app ended: {self.main.stderr.decode(errors='replace')[-2000:]}")

    def probe(self, *args: str, timeout: float = 30) -> dict:
        """Run the window probe on the app's desktop and return its JSON answer."""
        process = self.desktop.start([sys.executable, str(PROBE), *args], cwd=str(ROOT))
        process.wait(timeout)
        lines = process.stdout.decode().strip().splitlines()
        assert process.returncode == 0 and lines, process.stderr.decode(errors="replace")
        return json.loads(lines[-1])

    def start_cover(self) -> Callable[[], dict]:
        """Put a plain window in front of the app's window; the returned function ends it and gives what it saw."""
        stop_file = self.base / "cover.stop"
        stop_file.unlink(missing_ok=True)
        process = self.desktop.start([sys.executable, str(PROBE), "cover", str(stop_file)], cwd=str(ROOT))
        end = time.monotonic() + 30
        while b"cover ready" not in process.stdout:
            assert time.monotonic() < end and process.poll() is None, process.stderr.decode(errors="replace")
            time.sleep(0.05)

        def finish() -> dict:
            stop_file.touch()
            process.wait(30)
            return json.loads(process.stdout.decode().strip().splitlines()[-1])
        return finish

    def windows(self) -> list[dict]:
        """The app's windows on its desktop."""
        return self.probe("look")["windows"]

    def wait_window(self, visible: bool, timeout: float = 30) -> dict:
        """Wait until the app has one window and it is shown (or hidden)."""
        end = time.monotonic() + timeout
        found: list[dict] = []
        while time.monotonic() < end:
            found = self.windows()
            if len(found) == 1 and found[0]["visible"] == visible:
                return found[0]
            time.sleep(0.2)
        raise AssertionError(f"window not {'shown' if visible else 'hidden'} in {timeout} s: {found}")

    def family(self, process: hidden_desktop.HiddenProcess) -> list[psutil.Process]:
        """A process and every process below it (for an exe: the boot process, the app and the web view)."""
        try:
            top = psutil.Process(process.pid)
            return [top, *top.children(recursive=True)]
        except psutil.NoSuchProcess:
            return []

    def quit_and_check_gone(self, app: hidden_desktop.HiddenProcess, timeout: float = 30) -> None:
        """Quit through --quit, then prove that the app, its children and its web view processes all ended.

        Checked with psutil before the test's own clean-up runs, because that clean-up would end leftovers itself.
        """
        family = self.family(app)
        web_views = self.web_view_processes()
        assert family, "the app is not running"
        assert web_views, "no web view process found for this app: the check below would prove nothing"
        quitter = self.start("--quit")
        assert quitter.wait(timeout) == 0, quitter.stderr.decode(errors="replace")
        gone, alive = psutil.wait_procs(family + web_views, timeout=15)
        assert not alive, f"still running after --quit: {[(p.pid, p.name()) for p in alive]}"
        assert not self.web_view_processes(), "a web view process of the app is still running"
        assert app.wait(5) == 0, app.stderr.decode(errors="replace")

    def web_view_processes(self) -> list[psutil.Process]:
        """WebView2 processes that use this test's data folder."""
        marker = str(self.data).lower()
        found = []
        for process in psutil.process_iter(["name"]):
            if (process.info["name"] or "").lower() != "msedgewebview2.exe":
                continue
            try:
                if any(marker in part.lower() for part in process.cmdline()):
                    found.append(process)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return found


@pytest.fixture
def app_test(tmp_path: Path, exe_path: Path | None):
    """A fresh app setup on a hidden desktop of its own; every process it started is ended afterwards."""
    with hidden_desktop.HiddenDesktop() as desktop:
        yield AppUnderTest(tmp_path, exe_path, desktop)
