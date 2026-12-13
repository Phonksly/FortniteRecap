"""The engine against a fake Demos folder: a fake reader, a clock moved by hand and short intervals, so no test
waits for real seconds. The last test uses the real reader on real replays (``--replays``)."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Callable

import pytest

from fortniterecap import cache, watcher, worker
from fortniterecap.engine import TRIES, UPDATE_S, Engine
from fortniterecap.recap import build_recap
from fortniterecap.replay_parser import peek_header
from fortniterecap.updates import Update
from tests.replay_files import set_live, write_replay

T0 = 1_797_000_000.0  # an invented wall clock time
WAIT_S = 5.0  # the longest any test waits for the engine's threads
FAST = {"poll_s": 0.01, "tick_s": 0.01, "retry_s": 0.01}

FOX = "b" * 32


def a_match(placement: int = 4, skins: tuple[str, ...] = ("CID_Test_Fox",)) -> dict:
    """A complete match with invented players, as recap.build_recap makes it."""
    rows = [{"t": 100.0 + i, "name": f"Player{i}", "anonymousLabel": None, "skin": skin, "bot": False,
             "epicId": FOX} for i, skin in enumerate(skins)]
    return {"startLocal": None, "lengthS": 600.0, "mode": "Battle Royale", "playlist": "Playlist_NoBuildBR_Solo",
            "islandTitle": None, "ranked": False, "zeroBuild": True, "teamSize": "Solo", "tournament": False,
            "firstPerson": False, "placement": placement, "jumped": True, "gameKills": len(rows), "eliminated": rows,
            "eliminatedBy": []}


class Clock:
    """A wall clock moved by hand."""

    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeReader:
    """Records each read. A replay gives ``matches[name]`` (default ``a_match()``), or an error when its name is in
    ``failing``. A name in ``gates`` waits for that event (or for the engine's cancel) before it answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []
        self.matches: dict[str, dict] = {}
        self.failing: set[str] = set()
        self.gates: dict[str, threading.Event] = {}
        self.started = threading.Event()
        self.lock = threading.Lock()

    def __call__(self, path: Path, *, background: bool, cancel: threading.Event) -> tuple[str, object]:
        with self.lock:
            self.calls.append((path.name, background))
        self.started.set()
        gate = self.gates.get(path.name)
        if gate is not None:
            while not gate.wait(0.01):
                if cancel.is_set():
                    return ("error", "cancelled")
        if path.name in self.failing:
            return ("error", "damaged")
        return ("ok", self.matches.get(path.name, a_match()))

    def names(self) -> list[str]:
        with self.lock:
            return [name for name, _ in self.calls]


class Views:
    """Records what the engine gives the window."""

    def __init__(self) -> None:
        self.views: list[dict] = []
        self.ready = 0
        self.lock = threading.Lock()

    def on_view(self, view: dict) -> None:
        with self.lock:
            self.views.append(view)

    def on_match_ready(self) -> None:
        with self.lock:
            self.ready += 1

    def last(self) -> dict:
        with self.lock:
            return self.views[-1] if self.views else {"left": {"kind": "none"}, "sidebar": []}

    def all(self) -> list[dict]:
        with self.lock:
            return list(self.views)


def wait_for(check: Callable[[], bool], timeout: float = WAIT_S) -> None:
    """Waits until ``check()`` is true; fails the test after ``timeout`` seconds."""
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


def left(views: Views) -> str:
    return views.last()["left"]["kind"]


def items(view: dict) -> dict[str, dict]:
    """The sidebar items of a view by id (day labels and the item of the match being played left out)."""
    return {item["id"]: item for item in view["sidebar"] if "id" in item}


def kinds(views: Views) -> dict[str, str]:
    return {match_id: item["kind"] for match_id, item in items(views.last()).items()}


def put(folder: Path, name: str, *, at: float = T0, live: bool = False, size: int = 8192) -> Path:
    """Writes a replay file with its modified time set to ``at`` (by default the engine's start: a new match)."""
    path = write_replay(folder / name, live=live, size=size)
    os.utime(path, (at, at))
    return path


def entries(data: Path) -> list[Path]:
    return sorted((data / "cache" / "matches").glob("*.json"))


class Rig:
    """A fake Demos folder, a data folder, the fake reader, the recorder and the hand clock for one test."""

    def __init__(self, tmp_path: Path) -> None:
        self.demos = tmp_path / "Demos"
        self.data = tmp_path / "data"
        self.reader = FakeReader()
        self.clock = Clock()
        self.engines: list[Engine] = []

    def engine(self, **options) -> tuple[Engine, Views]:
        views = Views()
        engine = Engine(self.demos, self.data, views.on_view, views.on_match_ready, read=self.reader,
                        clock=self.clock, **{"download_skin": lambda skin: None, **FAST, **options})
        self.engines.append(engine)
        engine.start()
        return engine, views

    def stop(self) -> None:
        for engine in self.engines:
            engine.stop()


@pytest.fixture
def rig(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.demos.mkdir()
    yield rig
    rig.stop()


def started_empty(rig: Rig) -> tuple[Engine, Views]:
    """An engine whose first scan saw an empty folder: every replay from now on is a new one."""
    engine, views = rig.engine()
    wait_for(lambda: left(views) == "start")
    return engine, views


# The keys of a match ---------------------------------------------------------------------------------------------

def test_recap_keys_are_the_cache_table():
    me = "a" * 32
    result = {
        "header": {"startLocal": "2026-01-01T12:00:00", "lengthMs": 600_000},
        "mode": "Battle Royale", "playlist": "Playlist_NoBuildBR_Solo", "owner": {"id": me, "jumped": True},
        "team": {"placement": 2}, "stats": {"elims": 1},
        "elims": [
            {"t": 10.0, "knocked": False, "victim": {"id": FOX, "name": "FoxPlayer", "bot": False},
             "killer": {"id": me, "name": "TestUser", "bot": False}},
            {"t": 20.0, "knocked": False, "victim": {"id": me, "name": "TestUser", "bot": False},
             "killer": {"id": FOX, "name": "FoxPlayer", "bot": False}},
        ],
        "players": [{"id": me, "name": "TestUser", "team": 1}, {"id": FOX, "name": "FoxPlayer", "team": 2}],
    }
    match = build_recap(result)
    assert set(match) == set(cache.MATCH_FIELDS)
    assert match["eliminated"] and match["eliminatedBy"]
    for row in match["eliminated"] + match["eliminatedBy"]:
        assert set(row) == set(cache.ROW_FIELDS)
    assert set(a_match()) == set(cache.MATCH_FIELDS)  # this file's own fake match keeps up too


# Matches that finish while the app runs --------------------------------------------------------------------------

def test_finished_replay_appears_and_opens_by_itself(rig):
    _, views = started_empty(rig)
    put(rig.demos, "one.replay")
    wait_for(lambda: left(views) == "match")
    assert rig.reader.calls == [("one.replay", False)]
    wait_for(lambda: views.ready == 1)  # called right after the view is given
    item = items(views.last())["one.replay"]
    assert item["kind"] == "match" and item["open"] and item["tile"] == "place" and item["place"] == 4
    assert len(entries(rig.data)) == 1


def test_live_replay_plays_then_finishes(rig):
    _, views = started_empty(rig)
    rig.reader.gates["game.replay"] = gate = threading.Event()
    path = put(rig.demos, "game.replay", at=T0 - 5, live=True)
    wait_for(lambda: left(views) == "playing")
    # A live replay is not listed as a replay: the match being played has its own item on top.
    assert views.last()["sidebar"] == [{"kind": "day", "label": "Today"}, {"kind": "playing", "id": "playing"}]

    set_live(path, False)
    os.utime(path, (T0, T0))
    wait_for(lambda: left(views) == "reading")
    assert kinds(views) == {"game.replay": "skeleton"}
    assert [item["kind"] for item in views.last()["sidebar"]] == ["day", "skeleton"]
    gate.set()
    wait_for(lambda: left(views) == "match")
    wait_for(lambda: views.ready == 1)
    assert items(views.last())["game.replay"]["open"]


def left_before_the_bus() -> dict:
    """A match the user left on the warm-up island: never jumped, no place, no stats, nobody in either list."""
    return a_match(skins=()) | {"placement": None, "gameKills": None, "jumped": False, "lengthS": 6.0}


def test_a_match_left_before_the_bus_does_not_open_and_is_not_listed(rig):
    _, views = started_empty(rig)
    put(rig.demos, "older.replay", at=T0 + 1)
    wait_for(lambda: left(views) == "match")
    rig.engines[0].toggle_match("older.replay")
    wait_for(lambda: left(views) == "start")
    rig.reader.matches["left.replay"] = left_before_the_bus()
    put(rig.demos, "left.replay", at=T0 + 2, size=9000)
    wait_for(lambda: len(entries(rig.data)) == 2)  # read and cached, so it is not read again at the next start
    wait_for(lambda: "left.replay" not in items(views.last()))
    assert left(views) == "start"
    assert any(left_view["left"]["kind"] == "reading" for left_view in views.all())
    assert list(items(views.last())) == ["older.replay"]
    assert views.ready == 1, "no sound for a match left before the bus"


def test_read_fails_three_times_and_the_engine_lives(rig):
    _, views = started_empty(rig)
    rig.reader.failing.add("bad.replay")
    put(rig.demos, "bad.replay")
    wait_for(lambda: left(views) == "unreadable")
    assert rig.reader.names() == ["bad.replay"] * TRIES
    item = items(views.last())["bad.replay"]
    assert item["tile"] == "unreadable" and item["name"] == "Unreadable match" and item["kills"] is None
    assert views.ready == 0
    assert entries(rig.data) == []  # an unreadable replay is not cached

    put(rig.demos, "good.replay", size=9000)
    wait_for(lambda: kinds(views).get("good.replay") == "match" and left(views) == "match")
    wait_for(lambda: views.ready == 1)


def test_rename_is_listed_from_the_cache(rig):
    _, views = started_empty(rig)
    put(rig.demos, "old.replay")
    wait_for(lambda: left(views) == "match")
    before = len(views.all())
    os.rename(rig.demos / "old.replay", rig.demos / "new.replay")
    wait_for(lambda: kinds(views) == {"new.replay": "match"})
    time.sleep(0.05)
    assert rig.reader.names() == ["old.replay"]  # no second read
    assert views.ready == 1  # no second sound
    after = views.all()[before:]
    assert after and all(v["left"]["kind"] != "reading" for v in after)
    assert all(item["kind"] != "skeleton" for v in after for item in v["sidebar"])
    assert len(entries(rig.data)) == 1


def test_delete_removes_the_item_and_the_entry(rig):
    _, views = started_empty(rig)
    put(rig.demos, "gone.replay")
    wait_for(lambda: left(views) == "match")
    assert len(entries(rig.data)) == 1
    (rig.demos / "gone.replay").unlink()
    wait_for(lambda: views.last()["sidebar"] == [] and left(views) == "start")
    wait_for(lambda: entries(rig.data) == [])


@pytest.mark.parametrize("result", ["ok", "error"])
def test_replay_deleted_while_it_is_read(rig, result):
    # The game deletes its oldest replays on its own; a read that ends after that must leave nothing behind.
    _, views = started_empty(rig)
    rig.reader.gates["gone.replay"] = gate = threading.Event()
    if result == "error":
        rig.reader.failing.add("gone.replay")
    put(rig.demos, "gone.replay")
    wait_for(lambda: left(views) == "reading")
    (rig.demos / "gone.replay").unlink()
    wait_for(lambda: views.last()["sidebar"] == [] and left(views) == "start")
    gate.set()
    put(rig.demos, "next.replay", size=9000)  # another size: another hash
    wait_for(lambda: left(views) == "match" and kinds(views) == {"next.replay": "match"})
    wait_for(lambda: views.ready == 1)
    assert len(entries(rig.data)) == 1, "only next.replay has an entry; the deleted one left none"
    assert rig.reader.names().count("gone.replay") == 1, "a deleted replay is not tried again"


def test_folder_missing_then_appears(tmp_path):
    rig = Rig(tmp_path)
    try:
        _, views = rig.engine()
        wait_for(lambda: left(views) == "start")
        time.sleep(0.05)  # a few polls of a missing folder
        assert views.last() == {"left": {"kind": "start"}, "sidebar": []}

        rig.demos.mkdir()
        path = put(rig.demos, "first.replay", at=T0 - 5, live=True)
        wait_for(lambda: left(views) == "playing")
        set_live(path, False)
        os.utime(path, (T0, T0))
        wait_for(lambda: left(views) == "match")
        wait_for(lambda: views.ready == 1)
    finally:
        rig.stop()


def test_live_file_that_stops_growing(rig):
    _, views = started_empty(rig)
    put(rig.demos, "crashed.replay", at=T0 - 5, live=True)
    wait_for(lambda: left(views) == "playing")
    rig.clock.now = T0 + 601  # ten minutes without growth: the game crashed or was closed
    wait_for(lambda: left(views) == "start")
    assert views.last()["sidebar"] == []
    assert rig.reader.calls == []


# The first start and the cache -----------------------------------------------------------------------------------

def three_replays(folder: Path) -> list[str]:
    """Three finished replays; returns their names newest first."""
    for name, age in (("a.replay", 300), ("b.replay", 100), ("c.replay", 200)):
        put(folder, name, at=T0 - age, size=8192 + age)
    return ["b.replay", "c.replay", "a.replay"]


def test_first_start_reads_everything_newest_first(rig):
    newest_first = three_replays(rig.demos)
    _, views = rig.engine()
    wait_for(lambda: set(kinds(views).values()) == {"match"} and len(kinds(views)) == 3)
    assert rig.reader.calls == [(name, True) for name in newest_first]
    assert views.ready == 0
    assert all(v["left"]["kind"] == "start" for v in views.all())
    assert len(entries(rig.data)) == 3


def test_second_start_reads_nothing(rig):
    three_replays(rig.demos)
    first, views = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 3 and len(rig.reader.calls) == 3)
    first.stop()

    _, views = rig.engine()
    wait_for(lambda: views.all())
    time.sleep(0.05)
    assert len(rig.reader.calls) == 3
    shown = [v for v in views.all() if v["sidebar"]]
    assert shown and all(kind == "match" for kind in kinds(views).values())
    assert all(item["kind"] != "skeleton" for v in shown for item in v["sidebar"])  # shown at once


def age_entries(data: Path) -> None:
    """Turns every cache entry into one of another cache version with placement 9."""
    for path in entries(data):
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["cacheVersion"] = 0
        saved["match"]["placement"] = 9
        path.write_text(json.dumps(saved), encoding="utf-8")


def test_other_cache_version_is_shown_then_read_again(rig):
    put(rig.demos, "one.replay")
    first, _ = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 1 and len(rig.reader.calls) == 1)
    first.stop()
    age_entries(rig.data)

    rig.reader.gates["one.replay"] = gate = threading.Event()
    rig.reader.matches["one.replay"] = a_match(placement=2)
    _, views = rig.engine()
    wait_for(lambda: items(views.last()).get("one.replay", {}).get("place") == 9)  # the old entry, at once
    gate.set()
    wait_for(lambda: items(views.last())["one.replay"].get("place") == 2)
    assert rig.reader.calls[-1] == ("one.replay", True)
    saved = json.loads(entries(rig.data)[0].read_text(encoding="utf-8"))
    assert saved["cacheVersion"] == cache.CACHE_VERSION and saved["match"]["placement"] == 2
    assert views.ready == 0


