"""
The window's parts without a real window: the tray menu's actions (the update item too), the bridge, the one-instance
names, the WebView2 check, and a check of the code that only a user action shows or focuses the window.

They run in the test's own process (on the hidden desktop like every test in this folder), never play a sound and
never open a browser: those calls are replaced by recorders.
"""
from __future__ import annotations

import ast
import importlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from fortniterecap import single_instance, tray, updates

PACKAGE = Path(__file__).resolve().parents[2] / "fortniterecap"
PLAYER_ID = "0123456789abcdef0123456789abcdef"  # invented
RELEASE = updates.Update("v0.2.0", "https://github.com/Phonksly/FortniteRecap/releases/tag/v0.2.0")


@pytest.fixture
def local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """LOCALAPPDATA in a temp folder."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    return tmp_path


# The tray menu ------------------------------------------------------------------------------------------------------

def test_tray_menu_items_call_their_actions() -> None:
    calls: list[str] = []
    sound = {"on": False}

    def flip() -> None:
        calls.append("sound")
        sound["on"] = not sound["on"]

    menu = tray.menu(on_open=lambda: calls.append("open"), on_sound=flip, sound_on=lambda: sound["on"],
                     on_quit=lambda: calls.append("quit"), update_tag=lambda: None,
                     on_update=lambda: calls.append("update"))
    items = list(menu)  # the items that show
    assert [item.text for item in items] == ["Open", "Sound when a match is ready", "Quit"]
    assert items[0].default, "a click on the icon must open the window"
    assert not items[1].checked, "the sound is off by default"
    for item in items:
        item(None)
    assert calls == ["open", "sound", "quit"]
    assert items[1].checked


def test_tray_menu_with_an_update_shows_it_first() -> None:
    calls: list[str] = []
    tag: dict[str, str | None] = {"tag": None}
    menu = tray.menu(on_open=lambda: calls.append("open"), on_sound=lambda: None, sound_on=lambda: False,
                     on_quit=lambda: calls.append("quit"), update_tag=lambda: tag["tag"],
                     on_update=lambda: calls.append("update"))
    assert [item.text for item in menu] == ["Open", "Sound when a match is ready", "Quit"]
    tag["tag"] = "v0.2.0"
    items = list(menu)
    assert [item.text for item in items] == ["Update available: v0.2.0", "Open", "Sound when a match is ready", "Quit"]
    assert [item.default for item in items] == [False, True, False, False], "a click on the icon still opens"
    items[0](None)
    assert calls == ["update"]


def test_tray_without_a_running_icon_stops_quietly() -> None:
    icon = tray.Tray(tray.menu(lambda: None, lambda: None, lambda: False, lambda: None, lambda: None, lambda: None))
    icon.refresh()
    icon.stop()


# The app's own actions, with the window, the engine, the sound and the browser replaced ----------------------------

class FakeEngine:
    def __init__(self, demos_dir, data_dir, on_view, on_match_ready, check_update, on_update) -> None:
        self.toggled: list[str] = []
        self.on_match_ready = on_match_ready
        self.check_update = check_update  # never called here
        self.on_update = on_update

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def view(self) -> dict:
        return {"left": {"kind": "start"}, "sidebar": []}

    def toggle_match(self, match_id: str) -> None:
        self.toggled.append(match_id)


@pytest.fixture
def app_parts(local: Path, monkeypatch: pytest.MonkeyPatch):
    """An App object whose window is never shown and whose sound and browser are recorders."""
    app_module = importlib.import_module("fortniterecap.app")
    record: dict[str, list] = {"sound": [], "browser": [], "window": []}
    monkeypatch.setattr(app_module, "Engine", FakeEngine)
    monkeypatch.setattr(app_module, "play_notification_sound", lambda: record["sound"].append(True))
    monkeypatch.setattr(app_module.webbrowser, "open", lambda url: record["browser"].append(url))
    monkeypatch.delenv(app_module.NO_UPDATE_CHECK_VARIABLE, raising=False)
    app = app_module.App(local / "Demos", instance=None)
    for name in ("show", "restore", "hide", "destroy"):
        monkeypatch.setattr(app.window, name, lambda name=name: record["window"].append(name))
    yield app, record
    app.quit()


def test_tray_actions_of_the_app(app_parts, local: Path) -> None:
    app, record = app_parts
    open_item, sound_item, quit_item = list(app.tray._icon.menu)

    open_item(app.tray._icon)
    assert record["window"] == ["show"]

    app.engine.on_match_ready()
    assert record["sound"] == [], "no sound while the tick is off"
    sound_item(app.tray._icon)
    assert sound_item.checked
    assert json.loads((local / "FortniteRecap" / "settings.json").read_text())["sound"] is True
    app.engine.on_match_ready()
    assert record["sound"] == [True]
    sound_item(app.tray._icon)
    assert json.loads((local / "FortniteRecap" / "settings.json").read_text())["sound"] is False

    quit_item(app.tray._icon)
    assert record["window"] == ["show", "destroy"]
    open_item(app.tray._icon)
    assert record["window"] == ["show", "destroy"], "nothing shows once the app quits"


def test_an_update_adds_the_tray_item_and_its_click_opens_the_release_page(app_parts) -> None:
    app, record = app_parts
    assert app.engine.check_update is updates.check, "the real app asks GitHub"
    assert [item.text for item in app.tray._icon.menu] == ["Open", "Sound when a match is ready", "Quit"]

    app.engine.on_update(RELEASE)  # as the engine's update thread does
    items = list(app.tray._icon.menu)
    assert [item.text for item in items] == ["Update available: v0.2.0", "Open", "Sound when a match is ready", "Quit"]
    assert record == {"sound": [], "browser": [], "window": []}, "no window, no sound, no browser by itself"

    items[0](app.tray._icon)
    assert record["browser"] == [RELEASE.url]
    assert record["window"] == [] and record["sound"] == []

    app.engine.on_update(updates.Update("v0.3.0", "https://elsewhere.test/FortniteRecap/releases/tag/v0.3.0"))
    list(app.tray._icon.menu)[0](app.tray._icon)
    assert record["browser"] == [RELEASE.url], "an address that is not a release page of this app is never opened"


def test_the_update_check_can_be_turned_off(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app_module = importlib.import_module("fortniterecap.app")
    monkeypatch.setattr(app_module, "Engine", FakeEngine)
    monkeypatch.setenv(app_module.NO_UPDATE_CHECK_VARIABLE, "1")
    app = app_module.App(local / "Demos", instance=None)
    monkeypatch.setattr(app.window, "destroy", lambda: None)
    try:
        assert app.engine.check_update is None
    finally:
        app.quit()


def test_bridge_has_exactly_four_methods_and_they_work(app_parts, monkeypatch: pytest.MonkeyPatch) -> None:
    app, record = app_parts
    bridge = app.bridge
    # pywebview gives the page every public attribute of this object (and of objects it holds): only the four.
    public = [name for name in dir(bridge) if not name.startswith("_")]
    assert public == ["copy_text", "open_player", "ready", "toggle_match"]
    assert all(callable(getattr(bridge, name)) for name in public)

    bridge.toggle_match("UnsavedReplay-2026.01.02-03.04.05.replay")
    bridge.toggle_match(None)
    assert app.engine.toggled == ["UnsavedReplay-2026.01.02-03.04.05.replay"]

    bridge.open_player(PLAYER_ID)
    for bad in (None, "", "bot", PLAYER_ID + "0", PLAYER_ID[:-1] + "g"):
        bridge.open_player(bad)
    assert record["browser"] == [f"https://fortnitetracker.com/profile/all/{PLAYER_ID}"]

    copied: list[tuple[str, int]] = []
    app_module = importlib.import_module("fortniterecap.app")
    monkeypatch.setattr(app_module.clipboard, "copy_text", lambda text, owner: copied.append((text, owner)) or True)
    assert bridge.copy_text("Quiet Walrus") is True
    for bad in (None, "", 5):
        assert bridge.copy_text(bad) is False
    assert copied == [("Quiet Walrus", app._hwnd)]
    assert record["browser"] == [f"https://fortnitetracker.com/profile/all/{PLAYER_ID}"], "a copy opens nothing"


def test_the_window_closes_when_windows_or_pywebview_ends_the_app(app_parts) -> None:
    # The close button only hides the window (`_on_closing` cancels the close). A shutdown or log-off, and pywebview's
    # Application.Exit (Ctrl+C in the console it was started from; pywebview calls it every 0.5 s until the window
    # has closed), must close it, or the app would hide the window again and again and never end.
    from System.Windows.Forms import CloseReason

    app, _ = app_parts
    for reason, cancel in ((CloseReason.UserClosing, True), (CloseReason.TaskManagerClosing, True),
                           (CloseReason.WindowsShutDown, False), (CloseReason.ApplicationExitCall, False)):
        args = SimpleNamespace(CloseReason=reason, Cancel=True)
        app._on_form_closing(None, args)
        assert args.Cancel is cancel, reason


# Pushing views to the page ------------------------------------------------------------------------------------------

class SlowPage:
    """A stand-in for the window: each render waits until the test lets it finish."""

    def __init__(self) -> None:
        self.rendered: list[int] = []
        self.release = threading.Event()
        self.started = threading.Event()

    def run_js(self, code: str) -> None:
        self.started.set()
        self.release.wait(10)
        self.rendered.append(json.loads(code[len("window.render("):-1])["n"])


def test_views_go_to_the_page_without_waiting_and_only_the_newest_counts(tmp_path: Path) -> None:
    import time

    app_module = importlib.import_module("fortniterecap.app")
    page = SlowPage()
    view_file = tmp_path / "view.json"
    pusher = app_module._Pusher(page, view_file)
    try:
        pusher.submit({"n": 0})
        time.sleep(0.2)
        assert page.rendered == [] and not page.started.is_set(), "nothing is pushed before the page is ready"

        # The view made when the page said it is ready can be older than the one waiting: the engine may publish
        # between the two, and it never sends a view again that it already gave. The waiting one is drawn.
        pusher.page_ready({"n": 1})
        assert page.started.wait(5)
        started = time.monotonic()
        for n in range(2, 50):
            pusher.submit({"n": n})
        assert time.monotonic() - started < 0.5, "submit must not wait for the page"
        page.release.set()
        end = time.monotonic() + 5
        while page.rendered[-1:] != [49] and time.monotonic() < end:
            time.sleep(0.02)
        assert page.rendered == [0, 49], "views that were replaced before they were drawn are dropped"
        while json.loads(view_file.read_text(encoding="utf-8")) != {"n": 49} and time.monotonic() < end:
            time.sleep(0.02)
        assert json.loads(view_file.read_text(encoding="utf-8")) == {"n": 49}
    finally:
        page.release.set()
        pusher.stop()


class QuickPage:
    """A page that draws at once and records what it drew."""

    def __init__(self) -> None:
        self.rendered: list[int] = []

    def run_js(self, code: str) -> None:
        self.rendered.append(json.loads(code[len("window.render("):-1])["n"])


def test_a_view_file_that_cannot_be_written_does_not_stop_the_views(tmp_path: Path) -> None:
    import time

    app_module = importlib.import_module("fortniterecap.app")
    page = QuickPage()
    pusher = app_module._Pusher(page, tmp_path / "missing folder" / "view.json")
    try:
        pusher.page_ready({"n": 1})
        end = time.monotonic() + 5
        while page.rendered != [1] and time.monotonic() < end:
            time.sleep(0.02)
        pusher.submit({"n": 2})
        while page.rendered != [1, 2] and time.monotonic() < end:
            time.sleep(0.02)
        assert page.rendered == [1, 2], "the push thread must live on after a failed write of the view file"
    finally:
        pusher.stop()


class ScriptPage:
    """A page that records the scripts it was given."""

    def __init__(self) -> None:
        self.scripts: list[str] = []

    def run_js(self, code: str) -> None:
        self.scripts.append(code)


def test_a_name_with_a_lone_surrogate_reaches_the_page_and_the_view_file(tmp_path: Path) -> None:
    # The parser keeps lone surrogates in names. .NET (the web view's script call) and UTF-8 (the view file) refuse
    # them as they are, so the script and the file must be plain ASCII and still give the page the same string.
    import time

    app_module = importlib.import_module("fortniterecap.app")
    page = ScriptPage()
    view_file = tmp_path / "view.json"
    view = {"left": {"kind": "match", "eliminatedBy": [{"name": "Player\ud83d"}], "eliminated": []}, "sidebar": []}
    pusher = app_module._Pusher(page, view_file)
    try:
        pusher.page_ready(view)
        end = time.monotonic() + 5
        while not page.scripts and time.monotonic() < end:
            time.sleep(0.02)
        pusher.submit({"n": 2})
        while len(page.scripts) < 2 and time.monotonic() < end:
            time.sleep(0.02)
        assert len(page.scripts) == 2, "the push thread must live on after such a name"
        first = page.scripts[0]
        assert first.isascii()
        assert json.loads(first[len("window.render("):-1]) == view
        while json.loads(view_file.read_text(encoding="utf-8")) != {"n": 2} and time.monotonic() < end:
            time.sleep(0.02)
        assert json.loads(view_file.read_text(encoding="utf-8")) == {"n": 2}
    finally:
        pusher.stop()


def test_a_sound_that_cannot_play_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    # The sound is played on the engine's reader thread: an error there would end every later read.
    app_module = importlib.import_module("fortniterecap.app")

    def fail(*_args: object) -> None:
        raise RuntimeError("Failed to play sound")

    monkeypatch.setattr(app_module.winsound, "PlaySound", fail)
    app_module.play_notification_sound()


# One instance -------------------------------------------------------------------------------------------------------

def test_one_instance_per_data_folder(tmp_path: Path) -> None:
    assert single_instance.base_name(tmp_path / "a") != single_instance.base_name(tmp_path / "b")
    assert single_instance.base_name(tmp_path / "a") == single_instance.base_name(Path(str(tmp_path / "A") + "\\"))

    shown = threading.Event()
    first = single_instance.claim(tmp_path / "a")
    assert first is not None
    try:
        first.listen(on_show=shown.set, on_quit=lambda: None)
        other = single_instance.claim(tmp_path / "b")
        assert other is not None
        other.close()
        assert single_instance.claim(tmp_path / "a") is None
        assert shown.wait(5), "a second start must ask the first to show its window"
    finally:
        first.close()


def test_quit_asks_the_instance_and_waits_for_it(tmp_path: Path) -> None:
    claimed, quit_asked, done = threading.Event(), threading.Event(), threading.Event()

    def running_app() -> None:  # the instance lives on its own thread, as in a real app's main thread
        instance = single_instance.claim(tmp_path)
        instance.listen(on_show=lambda: None, on_quit=quit_asked.set)
        claimed.set()
        quit_asked.wait(10)
        instance.close()
        done.set()

    thread = threading.Thread(target=running_app)
    thread.start()
    assert claimed.wait(5)
    assert single_instance.ask_to_quit(tmp_path, timeout_s=10)
    assert done.is_set()
    thread.join(5)
    assert single_instance.ask_to_quit(tmp_path, timeout_s=1), "nothing runs: nothing to wait for"


# WebView2 -----------------------------------------------------------------------------------------------------------

def test_webview2_is_found_on_this_pc() -> None:
    main_module = importlib.import_module("fortniterecap.__main__")
    assert main_module.webview2_installed()


def test_missing_webview2_shows_one_message_box_and_exits(local: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import ctypes

    main_module = importlib.import_module("fortniterecap.__main__")
    boxes: list[tuple] = []
    monkeypatch.setattr(main_module, "webview2_installed", lambda: False)
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *args: boxes.append(args) or 1)
    assert main_module.main([]) == 1
    assert len(boxes) == 1
    assert "https://developer.microsoft.com/microsoft-edge/webview2/" in boxes[0][1]
    assert single_instance.claim(local / "FortniteRecap") is not None, "the instance name must be free again"


# Only a user action shows the window ------------------------------------------------------------------------------

# pywebview's resize() and set_window_size() show a hidden window (SetWindowPos with SWP_SHOWWINDOW); its dialogs are
# modal boxes that take the focus.
FRONT_CALLS = {"show", "restore", "Show", "Activate", "BringToFront", "Focus", "SetForegroundWindow", "ShowWindow",
               "SetWindowPos", "SwitchToThisWindow", "BringWindowToTop", "SetActiveWindow", "SetFocus", "move", "resize",
               "set_window_size", "maximize", "toggle_fullscreen", "on_top", "Select", "create_confirmation_dialog",
               "create_file_dialog"}
# Properties of a WinForms form or control that show or raise it when set. Setting one to False, or to the window's
# own visibility (the page follows the window), shows nothing.
FRONT_PROPERTIES = {"Visible", "TopMost", "WindowState"}
FRONT_FUNCTION = "bring_to_front_by_user"
# Where the front function may be named: __init__ gives it to the tray's Open (also a click on the icon); _started
# calls it once at the start and gives it to the second start.
USER_ACTIONS = {"_started", "__init__"}


def shows_nothing(value: ast.expr) -> bool:
    """A value that cannot show or raise a window when set: False, or a copy of a Visible property."""
    return (isinstance(value, ast.Constant) and value.value is False) or (
        isinstance(value, ast.Attribute) and value.attr == "Visible")


def calls_in(tree: ast.AST) -> list[tuple[str, int]]:
    """(name, line) of every call of a front-related name, attribute or plain, and of every assignment that can show
    or raise a window."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr in FRONT_PROPERTIES and not shows_nothing(
                        node.value):
                    found.append((f"{target.attr} =", node.lineno))
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            if name in FRONT_CALLS:
                found.append((name, node.lineno))
            for keyword in node.keywords:
                if keyword.arg in ("hidden", "on_top", "focus") and not (
                        keyword.arg == "hidden" and isinstance(keyword.value, ast.Constant) and keyword.value.value):
                    found.append((f"{keyword.arg}=", node.lineno))
    return found


