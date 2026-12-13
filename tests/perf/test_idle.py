"""
CPU and memory of the whole app (its process, the reader, the web view) while it waits on each screen.

Each screen is measured for 25 s after a 5 s settle: "Start a match" (an empty Demos folder), "Match in progress"
(a live invented replay: the animated loop runs), with the window shown and closed to the tray, and an open match
(from a filled cache, opened by a click in the real page). The limits are generous, so a real regression (a busy
loop, a page that redraws all the time) fails while the noise of a busy PC does not.

A hidden desktop has no monitor: the web view draws as often as it can (about 300 frames/s), not at a monitor's
refresh rate. The loop's cost is per frame, so the "playing" test counts the page's animation frames over the
debugging port and judges the cost scaled to 60 frames/s (it prints 144 too). In the tray the page draws nothing.
"""
from __future__ import annotations

import time

import pytest

from tests.perf import perfkit

SETTLE_S = 5.0
MEASURE_S = 25.0
IDLE_LIMIT_PCT = 3.0  # % of one core for the whole tree on a screen where nothing moves
PLAYING_LIMIT_PCT = 5.0  # "Match in progress" at 60 frames/s: the loop may cost a few percent of one core
RAW_LIMIT_PCT = 30.0  # the same on the hidden desktop's own frame rate (about 300 frames/s), before scaling
PRIVATE_LIMIT_MB = 700.0  # all processes together (the web view is most of it)


def idle_usage(app_test, label: str) -> perfkit.Usage:
    """Measure the tree after the settle time and print the numbers."""
    time.sleep(SETTLE_S)
    usage = perfkit.measure(lambda: perfkit.app_tree(app_test), MEASURE_S)
    perfkit.printed(usage.line(f"{label} ({'exe' if app_test.exe else 'source'})"))
    return usage


def test_idle_on_start(app_test) -> None:
    app_test.demos.mkdir(parents=True)
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    usage = idle_usage(app_test, "idle, Start a match")
    assert usage.core_pct < IDLE_LIMIT_PCT, usage.line("start")
    assert usage.private_mb < PRIVATE_LIMIT_MB, usage.line("start")
    app_test.quit_and_check_gone(app)


@pytest.mark.parametrize("window", ["shown", "in the tray"])
def test_idle_while_playing(app_test, window: str) -> None:
    perfkit.make_live(app_test)
    port = perfkit.open_debug_port(app_test)
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "playing", what="'playing'")
    if window == "in the tray":
        app_test.wait_window(visible=True)
        app_test.probe("close")
        app_test.wait_window(visible=False)
    page = perfkit.Page(port)
    try:
        before = page.frames_per_second()
        page.close()
        usage = idle_usage(app_test, f"idle, Match in progress, window {window}")
        page = perfkit.Page(port)
        fps, visibility = (before + page.frames_per_second()) / 2, page.visibility()
    finally:
        page.close()
    # A hidden desktop has no monitor, so the web view draws as often as it can; the loop's cost is per frame. Only
    # scale down: a page that draws a few frames (the last ones as the window goes to the tray) costs no more at 60.
    at_60 = usage.core_pct * min(1.0, 60 / fps) if fps >= 1 else usage.core_pct
    perfkit.printed(f"[perf] playing, window {window}: {fps:.0f} animation frames/s, page {visibility}; "
                    f"{at_60:.2f} % of one core at 60 frames/s, {at_60 * 144 / 60:.2f} % at 144")
    assert at_60 < PLAYING_LIMIT_PCT, usage.line("playing")
    assert usage.core_pct < RAW_LIMIT_PCT, usage.line("playing")
    assert usage.private_mb < PRIVATE_LIMIT_MB, usage.line("playing")
    app_test.quit_and_check_gone(app)


def test_in_the_tray_the_page_draws_nothing(app_test) -> None:
    # "Match in progress" is the screen that draws all the time (the loop). In the tray nobody sees it.
    perfkit.make_live(app_test)
    port = perfkit.open_debug_port(app_test)
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "playing", what="'playing'")
    app_test.wait_window(visible=True)
    page = perfkit.Page(port)
    try:
        shown = page.frames_per_second()
        app_test.probe("close")
        app_test.wait_window(visible=False)
        hidden = page.frames_per_second()
        # The match ends while the window is in the tray: the page gets the new view but draws nothing.
        (app_test.demos / perfkit.LIVE_NAME).unlink()
        app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
        assert app_test.start().wait(30) == 0
        app_test.wait_window(visible=True)
        page.page.wait_for_function("document.body.innerText.includes('Start a match')", timeout=2000)
        again = page.frames_per_second()
    finally:
        page.close()
    perfkit.printed(f"[perf] animation frames/s: shown {shown:.0f}, in the tray {hidden:.0f}, shown again {again:.0f}")
    assert shown >= 10 and again >= 10, "a shown window draws"
    assert hidden < 1, "in the tray the page must draw nothing"
    app_test.quit_and_check_gone(app)


def test_idle_with_a_match_open(app_test) -> None:
    match_id = perfkit.demos_with_cached_match(app_test)
    port = perfkit.open_debug_port(app_test)
    app = app_test.start()
    app_test.wait_view(lambda v: perfkit.item_kinds(v).get(match_id) == "match", what="with the cached match")
    page = perfkit.Page(port)
    try:
        page.click_item(match_id)
        app_test.wait_view(lambda v: v["left"]["kind"] == "match", timeout=10, what="with the match open")
    finally:
        page.close()
    usage = idle_usage(app_test, "idle, a match open")
    assert app_test.view()["left"]["kind"] == "match"
    assert usage.core_pct < IDLE_LIMIT_PCT, usage.line("match")
    assert usage.private_mb < PRIVATE_LIMIT_MB, usage.line("match")
    app_test.quit_and_check_gone(app)