def test_failed_read_again_keeps_the_old_entry(rig):
    put(rig.demos, "one.replay")
    first, _ = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 1 and len(rig.reader.calls) == 1)
    first.stop()
    age_entries(rig.data)

    rig.reader.failing.add("one.replay")
    _, views = rig.engine()
    wait_for(lambda: len(rig.reader.calls) == 2)
    time.sleep(0.05)
    item = items(views.last())["one.replay"]
    assert item["kind"] == "match" and item["place"] == 9
    assert json.loads(entries(rig.data)[0].read_text(encoding="utf-8"))["cacheVersion"] == 0


def test_entries_of_replays_gone_before_the_start_are_deleted(rig):
    put(rig.demos, "kept.replay", at=T0 - 60)
    put(rig.demos, "dropped.replay", at=T0 - 120, size=9000)
    first, _ = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 2)
    first.stop()
    (rig.demos / "dropped.replay").unlink()

    _, views = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 1 and kinds(views) == {"kept.replay": "match"})


@pytest.mark.parametrize("cached", [True, False])
def test_old_replay_locked_at_the_first_scan_is_not_a_just_finished_match(rig, monkeypatch, cached):
    """Another program (a backup tool, a scanner) holds an old replay open while the app starts. When it can be
    opened again it is listed from its entry, or read in the background: never "reading", never the sound."""
    put(rig.demos, "old.replay", at=T0 - 3600)
    if cached:
        first, _ = rig.engine()
        wait_for(lambda: len(entries(rig.data)) == 1)
        first.stop()
    reads_before = len(rig.reader.calls)
    refused: list[str] = []

    def peek(path):
        if Path(path).name == "old.replay" and not refused:
            refused.append(Path(path).name)
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return peek_header(path)

    monkeypatch.setattr(watcher, "peek_header", peek)
    _, views = rig.engine()
    wait_for(lambda: kinds(views) == {"old.replay": "match"})
    time.sleep(0.05)
    assert refused == ["old.replay"]
    assert views.ready == 0 and all(v["left"]["kind"] == "start" for v in views.all())
    assert rig.reader.calls[reads_before:] == ([] if cached else [("old.replay", True)])  # each replay read once
    assert len(entries(rig.data)) == 1


