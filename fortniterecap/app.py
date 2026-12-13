"""The window: the page in a WebView2 window, the bridge to the page, the tray icon, the sound, the update notice in
the tray and a clean quit.

Threads: the main thread runs pywebview, which runs the WinForms message loop until the window is destroyed. The
engine works on its own threads and hands each new view to a "push" thread, which keeps only the newest one and
gives it to the page, so a slow page never holds up the engine. The page calls the bridge on short-lived threads.

The window comes to the front only through `bring_to_front_by_user`, and only on a user action: the start, the
tray's Open or a click on the tray icon, a second start. A new view never shows, raises or focuses it.
"""

import ctypes
import json
import os
import tempfile
import threading
import webbrowser
import winsound
from ctypes import wintypes
from pathlib import Path
from urllib.parse import unquote

import webview
from webview.platforms import winforms

from System.Drawing import Point, Size  # noqa: E402 - pythonnet's .NET names exist once pywebview has loaded WinForms
from System.Windows.Forms import CloseReason, FormStartPosition  # noqa: E402

import fortniterecap
from fortniterecap import clipboard, links, paths, settings, tray, updates
from fortniterecap.engine import Engine
from fortniterecap.single_instance import Instance

TITLE = "FortniteRecap"
PAGE = Path(fortniterecap.__file__).parent / "ui" / "index.html"
PAGE_TAIL = "/fortniterecap/ui/index.html"  # how the page's address ends; the only address the web view may show
WIDTH = 732  # CSS px: the player list (460) and the sidebar (272); the width is fixed
DEFAULT_HEIGHT = 800  # CSS px
MIN_HEIGHT = 480  # CSS px
BACKGROUND = "#0A0A0A"
VIEW_FILE_VARIABLE = "FORTNITERECAP_VIEW_FILE"  # tests read the views from this file
NO_UPDATE_CHECK_VARIABLE = "FORTNITERECAP_NO_UPDATE_CHECK"  # set (to anything) to never ask GitHub; the tests set it
MONITOR_DEFAULTTONULL = 0
MONITOR_DEFAULTTONEAREST = 2
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0004, 0x0010

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetDpiForWindow.argtypes = [wintypes.HWND]
_user32.GetDpiForWindow.restype = wintypes.UINT
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
_user32.MonitorFromPoint.restype = wintypes.HMONITOR
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.UINT]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def chromium_ready() -> bool:
    """Tell whether pywebview found the WebView2 runtime; without it, pywebview would quietly use Internet Explorer."""
    return bool(winforms.is_chromium)


# The two places that touch pywebview internals.
# pywebview sets the title bar's colour from the Windows theme when the window is made and again at every theme
# change (DwmSetWindowAttribute, attribute 20). The app's look is always dark, so its answer is always "dark": this
# alone keeps the native title bar dark.
winforms.BrowserView.BrowserForm.is_dark_theme = lambda self: True
# A request for a new window (a middle click, window.open) would open in the default browser. The app needs no new
# windows (a player's page opens through the bridge), so such a request is answered and nothing opens.
if winforms.is_chromium:  # without WebView2 the app only shows its message box
    winforms.Chromium.EdgeChrome.on_new_window_request = lambda self, sender, args: args.set_Handled(True)


def _on_a_monitor(x: int, y: int) -> bool:
    """Tell whether a monitor is at a point (a saved position may be on a monitor that is unplugged now)."""
    return bool(_user32.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONULL))


def _place_on_a_screen(hwnd: int) -> tuple[int, int] | None:
    """Where a window that is on no screen (its monitor was unplugged while it was in the tray) goes: the nearest
    work area. None when it is on a screen."""
    if _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL):
        return None
    rect = wintypes.RECT()
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    monitor = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not (_user32.GetWindowRect(hwnd, ctypes.byref(rect)) and _user32.GetMonitorInfoW(monitor, ctypes.byref(info))):
        return None
    work = info.rcWork
    x = min(max(rect.left, work.left), max(work.left, work.right - (rect.right - rect.left)))
    y = min(max(rect.top, work.top), max(work.top, work.bottom - (rect.bottom - rect.top)))
    return x, y


