"""
Fixtures of the performance tests.

The tests that start the real app open a window, so they run only on a hidden desktop; on the user's desktop they
are skipped. Run them like this, from the repo root (`-s` shows the numbers):

    .venv\\Scripts\\python.exe tools\\hidden_desktop.py -- .venv\\Scripts\\python.exe -m pytest tests/perf -q -s

Add `--exe dist\\FortniteRecap.exe` for the built exe and `--replays DIR` (about 100 finished replays, copies) for
the first start. The page test in test_page_cost.py uses headless Edge and runs anywhere.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.app.conftest import AppUnderTest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import hidden_desktop  # noqa: E402

WINDOW_TESTS = {"test_idle.py", "test_start_time.py", "test_first_start.py"}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip the tests that open the real window when pytest runs on the user's desktop."""
    if hidden_desktop.desktop_name().lower() != "default":
        return
    skip = pytest.mark.skip(reason="opens the real window: run through tools/hidden_desktop.py (see conftest.py)")
    for item in items:
        if item.path.parent == Path(__file__).parent and item.path.name in WINDOW_TESTS:
            item.add_marker(skip)


@pytest.fixture
def app_test(tmp_path: Path, exe_path: Path | None):
    """A fresh app setup on a hidden desktop of its own; every process it started is ended afterwards."""
    with hidden_desktop.HiddenDesktop() as desktop:
        yield AppUnderTest(tmp_path, exe_path, desktop)