def test_replay_whose_hash_failed_once_keeps_its_entry(rig, monkeypatch):
    """A new replay that cannot be opened for a moment when it is first seen is hashed again when it is saved. When
    the game then deletes its oldest replay, the cache keeps the new one's entry, and the next start reads nothing."""
    put(rig.demos, "oldest.replay", at=T0 - 3600, size=9000)
    first, views = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 1 and kinds(views) == {"oldest.replay": "match"})
    real_hash = cache.MatchCache.replay_hash
    refused: list[str] = []

    def hash_once(self, path):
        if path.name == "fresh.replay" and not refused:
            refused.append(path.name)
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return real_hash(self, path)

    monkeypatch.setattr(cache.MatchCache, "replay_hash", hash_once)
    put(rig.demos, "fresh.replay")
    wait_for(lambda: left(views) == "match" and len(entries(rig.data)) == 2)
    (rig.demos / "oldest.replay").unlink()
    wait_for(lambda: kinds(views) == {"fresh.replay": "match"})
    time.sleep(0.1)  # polls enough for the prune
    assert refused == ["fresh.replay"]
    assert [json.loads(path.read_text(encoding="utf-8"))["replay"]["name"] for path in entries(rig.data)] == [
        "fresh.replay"]
    first.stop()

    reads_before = len(rig.reader.calls)
    _, views = rig.engine()
    wait_for(lambda: kinds(views) == {"fresh.replay": "match"})
    time.sleep(0.05)
    assert len(rig.reader.calls) == reads_before


