"""Start FortniteRecap: `python -m fortniterecap [--demos-dir FOLDER] [--quit]`, or the built exe.

One instance per data folder: a second start brings the running window to the front and exits; `--quit` asks the
running instance to quit, waits until it has ended and exits. Without the WebView2 runtime the app shows one message
box with Microsoft's download page and exits.
"""

import argparse
import ctypes
import multiprocessing
import sys
import traceback
import winreg
from pathlib import Path

from fortniterecap import paths, single_instance

WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"  # the WebView2 runtime's id in Edge's updater
MB_ICONERROR = 0x10


def webview2_installed() -> bool:
    """Tell whether the WebView2 runtime is installed, from the version its installer writes to the registry."""
    keys = ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"))
    for root, path in keys:
        try:
            with winreg.OpenKey(root, path) as key:
                version, _ = winreg.QueryValueEx(key, "pv")
        except OSError:
            continue
        if version and version != "0.0.0.0":
            return True
    return False


def tell_webview2_missing() -> None:
    """The one message box of the app: WebView2 is missing, and where to get it."""
    text = ("FortniteRecap needs the Microsoft Edge WebView2 Runtime, which is not installed on this PC.\n\n"
            f"Download it from Microsoft:\n{WEBVIEW2_URL}")
    ctypes.windll.user32.MessageBoxW(None, text, "FortniteRecap", MB_ICONERROR)


def parse_args(argv: list[str]) -> argparse.Namespace:
    """The command line."""
    parser = argparse.ArgumentParser(prog="FortniteRecap", description="Shows who you eliminated and who "
                                     "eliminated you, read from Fortnite's replays.")
    parser.add_argument("--demos-dir", type=Path, help="the replay folder to watch (default: Fortnite's own)")
    parser.add_argument("--quit", action="store_true", help="ask the running FortniteRecap to quit")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    """Run the app, or talk to the running one. Returns the exit code."""
    args = parse_args(argv)
    data_dir = paths.data_dir()
    if args.quit:
        return 0 if single_instance.ask_to_quit(data_dir) else 1
    instance = single_instance.claim(data_dir)
    if instance is None:
        return 0  # the running instance shows its window
    try:
        if not webview2_installed():
            tell_webview2_missing()
            return 1
        from fortniterecap import app  # loads pywebview and .NET: only once WebView2 is known to be there
        if not app.chromium_ready():
            tell_webview2_missing()
            return 1
        app.run(args.demos_dir or paths.default_demos_dir(), instance)
        return 0
    finally:
        instance.close()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        code = main(sys.argv[1:])
    except Exception:  # noqa: BLE001 - a windowed exe would show a blocking error box; end quietly instead
        if sys.stderr is not None:
            traceback.print_exc()
        code = 1
    sys.exit(code)
