"""
Runs the real app in this process (on the hidden desktop the test starts it on) and reads back what its web view
allows, then quits and prints JSON. The test sets LOCALAPPDATA, so the app's data is the test's own.

    web_view_probe.py DEMOS_DIR

What it reports: the web view's settings as the app left them (zoom, browser keys, context menu, dev tools, status
bar, swipe, autofill); whether a file may be dropped on the window; what a click on a player's copy button in the real
page gave Python (the clipboard call is replaced by a recorder, so the user's clipboard is never touched) and whether
the button then shows its check; whether the page is still there after it tried to go to another address; how many
new-window requests were answered, and what the default browser was asked to open (must be nothing).

Keys are not sent here: keys posted to the web view's window do not reach its browser-key handling, even with the
browser keys on, so reading the setting back is the proof.
"""
import json
import sys
import threading
import time
import webbrowser
from pathlib import Path

SETTINGS = ("IsZoomControlEnabled", "IsPinchZoomEnabled", "AreBrowserAcceleratorKeysEnabled",
            "AreDefaultContextMenusEnabled", "AreDevToolsEnabled", "IsStatusBarEnabled", "IsSwipeNavigationEnabled",
            "IsGeneralAutofillEnabled", "IsPasswordAutosaveEnabled")


# An open match with one invented player, for the copy button.
PLAYER_VIEW = {"left": {"kind": "match", "eliminatedBy": [], "eliminated": [
    {"name": "Quiet Walrus", "anonymousLabel": None, "bot": False, "epicId": "0f" * 16, "skin": None,
     "skinUrl": None}]}, "sidebar": []}


def main() -> None:
    """Start the app, look at its web view once the page is ready, quit, print the answer."""
    demos = Path(sys.argv[1])
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from fortniterecap import app as app_module, paths, single_instance
    from System import Func, Type

    opened: list[str] = []
    webbrowser.open = lambda url, *args, **kwargs: opened.append(url) or True
    copied: list[list] = []
    app_module.clipboard.copy_text = lambda text, owner=0: copied.append([text, bool(owner)]) or True
    edge = app_module.winforms.Chromium.EdgeChrome
    answer_new_window = edge.on_new_window_request
    new_windows: list[int] = []

    def counted(self, sender, args) -> None:
        new_windows.append(1)
        answer_new_window(self, sender, args)

    edge.on_new_window_request = counted
    loaded = threading.Event()
    page_ready = app_module.App.page_ready

    def noted_page_ready(self) -> None:
        loaded.set()
        page_ready(self)

    app_module.App.page_ready = noted_page_ready
    instance = single_instance.claim(paths.data_dir())
    app = app_module.App(demos, instance)
    result: dict = {}

    def look() -> None:
        try:
            result["pageLoaded"] = loaded.wait(30)
            time.sleep(0.5)
            web_view = app.window.native.browser.webview

            def read() -> None:
                current = web_view.CoreWebView2.Settings
                result["settings"] = {name: bool(getattr(current, name)) for name in SETTINGS}
                result["allowExternalDrop"] = bool(web_view.AllowExternalDrop)
            app.window.native.Invoke(Func[Type](read))

            app.window.run_js(f"window.render({json.dumps(PLAYER_VIEW)});"
                              " document.querySelector('.row .act.copy').click()")
            end = time.monotonic() + 10
            while not copied and time.monotonic() < end:
                time.sleep(0.05)
            time.sleep(0.2)
            result["copied"] = copied
            result["checkShown"] = app.window.evaluate_js(
                "getComputedStyle(document.querySelector('.row .act.copy svg:last-child')).display !== 'none'")

            page = app.window.evaluate_js("window.location.href")
            app.window.run_js("window.open('about:blank'); window.open('https://example.com/')")
            app.window.run_js("window.location.href = 'https://example.com/'")
            time.sleep(1.5)
            result["pageStays"] = bool(page) and app.window.evaluate_js("window.location.href") == page
            result["newWindowRequests"] = len(new_windows)
            result["browserOpened"] = opened
        finally:
            app.quit()

    threading.Thread(target=look, daemon=True).start()
    app.run()
    instance.close()
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