def test_just_finished_match_ends_a_background_read(rig):
    """A background read can take long at idle priority; the match just played must not wait for it. The ended read
    goes back to the queue, right after the just-finished match, and is not shown as unreadable."""
    newest_first = three_replays(rig.demos)
    rig.reader.gates[newest_first[0]] = gate = threading.Event()  # never opened before the cancel
    _, views = rig.engine()
    wait_for(lambda: rig.reader.names() == newest_first[:1])  # the first background read is running
    put(rig.demos, "fresh.replay", at=T0)
    wait_for(lambda: left(views) == "match" and items(views.last())["fresh.replay"]["open"])
    wait_for(lambda: views.ready == 1)
    assert rig.reader.calls[:2] == [(newest_first[0], True), ("fresh.replay", False)]
    assert kinds(views)[newest_first[0]] == "skeleton"  # ended, waiting in the queue, not unreadable
    gate.set()
    wait_for(lambda: len(rig.reader.calls) == 5)
    assert rig.reader.names() == [newest_first[0], "fresh.replay", *newest_first]
    wait_for(lambda: set(kinds(views).values()) == {"match"})
    assert len(entries(rig.data)) == 4
    assert views.ready == 1


def test_just_finished_match_does_not_end_another_just_finished_read(rig):
    _, views = started_empty(rig)
    rig.reader.gates["first.replay"] = gate = threading.Event()
    put(rig.demos, "first.replay")
    wait_for(lambda: rig.reader.names() == ["first.replay"])
    put(rig.demos, "second.replay", size=9000)  # another size: another hash, so not a renamed copy of the first
    time.sleep(0.05)
    assert rig.reader.names() == ["first.replay"]  # still reading the first one
    gate.set()
    wait_for(lambda: len(rig.reader.calls) == 2)
    assert rig.reader.calls == [("first.replay", False), ("second.replay", False)]
    wait_for(lambda: views.ready == 2)


