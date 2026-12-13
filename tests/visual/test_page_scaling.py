"""Windows display scaling at 100%, 125% and 150%: the layout in CSS px stays the same, nothing overflows and no
horizontal scrollbar appears. A screenshot of every fixture at every scale is saved."""

from __future__ import annotations

import pytest

from pagekit import FIXTURES, HEIGHT, WIDTH

SCALES = [1, 1.25, 1.5]

LAYOUT = """() => {
  const box = s => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect();
    return [r.x, r.y, r.width, r.height]; };
  return {left: box('#left'), side: box('#side'), row: box('#left .row'), skin: box('#left .row .skin'),
    item: box('#side .it'), tile: box('#side .it .tile'), msg: box('.msg'), icon: box('.msg .ic')};
}"""

OVERFLOW = """() => {
  const bad = [];
  const doc = document.scrollingElement;
  if (doc.scrollWidth > doc.clientWidth) bad.push('page ' + doc.scrollWidth);
  for (const id of ['left', 'side']) {
    const e = document.getElementById(id);
    if (e.scrollWidth > e.clientWidth) bad.push(id + ' scrolls sideways ' + e.scrollWidth + ' > ' + e.clientWidth);
  }
  const inside = (child, parent) => { const c = child.getBoundingClientRect(), p = parent.getBoundingClientRect();
    return c.left >= p.left - 0.5 && c.right <= p.right + 0.5; };
  const left = document.getElementById('left'), side = document.getElementById('side');
  const leftInner = left.getBoundingClientRect().left + left.clientWidth;
  const sideInner = side.getBoundingClientRect().left + side.clientLeft + side.clientWidth;
  document.querySelectorAll('#left .row, #left .label, .msg, .noelims').forEach(e => {
    if (e.getBoundingClientRect().right > leftInner + 0.5) bad.push('left: ' + e.className);
  });
  document.querySelectorAll('#side .it, #side .day, #side .nomatch').forEach(e => {
    if (e.getBoundingClientRect().right > sideInner + 0.5) bad.push('side: ' + e.className);
  });
  document.querySelectorAll('.row').forEach(r => r.querySelectorAll('.skin, .name, .badge:not([hidden])').forEach(c => {
    if (!inside(c, r)) bad.push('row part: ' + c.className);
  }));
  document.querySelectorAll('.it').forEach(it => it.querySelectorAll('.tile, .txt, .k').forEach(c => {
    if (!inside(c, it)) bad.push('item part: ' + c.className);
  }));
  document.querySelectorAll('.msg .li, .msg .line, .msg .t').forEach(e => {
    if (e.scrollWidth > e.clientWidth + 0.5) bad.push('cut text: ' + e.textContent);
  });
  return bad;
}"""


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", FIXTURES)
def test_nothing_overflows(open_page, name, scale):
    """Every fixture at every scale: no horizontal scrollbar, no part outside its row, item or side."""
    win = open_page(name, scale=scale)
    win.rest_mouse()
    win.shot("scaled")
    assert win.js("window.devicePixelRatio") == scale
    assert win.js("[window.innerWidth, window.innerHeight]") == [WIDTH, HEIGHT]
    assert win.js(OVERFLOW) == []


@pytest.mark.parametrize("name", ["start", "match_many", "reading", "playing"])
def test_layout_is_the_same_at_every_scale(open_page, name):
    """Positions and sizes in CSS px do not change with the device scale factor."""
    layouts = []
    for scale in SCALES:
        win = open_page(name, scale=scale)
        layouts.append(win.js(LAYOUT))
    assert layouts[0] == layouts[1] == layouts[2]
    assert layouts[0]["left"][2] == 460 and layouts[0]["side"][2] == 272


@pytest.mark.parametrize("scale", SCALES)
def test_screenshot_has_device_pixels(open_page, scale):
    """At 150% the window is drawn with 1.5 times the pixels (sharp text), not stretched."""
    win = open_page("match_many", scale=scale)
    image = win.image()
    assert image.size == (round(WIDTH * scale), round(HEIGHT * scale))
