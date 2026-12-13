"""Helpers and fixtures for the visual tests of the page in fortniterecap/ui/ (conftest.py registers the fixtures).

The page is loaded from disk into headless Edge (Playwright, channel "msedge"; no browser download, no visible
window) at the window's size, 732 x 800 CSS px, and fed views from tests/fixtures/views/ through window.render.
Every request the page makes is recorded; a test fails at teardown if one did not go to a file:// URL.

Screenshots go to a pytest temp folder, or to the folder named by the FORTNITERECAP_SHOTS environment variable
so a person can look at them.
"""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
Image = pytest.importorskip("PIL.Image")
ImageChops = pytest.importorskip("PIL.ImageChops")

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "fortniterecap" / "ui" / "index.html"
VIEWS = ROOT / "tests" / "fixtures" / "views"
WIDTH, HEIGHT = 732, 800
SHOTS_ENV = "FORTNITERECAP_SHOTS"
FIXTURES = sorted(p.stem for p in VIEWS.glob("*.json"))

# Waits until the font and every picture the page asked for are done, then two frames.
SETTLE = """async () => {
  await document.fonts.ready;
  await Promise.all([...document.images].filter(i => i.getAttribute('src') && !i.complete)
    .map(i => new Promise(r => { i.addEventListener('load', r); i.addEventListener('error', r); })));
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
}"""

# A stand-in for pywebview's bridge that records every call.
FAKE_BRIDGE = """window.__calls = [];
window.pywebview = {api: {
  ready: () => { window.__calls.push(['ready']); return Promise.resolve(); },
  toggle_match: id => { window.__calls.push(['toggle_match', id]); return Promise.resolve(); },
  open_player: id => { window.__calls.push(['open_player', id]); return Promise.resolve(); },
  copy_text: text => { window.__calls.push(['copy_text', text]); return Promise.resolve(true); },
}};"""


def load_view(name: str) -> dict:
    """One view fixture from tests/fixtures/views/ as a dict."""
    return json.loads((VIEWS / f"{name}.json").read_text(encoding="utf-8"))


class Window:
    """One page of the app in headless Edge, with small helpers for the tests."""

    def __init__(self, page: Any, requests: list[str], shots: Path, tag: str) -> None:
        self.page = page
        self.requests = requests
        self._shots = shots
        self._tag = tag

    def render(self, view: dict | str) -> None:
        """Gives the page a view (a dict or a fixture name) and waits until it is drawn."""
        if isinstance(view, str):
            view = load_view(view)
        self.page.evaluate("v => window.render(v)", view)
        self.settle()

    def settle(self) -> None:
        """Waits for the font, the pictures and two frames."""
        self.page.evaluate(SETTLE)

    def rest_mouse(self) -> None:
        """Moves the mouse to a corner where it hovers nothing that reacts, and lets the fades end."""
        self.page.mouse.move(2, HEIGHT - 2)
        self.page.wait_for_timeout(250)

    def js(self, expression: str, arg: Any = None) -> Any:
        """Evaluates JavaScript in the page."""
        return self.page.evaluate(expression, arg)

    def style(self, selector: str, *props: str) -> list[str] | str:
        """Computed values of the first element that matches; one value for one property."""
        values = self.page.evaluate(
            "([s, ps]) => { const e = document.querySelector(s); if (!e) return null;"
            " const c = getComputedStyle(e); return ps.map(p => c.getPropertyValue(p)); }",
            [selector, list(props)])
        assert values is not None, f"no element matches {selector}"
        return values[0] if len(props) == 1 else values

    def box(self, selector: str) -> dict:
        """The bounding box of the first element that matches, in CSS px."""
        result = self.page.evaluate(
            "s => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect();"
            " return {x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom}; }",
            selector)
        assert result is not None, f"no element matches {selector}"
        return result

    def png(self) -> bytes:
        """A screenshot of the whole page as PNG bytes."""
        return self.page.screenshot(animations="allow")

    def image(self, clip: dict | None = None) -> Any:
        """A screenshot as an RGB Pillow image, of the whole page or of a clip in CSS px.

        A clip is cut from a screenshot of the whole page: Edge draws a clipped screenshot anew, and a gradient then
        sometimes comes out one colour level off, so two shots of a still page could differ."""
        shot = Image.open(io.BytesIO(self.png())).convert("RGB")
        if clip is None:
            return shot
        scale = shot.width / self.page.viewport_size["width"]
        return shot.crop(tuple(round(v * scale) for v in (clip["x"], clip["y"], clip["x"] + clip["width"],
                                                          clip["y"] + clip["height"])))

    def shot(self, name: str) -> Path:
        """Saves a screenshot of the whole page to the screenshots folder and returns its path."""
        path = self._shots / f"{self._tag}{name}.png"
        path.write_bytes(self.png())
        return path

    def calls(self) -> list[list[str]]:
        """The calls the fake bridge recorded."""
        return self.page.evaluate("window.__calls || []")