# A folder that cannot be listed, or is gone --------------------------------------------------------------------

def test_failed_listing_changes_nothing(rig, monkeypatch):
    """A folder that is there but cannot be listed for a moment: the replays stay, the cache stays, nothing is
    read again and no match counts as just finished."""
    newest_first = three_replays(rig.demos)
    _, views = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 3 and set(kinds(views).values()) == {"match"})
    shown = views.last()
    real_scandir = os.scandir

    def broken(path):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(os, "scandir", broken)
    time.sleep(0.1)  # about ten polls that fail
    monkeypatch.setattr(os, "scandir", real_scandir)
    time.sleep(0.05)
    assert views.last() == shown
    assert len(entries(rig.data)) == 3
    assert rig.reader.names() == newest_first
    assert views.ready == 0 and all(v["left"]["kind"] == "start" for v in views.all())


def test_folder_gone_for_a_while_keeps_the_cache(rig):
    """A missing folder shows "start" and keeps the cache. When it comes back, its replays are listed from the cache,
    and an old unreadable replay (never cached) is read in the background, not taken for a just-finished match."""
    newest_first = three_replays(rig.demos)
    rig.reader.failing.add("a.replay")
    _, views = rig.engine()
    wait_for(lambda: len(entries(rig.data)) == 2 and kinds(views).get("a.replay") == "match"
             and len(kinds(views)) == 3 and len(rig.reader.calls) == 3)
    hidden = rig.demos.with_name("Demos-away")
    rig.demos.rename(hidden)
    wait_for(lambda: views.last() == {"left": {"kind": "start"}, "sidebar": []})
    time.sleep(0.05)
    assert len(entries(rig.data)) == 2

    hidden.rename(rig.demos)
    wait_for(lambda: len(kinds(views)) == 3 and len(rig.reader.calls) == 4)
    time.sleep(0.05)
    assert rig.reader.calls[-1] == ("a.replay", True)  # one background try, no "reading", no sound
    assert rig.reader.names() == [*newest_first, "a.replay"]
    assert views.ready == 0 and all(v["left"]["kind"] == "start" for v in views.all())
    assert len(entries(rig.data)) == 2