def _write_atomic(path: Path, text: str) -> None:
    """Write a text file through a temp file and a replace, so a reader never sees half of it. A failed write is
    dropped (the next view tries again), so it never ends the push thread."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        if tmp is not None:
            Path(tmp).unlink(missing_ok=True)


def play_notification_sound() -> None:
    """Play Windows' own notification sound without waiting; nothing when the user's sound scheme has none.
    It runs on the engine's reader thread, so a sound that cannot play (no audio device) must not raise."""
    try:
        winsound.PlaySound("Notification.Default", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except RuntimeError:  # winsound's "Failed to play sound"
        pass


class _Pusher:
    """Gives views to the page from a thread of its own. Only the newest view waits; older ones are dropped."""

    def __init__(self, window: webview.Window, view_file: Path | None) -> None:
        """Nothing is pushed until the page said it is ready."""
        self._window = window
        self._view_file = view_file
        self._lock = threading.Condition()
        self._view: dict | None = None
        self._ready = False
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="push", daemon=True)
        self._thread.start()

    def submit(self, view: dict) -> None:
        """Queue a view to show, replacing one that has not been shown yet. Returns at once."""
        with self._lock:
            self._view = view
            self._lock.notify()

    def page_ready(self, view: dict) -> None:
        """The page has loaded: from now on views go to it, starting with this one. A view that is already waiting
        wins: the engine may have published it after `view` was made, and a newer state comes at its next tick."""
        with self._lock:
            self._ready = True
            if self._view is None:
                self._view = view
            self._lock.notify()

    def stop(self) -> None:
        """Push nothing more."""
        with self._lock:
            self._stopped = True
            self._lock.notify()

    def _run(self) -> None:
        """Wait for a view and hand it to the page; a view that came in meanwhile replaces the one waiting."""
        while True:
            with self._lock:
                while not self._stopped and not (self._ready and self._view is not None):
                    self._lock.wait()
                if self._stopped:
                    return
                view, self._view = self._view, None
            # Plain ASCII: a player name may hold a lone surrogate, which .NET (the web view) and UTF-8 (the view file)
            # refuse; as a \u escape the page still gets the same string.
            text = json.dumps(view)
            try:
                self._window.run_js(f"window.render({text})")
            except Exception:  # noqa: BLE001 - the window is going away; the next view, if any, tries again
                pass
            if self._view_file is not None:
                _write_atomic(self._view_file, text)


class Bridge:
    """What the page may call (pywebview.api). Exactly these four methods; everything else is private."""

    def __init__(self, app: "App") -> None:
        self._app = app

    def ready(self) -> None:
        """The page has loaded and can draw: send it the current view."""
        self._app.page_ready()

    def toggle_match(self, match_id: str) -> None:
        """A click on a sidebar item: open a match, or close it when it is open; the item of the match being played
        closes the open match."""
        if isinstance(match_id, str):
            self._app.engine.toggle_match(match_id)

    def open_player(self, epic_id: str) -> None:
        """A click on a player: open their Fortnite Tracker page in the default browser. Nothing for a bad id."""
        url = links.tracker_url(epic_id)
        if url is not None:
            webbrowser.open(url)

    def copy_text(self, text: str) -> bool:
        """A click on a player's copy button: put their name on the clipboard. True when it is there."""
        return isinstance(text, str) and bool(text) and self._app.copy_to_clipboard(text)


