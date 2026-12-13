"""
The page's own cost, measured a second way: the page in headless Edge (Playwright, the installed Edge), the
"playing" view (the animated loop) against the "start" view (nothing moves), CPU time of the browser's whole process
tree over 20 s each.

Headless Edge, like the real window on a hidden desktop, has no monitor and draws about 300 frames/s. The cost of a
moving view is per frame, so the test judges it scaled to 60 frames/s (it prints 144 too). It also measures the
"reading" view, whose skeleton shimmer runs in the sidebar during the whole first start. Runs anywhere (headless).
"""
from __future__ import annotations

import os
import time

import psutil
import pytest

from tests.perf import perfkit

sync_api = pytest.importorskip("playwright.sync_api")

PAGE = perfkit.ROOT / "fortniterecap" / "ui" / "index.html"
VIEWS = perfkit.ROOT / "tests" / "fixtures" / "views"
SETTLE_S = 3.0
MEASURE_S = 20.0
START_LIMIT_PCT = 3.0  # % of one core: a page where nothing moves
MOVING_LIMIT_PCT = 5.0  # % of one core at 60 frames/s for a view that moves: a few percent, not more


def browser_tree() -> list[psutil.Process]:
    """Every Edge process this test started (below Playwright's driver)."""
    return [p for p in psutil.Process(os.getpid()).children(recursive=True) if p.name().lower() == "msedge.exe"]


@pytest.fixture(scope="module")
def edge():
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
        except sync_api.Error as exc:
            pytest.skip(f"the installed Edge could not be started headless: {exc}")
        yield browser
        browser.close()


def page_usage(edge, fixture: str) -> tuple[perfkit.Usage, float]:
    """The browser tree's use while the page shows one view fixture, and the page's animation frames per second."""
    context = edge.new_context(viewport={"width": 732, "height": 800})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith("file:") else route.abort())
    try:
        page = context.new_page()
        page.goto(PAGE.as_uri())
        page.evaluate("v => window.render(v)", perfkit.load_json(VIEWS / f"{fixture}.json"))
        time.sleep(SETTLE_S)
        frames = page.evaluate("""() => new Promise(done => {
            let n = 0; const t0 = performance.now();
            const step = () => { n++; if (performance.now() - t0 < 2000) requestAnimationFrame(step); };
            requestAnimationFrame(step); setTimeout(() => done(n), 2050);
        })""") / 2
        usage = perfkit.measure(browser_tree, MEASURE_S)
    finally:
        context.close()
    perfkit.printed(usage.line(f"headless Edge, {fixture} ({frames:.0f} animation frames/s)"))
    return usage, frames


def extra_at_60(usage: perfkit.Usage, base: perfkit.Usage, fps: float, what: str) -> float:
    """What a moving view costs more than the still start view, scaled to 60 frames/s (the cost is per frame)."""
    extra = max(0.0, usage.core_pct - base.core_pct)
    at_60 = extra * 60 / max(fps, 1)
    perfkit.printed(f"[perf] {what} costs {extra:.2f} % of one core more than the start view at {fps:.0f} frames/s: "
                    f"{at_60:.2f} % at 60 frames/s, {at_60 * 144 / 60:.2f} % at 144")
    return at_60


def test_moving_views_cost_in_headless_edge(edge) -> None:
    """The loop ("playing") and the skeletons' shimmer ("reading": shown for a few seconds after each match, and in
    the sidebar during the whole first start), each against the still "start" view."""
    start, _ = page_usage(edge, "start")
    playing, playing_fps = page_usage(edge, "playing")
    reading, reading_fps = page_usage(edge, "reading")
    loop = extra_at_60(playing, start, playing_fps, "the loop")
    shimmer = extra_at_60(reading, start, reading_fps, "the skeleton shimmer")
    assert start.core_pct < START_LIMIT_PCT, start.line("start")
    assert loop < MOVING_LIMIT_PCT, playing.line("playing")
    assert shimmer < MOVING_LIMIT_PCT, reading.line("reading")