# Skin pictures ---------------------------------------------------------------------------------------------------

def test_skin_urls_appear_when_a_picture_is_cached(rig):
    skins = rig.data / "cache" / "skins"
    skins.mkdir(parents=True)
    (skins / "cid_test_saved.png").write_bytes(b"\x89PNG\r\n\x1a\nsaved")
    asked: list[str] = []
    release = threading.Event()

    def download(skin: str) -> Path | None:
        asked.append(skin)
        if skin == "cid_test_missing" or not release.wait(WAIT_S):
            return None
        path = skins / f"{skin}.png"
        path.write_bytes(b"\x89PNG\r\n\x1a\nnew")
        return path

    rig.reader.matches["one.replay"] = a_match(skins=("CID_Test_Saved", "CID_Test_New", "CID_Test_Missing"))
    engine, views = rig.engine(download_skin=download)
    wait_for(lambda: left(views) == "start")
    put(rig.demos, "one.replay")
    wait_for(lambda: left(views) == "match")

    def urls() -> dict[str, str | None]:
        return {row["skin"]: row["skinUrl"] for row in views.last()["left"]["eliminated"]}

    assert urls()["cid_test_saved"] == (skins / "cid_test_saved.png").as_uri()
    assert urls()["cid_test_new"] is None
    release.set()
    wait_for(lambda: urls()["cid_test_new"] is not None)
    assert urls()["cid_test_new"] == (skins / "cid_test_new.png").as_uri()
    assert urls()["cid_test_missing"] is None

    engine.toggle_match("one.replay")  # close and open again: no id is asked twice
    wait_for(lambda: left(views) == "start")
    engine.toggle_match("one.replay")
    wait_for(lambda: left(views) == "match")
    time.sleep(0.05)
    assert sorted(asked) == ["cid_test_missing", "cid_test_new"]