@pytest.fixture(scope="session")
def browser():
    """Headless Edge for the whole run; skips when Playwright cannot start the installed Edge."""
    with sync_api.sync_playwright() as playwright:
        try:
            # Playwright hides scrollbars in headless mode; the real window has them, so keep them.
            edge = playwright.chromium.launch(channel="msedge", headless=True,
                                              ignore_default_args=["--hide-scrollbars"])
        except sync_api.Error as exc:
            pytest.skip(f"the installed Edge could not be started headless: {exc}")
        yield edge
        edge.close()


@pytest.fixture(scope="session")
def shots_dir(tmp_path_factory) -> Path:
    """Folder for screenshots: $FORTNITERECAP_SHOTS, else a pytest temp folder."""
    named = os.environ.get(SHOTS_ENV)
    folder = Path(named) if named else tmp_path_factory.mktemp("shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@pytest.fixture
def open_page(browser, shots_dir) -> Callable[..., Window]:
    """Opens the page: open_page(view=None, scale=1, height=800, bridge=False) -> Window.

    With bridge=True a fake window.pywebview.api is in place before the page's own script runs.
    """
    opened: list[tuple[Any, list[str]]] = []

    def opener(view: dict | str | None = None, *, scale: float = 1, height: int = HEIGHT,
               bridge: bool = False) -> Window:
        context = browser.new_context(viewport={"width": WIDTH, "height": height}, device_scale_factor=scale)
        requests: list[str] = []
        context.on("request", lambda request: requests.append(request.url))
        # Nothing may leave the page: refuse every non-file request (the test still fails on it below).
        context.route(re.compile(r"^(?!file:)"), lambda route: route.abort())
        if bridge:
            context.add_init_script(FAKE_BRIDGE)
        page = context.new_page()
        opened.append((context, requests))
        page.goto(PAGE.as_uri())
        tag = f"{view}_" if isinstance(view, str) else ""
        window = Window(page, requests, shots_dir, tag + (f"{scale:g}x_" if scale != 1 else ""))
        if view is not None:
            window.render(view)
        return window

    yield opener
    leaks = []
    for context, requests in opened:
        leaks += [url for url in requests if not url.startswith("file://")]
        context.close()
    if leaks:
        pytest.fail(f"the page made requests that are not file://: {leaks}")


def mean_luma(image: Any) -> float:
    """Mean brightness (0-255) of an RGB image."""
    gray = image.convert("L")
    histogram = gray.histogram()
    return sum(i * n for i, n in enumerate(histogram)) / max(1, sum(histogram))


def differing_share(a: Any, b: Any, threshold: int) -> float:
    """Share of pixels whose largest channel difference is above the threshold."""
    assert a.size == b.size
    red, green, blue = ImageChops.difference(a, b).split()
    largest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    over = largest.point(lambda v: 255 if v > threshold else 0)
    return over.histogram()[255] / (a.size[0] * a.size[1])
