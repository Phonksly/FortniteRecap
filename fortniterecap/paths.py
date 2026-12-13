"""The app's folders and files on disk.

Every path is computed when it is asked for, from the LOCALAPPDATA environment variable, so a test (or a test
instance of the app) that points LOCALAPPDATA at a temp folder gets its own data and its own Demos folder.
"""

import os
from pathlib import Path


def local_app_data() -> Path:
    """Return the Windows per-user local data folder (%LOCALAPPDATA%), with a fallback under the home folder."""
    value = os.environ.get("LOCALAPPDATA")
    if value:
        return Path(value)
    return Path.home() / "AppData" / "Local"


def data_dir() -> Path:
    """Return the app's own data folder: %LOCALAPPDATA%\\FortniteRecap."""
    return local_app_data() / "FortniteRecap"


def settings_file() -> Path:
    """Return the settings file (window position and height, the sound tick)."""
    return data_dir() / "settings.json"


def webview_dir() -> Path:
    """Return the folder for WebView2's own data, so it does not go next to the exe."""
    return data_dir() / "webview"


def default_demos_dir() -> Path:
    """Return the folder where Fortnite saves its replays: %LOCALAPPDATA%\\FortniteGame\\Saved\\Demos."""
    return local_app_data() / "FortniteGame" / "Saved" / "Demos"