class App:
    """The running app: the window, the engine, the tray icon and the settings."""

    def __init__(self, demos_dir: Path, instance: Instance) -> None:
        """Make the window (hidden until `run`), the engine and the tray icon."""
        self._instance = instance
        self._settings_file = paths.settings_file()
        self._settings = settings.load(self._settings_file)
        self._settings_lock = threading.Lock()
        self._quitting = threading.Event()
        self._hwnd = 0
        self._update: updates.Update | None = None  # a newer release, once the engine's check found one
        self.bridge = Bridge(self)
        self.window = webview.create_window(
            TITLE, PAGE.as_uri(), js_api=self.bridge, width=WIDTH, height=DEFAULT_HEIGHT, min_size=(WIDTH, MIN_HEIGHT),
            hidden=True, text_select=False, zoomable=False, background_color=BACKGROUND)
        self.window.events.before_show += self._before_show
        self.window.events.closing += self._on_closing
        view_file = os.environ.get(VIEW_FILE_VARIABLE)
        self._pusher = _Pusher(self.window, Path(view_file) if view_file else None)
        check_update = None if os.environ.get(NO_UPDATE_CHECK_VARIABLE) else updates.check
        self.engine = Engine(demos_dir, paths.data_dir(), on_view=self._pusher.submit,
                             on_match_ready=self.on_match_ready, check_update=check_update,
                             on_update=self.on_update_found)
        self.tray = tray.Tray(tray.menu(on_open=self.bring_to_front_by_user, on_sound=self.toggle_sound,
                                        sound_on=lambda: self._settings.sound, on_quit=self.quit,
                                        update_tag=self.update_tag, on_update=self.open_update_page))

    def run(self) -> None:
        """Run until Quit: start the engine and the tray, show the window, then end everything in order."""
        self.engine.start()
        try:
            # Without icon= pywebview takes the icon of the running program, which from source is python.exe's.
            webview.start(self._started, gui="edgechromium", private_mode=False,
                          storage_path=str(paths.webview_dir()), debug=False, icon=str(tray.ICON_FILE))
        finally:
            self._quitting.set()
            self._pusher.stop()
            self.tray.stop()
            self.engine.stop()

    def _started(self) -> None:
        """Runs once the GUI is up (on a thread of pywebview): the tray icon, then the window, because the user started
        the app. From now on a second start or --quit is answered (one that came earlier waits until now)."""
        self.tray.start()
        self.bring_to_front_by_user()
        self._instance.listen(on_show=self.bring_to_front_by_user, on_quit=self.quit)

    # The one place that shows the window or gives it the focus. Call it only for a user action.
    def bring_to_front_by_user(self) -> None:
        """Show the window on a screen, un-minimize it and bring it to the front."""
        if self._quitting.is_set():
            return
        place = _place_on_a_screen(self._hwnd) if self._hwnd else None
        if place is not None:
            _user32.SetWindowPos(self._hwnd, None, *place, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        self.window.show()
        if self._hwnd and _user32.IsIconic(self._hwnd):
            self.window.restore()

    def page_ready(self) -> None:
        """The page called ready(): send it the current view."""
        self._pusher.page_ready(self.engine.view())

    def _on_web_view_ready(self, sender: object, args: object) -> None:
        """GUI thread, once the web view exists and before the page loads (after pywebview's own set-up, so these
        values win): a window, not a browser. No zoom (keys, wheel, pinch), no browser keys (F5, Ctrl+R, Ctrl+F,
        Ctrl+P, F12, Alt+Left, ...), no context menu, dev tools, status bar, swipe navigation or autofill, and the
        page is the only place it may show."""
        if not args.IsSuccess:
            return
        core = sender.CoreWebView2
        web_settings = core.Settings
        web_settings.IsZoomControlEnabled = False
        web_settings.IsPinchZoomEnabled = False
        web_settings.AreBrowserAcceleratorKeysEnabled = False
        web_settings.AreDefaultContextMenusEnabled = False
        web_settings.AreDevToolsEnabled = False
        web_settings.IsStatusBarEnabled = False
        web_settings.IsSwipeNavigationEnabled = False
        web_settings.IsGeneralAutofillEnabled = False
        web_settings.IsPasswordAutosaveEnabled = False
        core.NavigationStarting += self._on_navigation_starting

    @staticmethod
    def _on_navigation_starting(_sender: object, args: object) -> None:
        """GUI thread: the web view may only show the app's page; any other address (a link, a web page) is refused.
        The page is known by its file name, not its whole path, so a short (8.3) or re-spelled temp folder of the exe
        can never lock the app out of its own page."""
        uri = unquote(str(args.Uri)).lower()
        if not (uri.startswith("file:") and uri.endswith(PAGE_TAIL)):
            args.Cancel = True

    def copy_to_clipboard(self, text: str) -> bool:
        """Put text on the clipboard, owned by the window. True when it is there."""
        return clipboard.copy_text(text, self._hwnd)

    def on_match_ready(self) -> None:
        """A match that just ended was read: play the sound when the user ticked it in the tray menu."""
        if self._settings.sound:
            play_notification_sound()

    def on_update_found(self, update: updates.Update) -> None:
        """The engine found a newer release: the tray menu gets its item. Nothing else changes (no window, no sound,
        nothing in the page)."""
        if update != self._update:
            self._update = update
            self.tray.refresh()

    def update_tag(self) -> str | None:
        """The tag of the newer release the tray offers, or None."""
        update = self._update
        return None if update is None else update.tag

    def open_update_page(self) -> None:
        """The tray's update item: open the release page in the default browser (checked again before it opens)."""
        update = self._update
        if update is not None and updates.valid_page(update.url):
            webbrowser.open(update.url)

    def toggle_sound(self) -> None:
        """The tray's sound tick: flip it and save it (pystray redraws the menu after each of its actions)."""
        with self._settings_lock:
            self._settings.sound = not self._settings.sound
        self._save_settings()

    def quit(self) -> None:
        """End the app: remember the window, stop pushing, remove the tray icon and close the window.

        `run` then stops the engine (and a running reader) once the window is gone.
        """
        if self._quitting.is_set():
            return
        self._quitting.set()
        self._remember_window()
        self._pusher.stop()
        self.tray.stop()
        self.window.destroy()

    def _before_show(self, window: webview.Window) -> None:
        """GUI thread, the form exists but is not shown: remembered place, exact inner size."""
        form = window.native
        self._hwnd = form.Handle.ToInt64()
        s = self._settings
        if s.x is not None and s.y is not None and _on_a_monitor(s.x + 100, s.y + 10):
            form.StartPosition = FormStartPosition.Manual
            form.Location = Point(s.x, s.y)
        scale = _user32.GetDpiForWindow(self._hwnd) / 96
        height = max(MIN_HEIGHT, s.height or DEFAULT_HEIGHT)
        form.ClientSize = Size(round(WIDTH * scale), round(height * scale))
        outer_width = form.Size.Width
        frame_height = form.Size.Height - form.ClientSize.Height
        form.MinimumSize = Size(outer_width, frame_height + round(MIN_HEIGHT * scale))
        form.MaximumSize = Size(outer_width, 100000)
        form.MaximizeBox = False
        form.FormClosing += self._on_form_closing
        form.VisibleChanged += self._on_visible_changed
        web_view = form.browser.webview  # pywebview's WebView2 control; its set-up finishes later, on this thread
        web_view.AllowExternalDrop = False  # a file dropped on the window would replace the page
        web_view.CoreWebView2InitializationCompleted += self._on_web_view_ready
        self._fit_on_screen(form, frame_height + round(MIN_HEIGHT * scale))

    @staticmethod
    def _fit_on_screen(form: object, min_outer_height: int) -> None:
        """Keep the window inside the work area of its screen: a saved height may be taller than this screen."""
        location = form.Location
        monitor = _user32.MonitorFromPoint(wintypes.POINT(location.X + 100, location.Y + 10), MONITOR_DEFAULTTONEAREST)
        info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
        if not monitor or not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return
        work = info.rcWork
        if form.Size.Height > work.bottom - work.top:
            form.Size = Size(form.Size.Width, max(min_outer_height, work.bottom - work.top))
        if form.StartPosition == FormStartPosition.Manual:
            x = min(max(location.X, work.left), max(work.left, work.right - form.Size.Width))
            y = min(max(location.Y, work.top), max(work.top, work.bottom - form.Size.Height))
            form.Location = Point(x, y)

    def _on_closing(self) -> bool:
        """GUI thread. The close button hides the window to the tray; only Quit really closes it.

        The page is hidden first, while the window is still shown: only then does the web view learn it, and in the
        tray the page draws nothing (no loop, no shimmer). Hiding the window alone keeps it drawing."""
        if self._quitting.is_set():
            return True
        self._remember_window()
        self.window.native.browser.webview.Visible = False
        self.window.hide()
        return False

    def _on_form_closing(self, _sender: object, args: object) -> None:
        """GUI thread, after `_on_closing`. When Windows shuts down or logs off, or pywebview ends its message loop
        (Ctrl+C in the console it was started from), let the window close; then `run` ends the app. So a window that
        hides to the tray never holds up a shutdown and never hides again and again."""
        if args.CloseReason in (CloseReason.WindowsShutDown, CloseReason.ApplicationExitCall):
            args.Cancel = False

    def _on_visible_changed(self, _sender: object, _args: object) -> None:
        """GUI thread: a shown window shows its page again (`_on_closing` hid it), which then draws the current view
        at once."""
        form = self.window.native  # pywebview's form; the sender is only its .NET part
        form.browser.webview.Visible = form.Visible

    def _remember_window(self) -> None:
        """Save where the window is and its inner height (CSS px). Not while it is minimized."""
        hwnd = self._hwnd
        if not hwnd or _user32.IsIconic(hwnd):
            return
        rect, client = wintypes.RECT(), wintypes.RECT()
        if not (_user32.GetWindowRect(hwnd, ctypes.byref(rect)) and _user32.GetClientRect(hwnd, ctypes.byref(client))):
            return
        scale = _user32.GetDpiForWindow(hwnd) / 96 or 1
        with self._settings_lock:
            self._settings.x, self._settings.y = rect.left, rect.top
            self._settings.height = max(MIN_HEIGHT, round((client.bottom - client.top) / scale))
        self._save_settings()

    def _save_settings(self) -> None:
        """Write the settings file; a failed write only loses the remembered values."""
        with self._settings_lock:
            try:
                settings.save(self._settings_file, self._settings)
            except OSError:
                pass


def run(demos_dir: Path, instance: Instance) -> None:
    """Run the app until the user quits."""
    App(demos_dir, instance).run()
