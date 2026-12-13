"""
The real window on a hidden desktop: it starts with the page at its fixed width, closing hides it to the tray, a
second start shows it again, and --quit ends every process of the app.
"""
from __future__ import annotations

import time


def test_starts_with_window_and_page(app_test) -> None:
    app = app_test.start()
    view = app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    assert view["sidebar"] == []
    window = app_test.wait_window(visible=True)
    assert window["cssWidth"] == 732
    assert window["cssHeight"] == 800
    assert not window["iconic"]
    assert window["darkTitleBar"]
    assert window["appIcon"], "the title bar and the taskbar must show the app's icon, not the program's"
    app_test.quit_and_check_gone(app)


def test_close_hides_and_second_start_shows(app_test) -> None:
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    app_test.wait_window(visible=True)

    assert app_test.probe("close")["closed"] == 1
    app_test.wait_window(visible=False)
    time.sleep(1)
    assert app.poll() is None, "closing the window ended the app"

    second = app_test.start()
    assert second.wait(30) == 0
    app_test.wait_window(visible=True)
    assert app.poll() is None
    app_test.quit_and_check_gone(app)


def test_a_window_left_on_no_screen_is_shown_on_one(app_test) -> None:
    # As when the monitor the window was on is unplugged while the window is in the tray.
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    app_test.wait_window(visible=True)
    app_test.probe("close")
    app_test.wait_window(visible=False)
    moved = app_test.probe("away")["windows"]
    assert len(moved) == 1 and not moved[0]["onScreen"] and not moved[0]["visible"]

    assert app_test.start().wait(30) == 0
    window = app_test.wait_window(visible=True)
    assert window["onScreen"], "the tray's Open or a second start must show the window on a screen"
    app_test.quit_and_check_gone(app)


def test_quit_while_hidden(app_test) -> None:
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    app_test.probe("close")
    app_test.wait_window(visible=False)
    app_test.quit_and_check_gone(app)


def test_does_not_hold_up_a_windows_shutdown(app_test) -> None:
    app = app_test.start()
    app_test.wait_view(lambda v: v["left"]["kind"] == "start", what="'start'")
    app_test.wait_window(visible=True)
    app_test.probe("close")
    app_test.wait_window(visible=False)
    assert app_test.probe("endsession")["answers"] == [1], "the hidden window would stop Windows from shutting down"
    app_test.quit_and_check_gone(app)


def test_quit_without_a_running_app(app_test) -> None:
    assert app_test.start("--quit").wait(30) == 0


def test_remembers_position_and_height(app_test) -> None:
    app = app_test.start()
    app_test.wait_window(visible=True)
    app_test.quit_and_check_gone(app)
    saved = app_test.settings()
    assert saved["height"] == 800 and saved["x"] is not None and saved["y"] is not None
    assert saved["sound"] is False

    app_test.save_settings(dict(saved, x=40, y=30, height=600))
    app = app_test.start()
    window = app_test.wait_window(visible=True)
    assert window["cssHeight"] == 600 and window["cssWidth"] == 732
    app_test.quit_and_check_gone(app)
    assert app_test.settings()["x"] == 40 and app_test.settings()["y"] == 30


def test_saved_position_off_every_screen_is_ignored(app_test) -> None:
    app_test.save_settings({"x": -50000, "y": -50000, "height": 300, "sound": False})
    app = app_test.start()
    window = app_test.wait_window(visible=True)
    assert window["cssHeight"] == 480  # the minimum height
    app_test.quit_and_check_gone(app)
    saved = app_test.settings()
    assert saved["x"] > -10000 and saved["y"] > -10000
