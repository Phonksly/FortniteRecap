"""Motion: the loop and the skeleton shimmer really run (two screenshots some time apart differ in their area), and
nothing moves on the still screens (two screenshots are identical, no animation is running)."""

from __future__ import annotations

import pytest

from pagekit import differing_share

STILL = ["start", "match_many", "match_one", "match_none", "unreadable", "sidebar_empty", "long_names"]


def clip_of(win, selector, pad=0):
    box = win.box(selector)
    return {"x": box["x"] - pad, "y": box["y"] - pad,
            "width": box["width"] + 2 * pad, "height": box["height"] + 2 * pad}


def test_loop_is_running(open_page):
    """Match in progress: the loop tile changes between two screenshots 0.3 s apart (lap 1.2 s, so never in phase)."""
    win = open_page("playing")
    win.rest_mouse()
    clip = clip_of(win, ".msg .ic")
    first = win.image(clip)
    win.page.wait_for_timeout(300)
    second = win.image(clip)
    win.shot("loop_frame")
    assert differing_share(first, second, threshold=4) > 0.02, "the loop does not move"


def test_the_small_loop_of_the_sidebar_is_running(open_page):
    """Match in progress: the loop in the tile of the sidebar's item of the match being played moves too."""
    win = open_page("playing")
    win.rest_mouse()
    clip = clip_of(win, ".it[data-kind=playing] .tile")
    first = win.image(clip)
    win.page.wait_for_timeout(300)
    second = win.image(clip)
    assert differing_share(first, second, threshold=4) > 0.02, "the small loop does not move"


def test_only_the_loops_move_while_playing(open_page):
    """Match in progress: outside the two loop tiles the window stays still (the sidebar's item of the match being
    played has fixed words, no shimmer), and no animation of the page runs: the loops are the picture's own."""
    win = open_page("playing")
    win.rest_mouse()
    tiles = [clip_of(win, ".msg .ic", pad=8), clip_of(win, ".it[data-kind=playing] .tile", pad=8)]
    first = win.image()
    win.page.wait_for_timeout(400)
    second = win.image()
    for image in (first, second):
        for tile in tiles:
            image.paste((0, 0, 0), (int(tile["x"]), int(tile["y"]), int(tile["x"] + tile["width"]),
                                    int(tile["y"] + tile["height"])))
    assert differing_share(first, second, threshold=0) == 0
    assert win.js("document.getAnimations().length") == 0


def test_left_shimmer_is_running(open_page):
    """Reading: the skeleton rows shimmer."""
    win = open_page("reading")
    win.rest_mouse()
    clip = clip_of(win, ".sec[data-section=eliminated] .row[data-kind=skeleton]")
    first = win.image(clip)
    win.page.wait_for_timeout(350)
    second = win.image(clip)
    win.shot("shimmer_frame")
    assert differing_share(first, second, threshold=2) > 0.02, "the skeleton rows do not shimmer"
    names = win.js("[...new Set(document.getAnimations().map(a => a.animationName))]")
    assert names == ["shimmer"]


def test_shimmer_repaints_at_most_30_times_a_second(open_page):
    """The shimmer moves in steps, 30 a second: soft to the eye, and far cheaper than a repaint every frame during
    the long first start."""
    win = open_page("reading")
    timing, duration = win.style(".sk", "animation-timing-function", "animation-duration")
    assert timing.startswith("steps(") and duration == "1.4s", (timing, duration)
    steps = int(timing.removeprefix("steps(").split(")")[0].split(",")[0])
    assert steps / 1.4 == pytest.approx(30, abs=0.5), timing


def test_sidebar_shimmer_is_running(open_page):
    """Reading: the skeleton item on top of the sidebar shimmers too."""
    win = open_page("reading")
    win.rest_mouse()
    clip = clip_of(win, ".it[data-kind=skeleton]")
    first = win.image(clip)
    win.page.wait_for_timeout(350)
    second = win.image(clip)
    assert differing_share(first, second, threshold=2) > 0.02, "the skeleton item does not shimmer"


@pytest.mark.parametrize("name", STILL)
def test_still_screens_do_not_move(open_page, name):
    """Start screen, an open match, the unreadable block: no animation runs and two screenshots are identical."""
    win = open_page(name)
    win.rest_mouse()
    assert win.js("document.getAnimations().length") == 0
    first = win.image()
    win.page.wait_for_timeout(700)
    second = win.image()
    assert differing_share(first, second, threshold=0) == 0


def test_shimmer_stops_when_the_match_arrives(open_page):
    """After reading, the open match has no running animation left."""
    win = open_page("reading")
    assert win.js("document.getAnimations().length") > 0
    win.render("match_many")
    win.rest_mouse()
    assert win.js("document.getAnimations().length") == 0
