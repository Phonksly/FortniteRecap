"""
The start time: from the launch to the first view the window gave its page (the view file), a cold and a warm start.

Cold: a new data folder (WebView2 makes its profile; the exe unpacks itself into a new TEMP). Warm: the second start
in the same folders right after a clean quit. The Demos folder is empty. The operating system's file cache is not
emptied, so "cold" is the app's cold start, not the disk's.
"""
from __future__ import annotations

import time

from tests.perf import perfkit

COLD_LIMIT_S = 15.0
WARM_LIMIT_S = 8.0


def test_start_time_cold_and_warm(app_test) -> None:
    app_test.demos.mkdir(parents=True)
    times = []
    for _ in ("cold", "warm"):
        app_test.view_file.unlink(missing_ok=True)
        started = time.monotonic()
        app = app_test.start()
        times.append(perfkit.wait_first_view(app_test, started))
        app_test.quit_and_check_gone(app)
    cold, warm = times
    perfkit.printed(f"[perf] start to first view ({'exe' if app_test.exe else 'source'}): cold {cold:.2f} s, "
                    f"warm {warm:.2f} s")
    assert cold < COLD_LIMIT_S
    assert warm < WARM_LIMIT_S
