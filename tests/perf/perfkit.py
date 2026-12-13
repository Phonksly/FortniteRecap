"""
Helpers for the performance tests: CPU and memory of the app's whole process tree, invented Demos folders, a click
in the real page, and the time from a launch to the first view.

The app runs as in tests/app (its AppUnderTest: a hidden desktop, LOCALAPPDATA in a temp folder, no network). The
tree is the app's process with every process below it (for the exe: the boot process and the app; the reader; the
web view) plus every web view process that uses the test's data folder.
"""
from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import psutil

from fortniterecap import __version__
from fortniterecap.cache import MatchCache
from fortniterecap.replay_parser import PARSER_VERSION
from tests.app.conftest import AppUnderTest
from tests.replay_files import write_replay

ROOT = Path(__file__).resolve().parents[2]
LIVE_NAME = "UnsavedReplay-2026.01.03-21.00.00.replay"
OLD_NAME = "UnsavedReplay-2026.01.02-20.00.00.replay"
CDP_VARIABLE = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"  # WebView2 reads extra browser arguments from it


def app_tree(app_test: AppUnderTest) -> list[psutil.Process]:
    """The app's process, every process below it, and the web view processes of its data folder (no duplicates)."""
    found: dict[int, psutil.Process] = {}
    if app_test.main is not None:
        for process in app_test.family(app_test.main):
            found[process.pid] = process
    for process in app_test.web_view_processes():
        found.setdefault(process.pid, process)
    return list(found.values())


@dataclass
class Usage:
    """What a process tree used during a measurement."""

    wall_s: float
    cpu_s: float
    private_mb: float  # the largest sum of private bytes seen in one sample
    rss_mb: float  # the largest sum of working sets seen in one sample
    processes: int
    by_name: dict[str, float] = field(default_factory=dict)  # process name -> CPU seconds

    @property
    def core_pct(self) -> float:
        """CPU use as a percentage of one core."""
        return 100.0 * self.cpu_s / self.wall_s

    def line(self, label: str) -> str:
        """One line for the test output."""
        names = ", ".join(f"{name} {cpu:.2f} s" for name, cpu in sorted(self.by_name.items(), key=lambda x: -x[1]))
        return (f"[perf] {label}: {self.core_pct:.2f} % of one core ({self.cpu_s:.2f} CPU s in {self.wall_s:.1f} s), "
                f"private {self.private_mb:.0f} MB, working set {self.rss_mb:.0f} MB, {self.processes} processes "
                f"({names})")


def _cpu(process: psutil.Process) -> float | None:
    try:
        times = process.cpu_times()
        return times.user + times.system
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


class TreeMeter:
    """Samples a process tree: CPU time per process (first and last value seen) and the memory sums."""

    def __init__(self, tree: Callable[[], Iterable[psutil.Process]]) -> None:
        self._tree = tree
        self._first: dict[tuple[int, float], float] = {}
        self._last: dict[tuple[int, float], float] = {}
        self._names: dict[tuple[int, float], str] = {}
        self.private_mb = 0.0
        self.rss_mb = 0.0
        self._started = time.monotonic()
        self._new_counts_whole = False

    def sample(self) -> list[psutil.Process]:
        """One sample of every process of the tree; returns the processes seen."""
        seen = []
        private = rss = 0
        for process in self._tree():
            try:
                key = (process.pid, process.create_time())
                memory = process.memory_info()
                name = process.name()
                if key not in self._names and any("multiprocessing" in part for part in process.cmdline()):
                    name = "reader"  # a spawned reader process: counted apart from the app's own process
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            cpu = _cpu(process)
            if cpu is None:
                continue
            if key not in self._first:
                # A process that started after the first sample counts with all its CPU time.
                self._first[key] = 0.0 if self._new_counts_whole else cpu
                self._names[key] = name
            self._last[key] = cpu
            private += getattr(memory, "private", memory.rss)
            rss += memory.rss
            seen.append(process)
        self._new_counts_whole = True
        self.private_mb = max(self.private_mb, private / 2**20)
        self.rss_mb = max(self.rss_mb, rss / 2**20)
        return seen

    def usage(self) -> Usage:
        """What the tree used since the meter was made."""
        by_name: dict[str, float] = {}
        for key, last in self._last.items():
            name = self._names[key]
            by_name[name] = by_name.get(name, 0.0) + (last - self._first[key])
        return Usage(wall_s=time.monotonic() - self._started, cpu_s=sum(by_name.values()), private_mb=self.private_mb,
                     rss_mb=self.rss_mb, processes=len(self._last), by_name=by_name)


def measure(tree: Callable[[], Iterable[psutil.Process]], seconds: float, every_s: float = 0.5) -> Usage:
    """CPU and memory of the tree over ``seconds``, sampled every ``every_s``."""
    meter = TreeMeter(tree)
    meter.sample()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(min(every_s, max(0.0, end - time.monotonic())))
        meter.sample()
    return meter.usage()


# Demos folders and cache entries ----------------------------------------------------------------------------------

def invented_row(n: int, t: float, *, bot: bool = False) -> dict:
    """An invented player row."""
    return {"t": t, "name": None if bot else f"Player{n:03d}", "anonymousLabel": None if n % 3 else f"Anonymous[{n}]",
            "skin": None, "bot": bot, "epicId": None if bot else f"{n:032x}"}


