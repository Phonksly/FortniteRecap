"""Watch Fortnite's replay folder: which replays are finished, and whether a match is being played now.

The engine calls `Watcher.poll` every 2 seconds. A poll lists the folder and reads only the header of a replay
(`peek_header`, the first 4 KB) to learn whether the game is still recording it. A replay seen finished is
remembered by its name, size and modified time and is not read again while those stay the same. A replay that is
still being recorded is never read past its header. Files are opened read-only and closed at once.

There are no threads here and the clock is a parameter, so the tests can move time by hand.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

from fortniterecap.replay_parser import peek_header

STALE_AFTER_S = 600.0  # a live replay that has not grown for 10 minutes: the game crashed or was closed
_HEADER_BYTES = 4096  # what peek_header reads; a shorter file may still be getting its header
_REPLAY_MAGIC = (0x1CA2E27F).to_bytes(4, "little")


class Replay(NamedTuple):
    """A finished replay file in the folder."""

    name: str
    path: Path
    size: int
    mtime: float


class Poll(NamedTuple):
    """The result of one poll: every finished replay, newest first, whether a match is being played, whether the
    folder is there (False: Fortnite has not made it yet, or it was removed), and whether a replay could not be
    opened (``locked``: held by the game or by another program, so a finished one may be missing from the list)."""

    replays: list[Replay]
    playing: bool
    folder_found: bool = True
    locked: bool = False


_MISSING = Poll([], False, folder_found=False)


class Watcher:
    """Polls one Demos folder. Keeps what it learned between polls so finished replays are read only once."""

    def __init__(self, demos_dir: Path) -> None:
        self.demos_dir = demos_dir
        self._finished: dict[tuple[str, int, float], Replay] = {}  # (name, size, mtime) in the listing -> replay
        self._growth: dict[str, tuple[int, float]] = {}  # live replay name -> (size, time it last grew)
        # A replay whose header cannot be read -> (size, modified time, time either last changed)
        self._unsure: dict[str, tuple[int, float, float]] = {}
        self._last = _MISSING  # the last poll whose listing worked

    def poll(self, now: float) -> Poll:
        """List the folder once. `now` is the wall clock in seconds since the epoch (as `time.time()`).

        Never raises. A missing folder gives no replays and `folder_found` False. A folder that is there but could
        not be listed this time gives the last good result again, so a moment of trouble never looks like an empty
        folder. A file that disappears, is held locked (then `locked` is True), is still getting its header, or has
        a header that cannot be read and changed in the last STALE_AFTER_S is left out of this poll and looked at
        again in the next one.
        """
        try:
            listing = self._list()
        except OSError:
            return self._last
        if listing is None:
            self._finished, self._growth, self._unsure = {}, {}, {}
            self._last = _MISSING
            return self._last
        finished: dict[tuple[str, int, float], Replay] = {}
        live: dict[str, tuple[int, float]] = {}
        unsure: dict[str, tuple[int, float, float]] = {}
        locked = False
        for name, size, mtime in listing:
            key = (name, size, mtime)
            known = self._finished.get(key)
            if known is not None:
                finished[key] = known
                continue
            path = self.demos_dir / name
            try:
                # The listing can show an old size and time for a file the game still writes: ask the file itself.
                st = os.stat(path)
                size, mtime = st.st_size, st.st_mtime
            except FileNotFoundError:
                continue
            except OSError:
                pass
            state = _header_state(path, size)
            if state == "unsure":
                unsure[name] = (size, mtime, self._last_change(name, size, mtime, now))
                if now - unsure[name][2] >= STALE_AFTER_S:
                    state = "finished"
            if state == "finished":
                finished[key] = Replay(name, path, size, mtime)
            elif state in ("live", "locked"):
                live[name] = (size, mtime)
                locked = locked or state == "locked"
        self._finished, self._unsure = finished, unsure
        self._growth = {name: self._grown(name, size, mtime, now) for name, (size, mtime) in live.items()}

        replays = sorted(finished.values(), key=lambda r: (r.mtime, r.name), reverse=True)
        playing = False
        if live:
            name, (_, mtime) = max(live.items(), key=lambda item: (item[1][1], item[0]))
            if not replays or mtime >= replays[0].mtime:
                playing = now - self._growth[name][1] < STALE_AFTER_S
        self._last = Poll(replays, playing, locked=locked)
        return self._last

    def _list(self) -> list[tuple[str, int, float]] | None:
        """Every `*.replay` file in the folder as (name, size, modified time) from the directory listing; None when
        the folder is not there. Raises OSError when the folder is there but the listing failed."""
        found = []
        try:
            with os.scandir(self.demos_dir) as entries:
                for entry in entries:
                    if not entry.name.lower().endswith(".replay"):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                    except OSError:
                        continue  # deleted while the folder was listed
                    found.append((entry.name, st.st_size, st.st_mtime))
        except (FileNotFoundError, NotADirectoryError):
            if not os.path.isdir(self.demos_dir):
                return None
            raise
        return found

    def _grown(self, name: str, size: int, mtime: float, now: float) -> tuple[int, float]:
        """(size, time the file last grew) for a live replay. First seen: its modified time is the last growth."""
        last = mtime
        before = self._growth.get(name)
        if before is not None:
            last = max(last, before[1] if before[0] == size else now)
        return size, last

    def _last_change(self, name: str, size: int, mtime: float, now: float) -> float:
        """The time an unsure replay last changed its size or modified time. First seen: its modified time."""
        before = self._unsure.get(name)
        if before is None:
            return mtime
        return before[2] if before[:2] == (size, mtime) else max(mtime, now)


def _header_state(path: Path, size: int) -> str | None:
    """"finished", "live" (still recorded, or not ready to judge yet), "locked" (it cannot be opened now; it counts as
    live), "unsure" (a header that cannot be read) or None (the file is gone).

    A short file that starts like a replay is still getting its header and counts as live; one that does not is no
    replay and counts as finished, so the reader tries it and the app shows it as unreadable. A longer file whose
    header cannot be read may be a damaged replay or one the game still records in a header layout this app does
    not know: the poll lists it as finished only once it has not changed for STALE_AFTER_S, so it is never hashed or
    read during a match.
    """
    try:
        return "live" if peek_header(path)["isLive"] else "finished"
    except FileNotFoundError:
        return None
    except OSError:
        return "locked"  # held by the game while it writes the file, or by another program for a moment
    except Exception:  # a damaged header can fail in many ways inside the parser
        if size >= _HEADER_BYTES:
            return "unsure"
        return "live" if _starts_like_replay(path) else "finished"


def _starts_like_replay(path: Path) -> bool:
    """True when the file is too short to tell or begins with the replay magic number."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return True
    return len(head) < 4 or head == _REPLAY_MAGIC
