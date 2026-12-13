"""Tests of the small support modules: the app's paths, the settings file and the Fortnite Tracker link."""

import json
import os
from pathlib import Path

import pytest

import fortniterecap
from fortniterecap import links, paths, settings
from fortniterecap.settings import Settings


# --- paths -------------------------------------------------------------------------------------------------------

def test_paths_follow_localappdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = tmp_path / "FortniteRecap"
    assert paths.data_dir() == data
    assert paths.settings_file() == data / "settings.json"
    assert paths.webview_dir() == data / "webview"
    assert paths.default_demos_dir() == tmp_path / "FortniteGame" / "Saved" / "Demos"


def test_paths_are_computed_at_each_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "one"))
    first = paths.data_dir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "two"))
    assert paths.data_dir() != first
    assert paths.data_dir() == tmp_path / "two" / "FortniteRecap"


def test_paths_create_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    paths.data_dir(), paths.settings_file(), paths.webview_dir(), paths.default_demos_dir()
    assert list(tmp_path.iterdir()) == []


def test_version() -> None:
    assert fortniterecap.__version__ == "0.1.0"


# --- settings ----------------------------------------------------------------------------------------------------

def test_settings_defaults_when_missing(tmp_path: Path) -> None:
    loaded = settings.load(tmp_path / "settings.json")
    assert loaded == Settings(x=None, y=None, height=None, sound=False)


def test_settings_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "settings.json"
    saved = Settings(x=-1200, y=40, height=900, sound=True)
    settings.save(path, saved)
    assert settings.load(path) == saved
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "x": -1200, "y": 40, "height": 900, "sound": True}


@pytest.mark.parametrize("text", ["", "{", "not json", "[1, 2]", "null", "42", '"text"', "\x00\xff"])
def test_settings_damaged_file_gives_defaults(tmp_path: Path, text: str) -> None:
    path = tmp_path / "settings.json"
    path.write_text(text, encoding="latin-1")
    assert settings.load(path) == Settings()


def test_settings_nesting_too_deep_gives_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
    assert settings.load(path) == Settings()


def test_settings_binary_garbage_gives_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xff\xfe\x00\x81garbage")
    assert settings.load(path) == Settings()


def test_settings_partial_file_keeps_defaults_for_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"sound": true, "height": 900}', encoding="utf-8")
    assert settings.load(path) == Settings(height=900, sound=True)


def test_settings_unknown_keys_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"x": 10, "theme": "light", "volume": 3}', encoding="utf-8")
    assert settings.load(path) == Settings(x=10)


def test_settings_wrong_types_fall_back(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"x": "10", "y": 1.5, "height": [800], "sound": 1}', encoding="utf-8")
    assert settings.load(path) == Settings()


def test_settings_window_values_beyond_any_screen_fall_back(tmp_path: Path) -> None:
    # Windows' coordinates are 32-bit: a value like this would make the window fail to open at every start.
    path = tmp_path / "settings.json"
    path.write_text('{"x": 1099511627776, "y": -100001, "height": 99999999999, "sound": true}', encoding="utf-8")
    assert settings.load(path) == Settings(sound=True)
    path.write_text('{"x": -100000, "y": 100000, "height": 2160}', encoding="utf-8")
    assert settings.load(path) == Settings(x=-100000, y=100000, height=2160)


def test_settings_null_window_fields_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"x": null, "y": 5, "sound": false}', encoding="utf-8")
    assert settings.load(path) == Settings(y=5)


def test_settings_save_replaces_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "settings.json"
    settings.save(path, Settings(x=1, sound=True))

    def broken_replace(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        settings.save(path, Settings(x=2))
    # The old file is whole and no temp file is left behind.
    assert settings.load(path) == Settings(x=1, sound=True)
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_settings_save_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings.save(path, Settings(x=1))
    settings.save(path, Settings(x=2, height=600))
    assert settings.load(path) == Settings(x=2, height=600)
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


# --- links -------------------------------------------------------------------------------------------------------

GOOD_ID = "0123456789abcdef0123456789ABCDEF"


def test_tracker_url_good_id() -> None:
    assert links.tracker_url(GOOD_ID) == f"https://fortnitetracker.com/profile/all/{GOOD_ID}"


def test_tracker_url_lower_case_id() -> None:
    assert links.tracker_url("a" * 32) == "https://fortnitetracker.com/profile/all/" + "a" * 32


@pytest.mark.parametrize("bad", [
    None, "", "a" * 31, "a" * 33, "g" * 32, GOOD_ID + "\n", " " + GOOD_ID[1:], GOOD_ID[:-1] + "/",
    "../" + GOOD_ID[3:], "0123456789abcdef0123456789abcde%", 12345, b"0" * 32,
])
def test_tracker_url_bad_id(bad: object) -> None:
    assert links.tracker_url(bad) is None  # type: ignore[arg-type]