def test_view_is_given_only_when_it_changed(rig):
    _, views = started_empty(rig)
    time.sleep(0.1)  # about ten ticks of an unchanged view
    assert len(views.all()) == 1


# The update check ------------------------------------------------------------------------------------------------

NEWER = Update("v9.9.9", "https://github.com/Phonksly/FortniteRecap/releases/tag/v9.9.9")


class FakeChecker:
    """Stands in for updates.check: records the wall clock of each call and answers ``answer`` (or raises it)."""

    def __init__(self, clock: Clock, answer: object = NEWER) -> None:
        self.clock = clock
        self.answer = answer
        self.calls: list[float] = []
        self.found: list[Update] = []
        self.gate = threading.Event()
        self.gate.set()

    def __call__(self) -> Update | None:
        self.calls.append(self.clock.now)
        self.gate.wait(WAIT_S)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def test_update_check_at_the_start_and_every_24_hours(rig):
    assert UPDATE_S == 24 * 3600
    checker = FakeChecker(rig.clock)
    engine, views = rig.engine(check_update=checker, on_update=checker.found.append)
    wait_for(lambda: checker.found == [NEWER])
    assert checker.calls == [T0]
    rig.clock.now = T0 + UPDATE_S - 1
    time.sleep(0.2)  # about 20 ticks
    assert checker.calls == [T0], "not before 24 hours"
    rig.clock.now = T0 + UPDATE_S
    wait_for(lambda: len(checker.calls) == 2)
    assert checker.found == [NEWER, NEWER]
    rig.clock.now = T0 + 3 * UPDATE_S + 5  # the PC slept through two intervals: one check, not two
    wait_for(lambda: len(checker.calls) == 3)
    time.sleep(0.2)
    assert checker.calls == [T0, T0 + UPDATE_S, T0 + 3 * UPDATE_S + 5]


def test_a_clock_set_back_starts_the_interval_again(rig):
    checker = FakeChecker(rig.clock)
    rig.engine(check_update=checker, on_update=checker.found.append)
    wait_for(lambda: len(checker.calls) == 1)
    rig.clock.now = T0 - 2 * UPDATE_S  # set back by two days: without this rule the next check would be 3 days off
    wait_for(lambda: len(checker.calls) == 2)
    rig.clock.now = T0 - UPDATE_S - 1
    time.sleep(0.2)
    assert len(checker.calls) == 2
    rig.clock.now = T0 - UPDATE_S
    wait_for(lambda: len(checker.calls) == 3)


