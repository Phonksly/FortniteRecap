"""The folder watcher against a fake Demos folder, with a clock moved by hand."""

from __future__ import annotations

import builtins
import os
from pathlib import Path

import pytest

from fortniterecap import watcher
from fortniterecap.replay_parser import peek_header
from fortniterecap.watcher import STALE_AFTER_S, Watcher
from tests.replay_files import live_flag_offset, replay_header, set_live, write_replay

T0 = 1_797_000_000.0  # an invented wall clock time


def put(folder: Path, name: str, *, live: bool = False, at: float = T0, size: int = 8192) -> Path:
    """Write a replay with its modified time set to `at`."""
    path = write_replay(folder / name, live=live, size=size)
    os.utime(path, (at, at))
    return path


def grow(path: Path, at: float, extra: int = 4096) -> None:
    """Append bytes, as the game does while it records, and set the modified time."""
    with open(path, "ab") as f:
        f.write(bytes(extra))
    os.utime(path, (at, at))


def names(poll: watcher.Poll) -> list[str]:
    return [r.name for r in poll.replays]


@pytest.fixture
def demos(tmp_path: Path) -> Path:
    folder = tmp_path / "Demos"
    folder.mkdir()
    return folder


@pytest.fixture
def peeks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Counts the header reads the watcher makes."""
    calls: list[Path] = []

    def counting(path):
        calls.append(Path(path))
        return peek_header(path)

    monkeypatch.setattr(watcher, "peek_header", counting)
    return calls


def test_helper_files_have_the_header_peek_header_expects(tmp_path: Path) -> None:
    path = write_replay(tmp_path / "a.replay", live=True, length_ms=1234, size=100)
    head = peek_header(path)
    assert head["isLive"] is True and head["lengthMs"] == 1234
    set_live(path, False)
    assert peek_header(path)["isLive"] is False
    assert path.stat().st_size == 100
    assert live_flag_offset(replay_header(live=False, length_ms=1)) == 8 + 4 + 12 + 4 + len("Test Replay") + 1


def test_empty_folder(demos: Path) -> None:
    assert Watcher(demos).poll(T0) == watcher.Poll([], False)


def test_finished_replay_appears(demos: Path) -> None:
    w = Watcher(demos)
    assert w.poll(T0).replays == []
    path = put(demos, "a.replay", size=10_000)
    poll = w.poll(T0 + 2)
    assert poll.playing is False
    assert poll.replays == [watcher.Replay("a.replay", path, 10_000, T0)]


def test_newest_first(demos: Path) -> None:
    put(demos, "old.replay", at=T0 - 100)
    put(demos, "new.replay", at=T0)
    put(demos, "mid.replay", at=T0 - 50)
    assert names(Watcher(demos).poll(T0)) == ["new.replay", "mid.replay", "old.replay"]


def test_live_replay_appears_then_finishes(demos: Path, peeks: list[Path]) -> None:
    put(demos, "old.replay", at=T0 - 3600)
    w = Watcher(demos)
    assert w.poll(T0).playing is False
    live = put(demos, "match.replay", live=True, at=T0 + 2)
    poll = w.poll(T0 + 2)
    assert poll.playing is True
    assert names(poll) == ["old.replay"]  # a live replay is never listed
    grow(live, T0 + 4)
    assert w.poll(T0 + 4).playing is True
    set_live(live, False)
    os.utime(live, (T0 + 6, T0 + 6))
    poll = w.poll(T0 + 6)
    assert poll.playing is False
    assert names(poll) == ["match.replay", "old.replay"]
    reads = len(peeks)
    w.poll(T0 + 8)
    assert len(peeks) == reads


def test_live_replay_is_only_read_up_to_its_header(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(demos, "match.replay", live=True, size=50_000)
    reads: list[int] = []
    real_open = builtins.open

    class Recording:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()

        def read(self, n: int = -1) -> bytes:
            reads.append(n)
            return self.f.read(n)

    def spy_open(file, mode="r", *args, **kwargs):
        assert "w" not in mode and "a" not in mode and "+" not in mode
        return Recording(real_open(file, mode, *args, **kwargs))

    monkeypatch.setattr(builtins, "open", spy_open)
    assert Watcher(demos).poll(T0).playing is True
    assert reads and all(0 < n <= 4096 for n in reads)


def test_rename(demos: Path) -> None:
    path = put(demos, "a.replay")
    w = Watcher(demos)
    assert names(w.poll(T0)) == ["a.replay"]
    path.rename(demos / "b.replay")
    assert names(w.poll(T0 + 2)) == ["b.replay"]


def test_delete(demos: Path) -> None:
    put(demos, "a.replay", at=T0 - 10)
    path = put(demos, "b.replay")
    w = Watcher(demos)
    assert names(w.poll(T0)) == ["b.replay", "a.replay"]
    path.unlink()
    assert names(w.poll(T0 + 2)) == ["a.replay"]


def test_damaged_header_is_listed_as_finished(demos: Path, peeks: list[Path]) -> None:
    (demos / "junk.replay").write_bytes(b"this is not a replay at all")
    zeros = demos / "zeros.replay"
    zeros.write_bytes(bytes(10_000))
    os.utime(zeros, (T0 - STALE_AFTER_S, T0 - STALE_AFTER_S))  # unchanged for 10 minutes
    w = Watcher(demos)
    assert sorted(names(w.poll(T0))) == ["junk.replay", "zeros.replay"]
    reads = len(peeks)
    w.poll(T0 + 2)
    assert len(peeks) == reads  # judged once, like any finished replay


def test_unreadable_header_that_still_changes_is_not_listed(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A replay the game records in a header layout this app does not know looks damaged: it is not listed (so it is
    not hashed or read) until its size and time have not changed for STALE_AFTER_S. It is no match in progress."""
    path = demos / "new_layout.replay"
    path.write_bytes(bytes(10_000))
    os.utime(path, (T0, T0))
    w = Watcher(demos)
    assert w.poll(T0) == watcher.Poll([], False)
    grow(path, T0)  # the size changes, the modified time does not
    assert w.poll(T0 + STALE_AFTER_S) == watcher.Poll([], False)
    os.utime(path, (T0 + STALE_AFTER_S + 2, T0 + STALE_AFTER_S + 2))  # the time changes, the size does not
    assert w.poll(T0 + STALE_AFTER_S + 2) == watcher.Poll([], False)
    assert w.poll(2 * STALE_AFTER_S + T0 + 1) == watcher.Poll([], False)
    assert names(w.poll(2 * STALE_AFTER_S + T0 + 2)) == ["new_layout.replay"]
    reads: list[str] = []
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda file, *a, **k: reads.append(str(file)) or real_open(file, *a, **k))
    assert names(w.poll(2 * STALE_AFTER_S + T0 + 4)) == ["new_layout.replay"]
    assert reads == []  # listed once: not read again


