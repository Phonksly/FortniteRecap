"""The tray icon and its menu: Open, the sound tick, Quit, and above them "Update available: v1.2.3" once a newer
release is known. A click on the icon opens the window.

The menu's actions are plain callables given by the window, so a test can build the menu and call them without a
real tray. The icon runs on a thread of its own. When Windows has no taskbar to put it on, the app still runs.
"""

import threading
from collections.abc import Callable
from pathlib import Path

import pystray
from PIL import Image

import fortniterecap

ICON_FILE = Path(fortniterecap.__file__).parent / "assets" / "icon.ico"
SOUND_ITEM = "Sound when a match is ready"
UPDATE_ITEM = "Update available"


def menu(on_open: Callable[[], None], on_sound: Callable[[], None], sound_on: Callable[[], bool],
         on_quit: Callable[[], None], update_tag: Callable[[], str | None], on_update: Callable[[], None]
         ) -> pystray.Menu:
    """The tray menu. "Open" is the default item, which is what a click on the icon does. The update item shows only
    while `update_tag()` gives the tag of a newer release; a click on it calls `on_update`."""
    return pystray.Menu(
        pystray.MenuItem(lambda _item: f"{UPDATE_ITEM}: {update_tag()}", lambda: on_update(),
                         visible=lambda _item: update_tag() is not None),
        pystray.MenuItem("Open", lambda: on_open(), default=True),
        pystray.MenuItem(SOUND_ITEM, lambda: on_sound(), checked=lambda _item: sound_on()),
        pystray.MenuItem("Quit", lambda: on_quit()),
    )


class Tray:
    """The running tray icon."""

    def __init__(self, tray_menu: pystray.Menu) -> None:
        """Make the icon with the app's picture and the given menu; `start` shows it."""
        self._icon = pystray.Icon("FortniteRecap", Image.open(ICON_FILE), "FortniteRecap", tray_menu)
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)

    def start(self) -> None:
        """Show the icon from its own thread and return at once."""
        self._thread.start()

    def _run(self) -> None:
        """The icon's message loop. If the icon cannot be made, the app goes on without it."""
        try:
            self._icon.run()
        except Exception:  # noqa: BLE001 - no taskbar, or the shell refused: the window still works
            return

    def refresh(self) -> None:
        """Build the menu again, so an item whose text or visibility changed shows it (any thread)."""
        try:
            self._icon.update_menu()
        except Exception:  # noqa: BLE001 - the icon was never made, or it is going away: the menu is built at its start
            pass

    def stop(self) -> None:
        """Remove the icon and end its thread."""
        try:
            self._icon.stop()
        except Exception:  # noqa: BLE001 - the icon was never made
            pass
        if self._thread.is_alive() and self._thread is not threading.current_thread():  # Quit runs on this thread
            self._thread.join(5)