@pytest.mark.parametrize("answer", [None, RuntimeError("checker bug")], ids=["no-update", "raises"])
def test_no_update_or_a_failed_check_tells_nothing_and_asks_again_later(rig, answer):
    checker = FakeChecker(rig.clock, answer)
    engine, views = rig.engine(check_update=checker, on_update=checker.found.append)
    wait_for(lambda: len(checker.calls) == 1)
    rig.clock.now = T0 + UPDATE_S
    wait_for(lambda: len(checker.calls) == 2)
    assert checker.found == []
    assert all(thread.is_alive() for thread in engine._threads), "the engine lives on"


def test_a_slow_check_holds_up_neither_the_first_view_nor_the_reads(rig):
    checker = FakeChecker(rig.clock)
    checker.gate.clear()  # the network does not answer
    put(rig.demos, "UnsavedReplay-2026.01.01-10.00.00.replay", at=T0 - 100)
    engine, views = rig.engine(check_update=checker, on_update=checker.found.append)
    wait_for(lambda: kinds(views) == {"UnsavedReplay-2026.01.01-10.00.00.replay": "match"})
    assert checker.calls == [T0] and checker.found == []
    assert views.all()[0]["left"]["kind"] == "start", "the update check changes nothing in the view"
    checker.gate.set()
    wait_for(lambda: checker.found == [NEWER])


def test_without_a_checker_nothing_is_asked(rig):
    engine, views = rig.engine()
    wait_for(lambda: left(views) == "start")
    assert [thread.name for thread in engine._threads] == ["engine-tick", "engine-reader", "engine-skins"]


def test_stop_ends_the_update_thread(rig):
    checker = FakeChecker(rig.clock)
    engine, views = rig.engine(check_update=checker, on_update=checker.found.append)
    wait_for(lambda: checker.found == [NEWER])
    began = time.monotonic()
    engine.stop()
    assert time.monotonic() - began < 1.0
    assert not any(thread.is_alive() for thread in engine._threads)
    assert len(checker.calls) == 1


# Stopping --------------------------------------------------------------------------------------------------------

def test_stop_while_a_read_runs_returns_quickly(rig):
    rig.reader.gates["slow.replay"] = threading.Event()  # never set: only the cancel ends this read
    put(rig.demos, "slow.replay")
    engine, _ = rig.engine()
    assert rig.reader.started.wait(WAIT_S)
    began = time.monotonic()
    engine.stop()
    assert time.monotonic() - began < 1.0
    assert not any(thread.is_alive() for thread in engine._threads)
    assert entries(rig.data) == []


# The real reader -------------------------------------------------------------------------------------------------

def test_real_reader_on_real_replays(replays_dir: Path, tmp_path: Path):
    demos = tmp_path / "Demos"
    demos.mkdir()
    for path in sorted(replays_dir.glob("*.replay"))[:3]:
        shutil.copy2(path, demos / path.name)
    count = len(list(demos.glob("*.replay")))
    views = Views()
    engine = Engine(demos, tmp_path / "data", views.on_view, views.on_match_ready, poll_s=0.1, tick_s=0.1)
    engine.start()
    try:
        wait_for(lambda: len(items(views.last())) == count
                 and all(i["kind"] == "match" for i in items(views.last()).values()), timeout=120)
        assert len(entries(tmp_path / "data")) == count
        assert views.ready == 0
    finally:
        engine.stop()

    # With the entries deleted, a second engine reads again; stop() ends the reader process in the middle of a read.
    started = threading.Event()

    def read(path: Path, **options) -> tuple[str, object]:
        started.set()
        return worker.read_replay(path, **options)

    for path in entries(tmp_path / "data"):
        path.unlink()
    engine = Engine(demos, tmp_path / "data", views.on_view, views.on_match_ready, read=read, poll_s=0.1,
                    tick_s=0.1)
    engine.start()
    assert started.wait(30)
    time.sleep(0.5)  # the reader process is running
    began = time.monotonic()
    engine.stop()
    assert time.monotonic() - began < 3.0