def test_header_still_being_written(demos: Path) -> None:
    """At the start of a match the file can exist before its header is complete: not listed, a match is on."""
    (demos / "match.replay").write_bytes(b"")
    w = Watcher(demos)
    assert w.poll(T0) == watcher.Poll([], True)
    (demos / "match.replay").write_bytes(replay_header(live=True, length_ms=0)[:20])
    assert w.poll(T0 + 2) == watcher.Poll([], True)


def test_folder_missing_then_appears(tmp_path: Path) -> None:
    folder = tmp_path / "Demos"
    w = Watcher(folder)
    assert w.poll(T0) == watcher.Poll([], False, folder_found=False)
    folder.mkdir()
    assert w.poll(T0 + 1) == watcher.Poll([], False, folder_found=True)  # there, and empty
    put(folder, "a.replay")
    assert names(w.poll(T0 + 2)) == ["a.replay"]
    for path in folder.iterdir():
        path.unlink()
    folder.rmdir()
    assert w.poll(T0 + 4) == watcher.Poll([], False, folder_found=False)


def test_folder_that_is_a_file(tmp_path: Path) -> None:
    (tmp_path / "Demos").write_text("not a folder")
    assert Watcher(tmp_path / "Demos").poll(T0) == watcher.Poll([], False, folder_found=False)


def test_live_replay_that_stops_growing(demos: Path) -> None:
    live = put(demos, "match.replay", live=True)
    w = Watcher(demos)
    assert w.poll(T0).playing is True
    assert w.poll(T0 + STALE_AFTER_S - 1).playing is True
    poll = w.poll(T0 + STALE_AFTER_S)
    assert poll == watcher.Poll([], False)  # not playing and not listed
    grow(live, T0)  # the size changes, the modified time does not
    assert w.poll(T0 + STALE_AFTER_S + 60).playing is True
    assert w.poll(T0 + 2 * STALE_AFTER_S + 59).playing is True
    assert w.poll(T0 + 2 * STALE_AFTER_S + 60).playing is False


def test_old_live_replay_at_start_is_not_playing(demos: Path) -> None:
    """A replay left live by a crash long ago does not show a match in progress when the app starts."""
    put(demos, "crashed.replay", live=True, at=T0 - 2 * STALE_AFTER_S)
    assert Watcher(demos).poll(T0) == watcher.Poll([], False)