def test_only_the_user_action_function_shows_or_focuses_the_window() -> None:
    app_tree = ast.parse((PACKAGE / "app.py").read_text(encoding="utf-8"))
    front = [node for node in ast.walk(app_tree) if isinstance(node, ast.FunctionDef) and node.name == FRONT_FUNCTION]
    assert len(front) == 1
    inside = {("app.py", name, line) for name, line in calls_in(front[0])}
    assert {name for _, name, _ in inside} == {"SetWindowPos", "show", "restore"}

    for path in sorted(PACKAGE.rglob("*.py")):
        outside = [call for call in calls_in(ast.parse(path.read_text(encoding="utf-8")))
                   if (path.relative_to(PACKAGE).as_posix(), *call) not in inside]
        assert not outside, f"{path.name} shows, raises or focuses the window outside {FRONT_FUNCTION}: {outside}"

    create = [node for node in ast.walk(app_tree) if isinstance(node, ast.Call)
              and getattr(node.func, "attr", "") == "create_window"]
    assert len(create) == 1
    assert any(k.arg == "hidden" and getattr(k.value, "value", None) is True for k in create[0].keywords), \
        "the window is made hidden; only the start, a user action, shows it"


def test_the_front_check_finds_what_shows_or_raises_a_window() -> None:
    code = """
form.Visible = True
form.TopMost = True
form.WindowState = state
window.resize(732, 900)
user32.BringWindowToTop(hwnd)
web_view.Visible = False
web_view.Visible = form.Visible
"""
    found = sorted(calls_in(ast.parse(code)), key=lambda call: call[1])
    assert [name for name, _ in found] == ["Visible =", "TopMost =", "WindowState =", "resize", "BringWindowToTop"]


def test_the_front_function_is_named_only_where_a_user_acts() -> None:
    tree = ast.parse((PACKAGE / "app.py").read_text(encoding="utf-8"))
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        names = {node.attr for node in ast.walk(function) if isinstance(node, ast.Attribute)}
        if FRONT_FUNCTION in names:
            assert function.name in USER_ACTIONS, f"{function.name} must not bring the window to the front"