def invented_match() -> dict:
    """An invented Battle Royale match with a few rows on both sides."""
    return {"startLocal": "2026-01-02T19:40:00", "lengthS": 1200.0, "mode": "Battle Royale",
            "playlist": "Playlist_NoBuildBR_Solo", "islandTitle": None, "ranked": False, "zeroBuild": True,
            "teamSize": "Solo", "tournament": False, "placement": 3, "gameKills": 7,
            "eliminatedBy": [invented_row(1, 1150.0)],
            "eliminated": [invented_row(n, 1100.0 - 60 * n, bot=n > 5) for n in range(2, 9)]}


def demos_with_cached_match(app_test: AppUnderTest) -> str:
    """A Demos folder with one finished invented replay whose match is already in the app's cache; returns its id."""
    app_test.demos.mkdir(parents=True, exist_ok=True)
    path = write_replay(app_test.demos / OLD_NAME, live=False)
    cache = MatchCache(app_test.data / "cache", PARSER_VERSION, __version__)
    stat = path.stat()
    cache.save(cache.replay_hash(path), {"name": path.name, "size": stat.st_size, "mtime": stat.st_mtime},
               invented_match())
    return path.name


# A click in the real page, through the web view's debugging port ---------------------------------------------------

def free_port() -> int:
    """A TCP port on 127.0.0.1 that nothing listens on now."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def open_debug_port(app_test: AppUnderTest) -> int:
    """Makes the app's web view listen for the DevTools protocol on 127.0.0.1 (set before the start)."""
    port = free_port()
    app_test.env[CDP_VARIABLE] = f"--remote-debugging-port={port} --remote-allow-origins=*"
    return port


class Page:
    """The app's real page, driven over the DevTools protocol (Playwright's connect_over_cdp)."""

    def __init__(self, port: int, timeout: float = 30) -> None:
        from playwright.sync_api import sync_playwright
        self._playwright = sync_playwright().start()
        end = time.monotonic() + timeout
        while True:
            try:
                self._browser = self._playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=5000)
                break
            except Exception:  # noqa: BLE001 - the web view is not up yet
                if time.monotonic() > end:
                    self._playwright.stop()
                    raise
                time.sleep(0.25)
        pages = [p for c in self._browser.contexts for p in c.pages if p.url.endswith("/index.html")]
        assert pages, "the app's page was not found over the debugging port"
        self.page = pages[0]

    def click_item(self, match_id: str) -> None:
        """A click on a sidebar item, handled by the page's own click handler (it calls the bridge)."""
        self.page.evaluate("id => document.querySelector(`[data-id=\"${CSS.escape(id)}\"]`).click()", match_id)

    def frames_per_second(self, seconds: float = 2.0) -> float:
        """How many animation frames the page gets per second (0 when the web view does not draw)."""
        frames = self.page.evaluate("""s => new Promise(done => {
            let n = 0; const t0 = performance.now();
            const step = () => { n++; if (performance.now() - t0 < s * 1000) requestAnimationFrame(step); };
            requestAnimationFrame(step);
            setTimeout(() => done(n), s * 1000 + 50);
        })""", seconds)
        return frames / seconds

    def visibility(self) -> str:
        """document.visibilityState of the page."""
        return self.page.evaluate("document.visibilityState")

    def close(self) -> None:
        """Ends the connection; the page and the app go on."""
        try:
            self._browser.close()
        finally:
            self._playwright.stop()


def wait_first_view(app_test: AppUnderTest, started: float, timeout: float = 120) -> float:
    """Waits for the first view in the view file and returns the seconds since ``started`` (a monotonic time)."""
    end = started + timeout
    while time.monotonic() < end:
        if app_test.view_file.exists():
            try:
                json.loads(app_test.view_file.read_text(encoding="utf-8"))
                return time.monotonic() - started
            except (OSError, ValueError):
                pass
        app_test._check_alive()
        time.sleep(0.01)
    raise AssertionError(f"no first view within {timeout} s")


def item_kinds(view: dict) -> dict[str, str]:
    """Sidebar items by id: 'match', 'skeleton' or 'unreadable' (day labels and the match being played have none)."""
    kinds = {}
    for item in view["sidebar"]:
        if "id" not in item:
            continue
        kinds[item["id"]] = "unreadable" if item.get("tile") == "unreadable" else item["kind"]
    return kinds


def all_done(view: dict, count: int) -> bool:
    """``count`` items are listed, and none is a skeleton any more."""
    kinds = item_kinds(view)
    return len(kinds) == count and "skeleton" not in kinds.values()


def load_json(path: Path) -> dict:
    """A JSON file as a dict."""
    return json.loads(path.read_text(encoding="utf-8"))


def printed(text: str) -> None:
    """Prints a number line so `pytest -s` (and the hidden desktop's output) shows it."""
    print(text, flush=True)


def make_live(app_test: AppUnderTest) -> None:
    """A Demos folder whose newest replay is live: the app shows "Match in progress"."""
    app_test.demos.mkdir(parents=True, exist_ok=True)
    write_replay(app_test.demos / LIVE_NAME, live=True, size=64 * 1024)