def test_live_replay_that_is_not_the_newest(demos: Path) -> None:
    put(demos, "crashed.replay", live=True, at=T0 - 60)
    put(demos, "done.replay", at=T0)
    poll = Watcher(demos).poll(T0)
    assert names(poll) == ["done.replay"] and poll.playing is False


def test_locked_file(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(demos, "old.replay", at=T0 - 60)
    put(demos, "match.replay", live=True)
    real_open = builtins.open

    def locked_open(file, *args, **kwargs):
        if Path(file).name == "match.replay":
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", locked_open)
    w = Watcher(demos)
    poll = w.poll(T0)
    assert names(poll) == ["old.replay"] and poll.playing is True and poll.locked is True
    monkeypatch.setattr(builtins, "open", real_open)
    poll = w.poll(T0 + 2)
    assert poll.playing is True and poll.locked is False


def test_file_disappears_during_the_poll(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(demos, "a.replay", at=T0 - 60)
    put(demos, "gone.replay")
    real_stat = os.stat

    def vanishing_stat(path, *args, **kwargs):
        if Path(path).name == "gone.replay":
            raise FileNotFoundError(2, "gone")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", vanishing_stat)
    assert names(Watcher(demos).poll(T0)) == ["a.replay"]


def test_file_disappears_between_stat_and_read(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(demos, "a.replay", at=T0 - 60)
    put(demos, "gone.replay")

    def missing(path):
        if Path(path).name == "gone.replay":
            raise FileNotFoundError(2, "gone")
        return peek_header(path)

    monkeypatch.setattr(watcher, "peek_header", missing)
    poll = Watcher(demos).poll(T0)
    assert names(poll) == ["a.replay"] and poll.playing is False


def broken_scandir(path):
    raise PermissionError(5, "Access is denied")


def test_listing_fails_keeps_the_last_good_result(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder that is there but cannot be listed for a moment must not look empty (the app would forget every
    replay and read them all again)."""
    put(demos, "a.replay", at=T0 - 60)
    put(demos, "match.replay", live=True)
    w = Watcher(demos)
    good = w.poll(T0)
    assert names(good) == ["a.replay"] and good.playing is True and good.folder_found is True
    real_scandir = os.scandir
    monkeypatch.setattr(os, "scandir", broken_scandir)
    assert w.poll(T0 + 2) == good
    assert w.poll(T0 + 4) == good
    monkeypatch.setattr(os, "scandir", real_scandir)
    assert w.poll(T0 + 6) == good


def test_listing_fails_in_the_middle(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(demos, "a.replay", at=T0 - 60)
    put(demos, "b.replay", at=T0 - 30)
    w = Watcher(demos)
    good = w.poll(T0)
    real_scandir = os.scandir

    class Breaks:
        """A listing that gives one entry, then fails."""

        def __init__(self, path):
            self.inner = real_scandir(path)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.inner.close()

        def __iter__(self):
            yield next(iter(self.inner))
            raise OSError(59, "An unexpected network error occurred")

    monkeypatch.setattr(os, "scandir", Breaks)
    assert w.poll(T0 + 2) == good


def test_listing_fails_before_any_good_poll(demos: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no good result yet, the poll says what it says for a missing folder: nothing listed, nothing known."""
    monkeypatch.setattr(os, "scandir", broken_scandir)
    assert Watcher(demos).poll(T0) == watcher.Poll([], False, folder_found=False)


def test_finished_replay_is_read_once(demos: Path, peeks: list[Path]) -> None:
    for i in range(5):
        put(demos, f"m{i}.replay", at=T0 - i)
    w = Watcher(demos)
    for step in range(10):
        assert len(w.poll(T0 + 2 * step).replays) == 5
    assert len(peeks) == 5
    grow(demos / "m0.replay", T0 + 30)  # a changed size and time: read again
    w.poll(T0 + 30)
    assert len(peeks) == 6


def test_other_files_are_ignored(demos: Path, peeks: list[Path]) -> None:
    put(demos, "a.replay")
    put(demos, "UPPER.REPLAY", at=T0 - 1)
    (demos / "notes.txt").write_text("hello")
    (demos / "a.replay.tmp").write_bytes(replay_header(live=True, length_ms=0))
    (demos / "folder.replay").mkdir()
    poll = Watcher(demos).poll(T0)
    assert names(poll) == ["a.replay", "UPPER.REPLAY"] and poll.playing is False
    assert sorted(p.name for p in peeks) == ["UPPER.REPLAY", "a.replay"]
