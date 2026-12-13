"""
The whole flow in the real window, with a fake Demos folder made from real replays.

Give a folder with a few small finished replays (copies; at least two) with `--replays DIR`; without it these tests
are skipped. The replays are copied again into the test's own Demos folder under invented names.

The flow: an older replay is in the folder at the start (read in the background, the left side stays on "Start a
match"); a live copy appears ("Match in progress"); its live flag is cleared ("Reading", then the match opens by
itself); the cache has both entries; a second run shows both matches at once from the cache, without reading again.
The window is hidden (closed to the tray) or behind another window the whole time, and must stay so.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from tests.replay_files import set_live

OLDER = "UnsavedReplay-2026.01.01-20.00.00.replay"
NEWER = "UnsavedReplay-2026.01.02-21.00.00.replay"


def item(view: dict, match_id: str) -> dict | None:
    """The sidebar item of a replay, or None."""
    return next((i for i in view["sidebar"] if i.get("id") == match_id), None)


def is_read(view: dict, match_id: str) -> bool:
    """The replay's item has its match (not a skeleton)."""
    found = item(view, match_id)
    return found is not None and found["kind"] == "match"


def cache_entries(data: Path) -> dict[str, tuple[int, bytes]]:
    """The match cache's files: name -> (modified time, content)."""
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in (data / "cache" / "matches").glob("*.json")}


@pytest.fixture
def two_replays(replays_dir: Path) -> list[Path]:
    """The two smallest replays of the --replays folder."""
    replays = sorted(replays_dir.glob("*.replay"), key=lambda p: p.stat().st_size)
    if len(replays) < 2:
        pytest.skip("the --replays folder needs at least two replays")
    return replays[:2]


@pytest.mark.parametrize("placement", ["hidden", "behind"])
def test_flow_never_shows_or_raises_the_window(app_test, two_replays: list[Path], placement: str) -> None:
    demos = app_test.demos
    demos.mkdir(parents=True)
    shutil.copy(two_replays[1], demos / OLDER)

    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    app_test.wait_window(visible=True)
    if placement == "hidden":
        app_test.probe("close")
        app_test.wait_window(visible=False)
    finish_cover = app_test.start_cover()

    # A replay found at the start is read in the background: no "reading", nothing opens.
    view = app_test.wait_view(lambda v: is_read(v, OLDER), what="with the older match read")
    assert view["left"]["kind"] == "start"
    assert not item(view, OLDER)["open"]

    # A match starts: a live replay appears.
    staged = app_test.base / NEWER
    shutil.copy(two_replays[0], staged)
    set_live(staged, True)
    os.replace(staged, demos / NEWER)
    view = app_test.wait_view(lambda v: v["left"]["kind"] == "playing", what="'playing'")
    assert item(view, NEWER) is None, "a live replay is not listed"

    # The match ends: the game clears the live flag. "Reading", then the match opens by itself.
    set_live(demos / NEWER, False)
    app_test.wait_view(lambda v: v["left"]["kind"] == "reading", what="'reading'")
    view = app_test.wait_view(lambda v: v["left"]["kind"] == "match", what="with the new match open")
    assert item(view, NEWER)["open"] and item(view, NEWER)["kind"] == "match"
    assert not item(view, OLDER)["open"]
    time.sleep(1)

    seen = finish_cover()
    assert seen["samples"] > 20
    if placement == "hidden":
        assert seen["appVisible"] == 0, f"the window was shown: {seen}"
        assert app_test.windows()[0]["visible"] is False
    else:
        # A hidden desktop has no foreground window, so the focus itself cannot be watched here: the code check in
        # test_parts.py covers it. What can be watched: the window stays shown, behind, and not minimized.
        assert seen["appInFront"] == 0, f"the window came in front of another window: {seen}"
        assert seen["appVisible"] == seen["samples"] and seen["appIconic"] == 0, seen

    entries = sorted((app_test.data / "cache" / "matches").glob("*.json"))
    assert len(entries) == 2, "each finished replay has one cache entry"
    before = cache_entries(app_test.data)
    app_test.quit_and_check_gone(app)

    # A second run shows both matches from the cache at once and reads nothing again.
    app_test.view_file.unlink()
    started = time.monotonic()
    app = app_test.start()
    view = app_test.wait_view(lambda v: is_read(v, OLDER) and is_read(v, NEWER), timeout=15,
                              what="with both matches from the cache")
    assert time.monotonic() - started < 15
    assert view["left"]["kind"] == "start", "nothing opens by itself at a start"
    time.sleep(3)
    assert cache_entries(app_test.data) == before, "a cached replay was read again"
    app_test.quit_and_check_gone(app)
