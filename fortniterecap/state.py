"""
What the window shows, as a pure state machine: the engine reports what happened (the folder's replays, a read
that started, ended or failed, a click) and asks for the view, plain JSON data that the page only draws. No clock,
no files, no threads, so every transition can be tested on its own.

The left side, first rule that applies: an open item (its player list, or "unreadable"); else a replay being read
("reading"); else a match being played ("playing"); else "start". Events about a replay that is not in the folder
(as the last set_folder gave it) are ignored: the folder is the truth.

The sidebar lists the replays newest first under day labels. While a match is being played, its own item comes
first, under today's label; a click on it closes the open match, so the left side shows "playing" (or "reading" while
a just-finished match is read). A match the user left before the battle bus (``recap.left_before_the_bus``) is not
listed and never opens.
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from . import labels, recap, skins

# The id of the sidebar item of the match being played. Replay ids are file names that end in ".replay".
PLAYING_ID = "playing"


def view_row(row: dict) -> dict:
    """A player row of a match as the page draws it. ``skin`` is the lower-case id, or None when the replay has
    none or it is not a plain id; ``skinUrl`` is always None here (the engine fills it in once the picture is
    saved)."""
    skin = row.get("skin")
    return {
        "name": row.get("name"),
        "anonymousLabel": row.get("anonymousLabel"),
        "bot": bool(row.get("bot")),
        "epicId": row.get("epicId"),
        "skin": skin.lower() if skins.valid_id(skin) else None,
        "skinUrl": None,
    }


def _tile(match: dict) -> tuple[str, Optional[int]]:
    """The tile of a match's sidebar item and the place in it."""
    if match.get("mode") == "Creative":
        return "creative", None
    place = match.get("placement")
    if place is None:
        return "none", None
    return ("win" if place == 1 else "place"), place


class _Item:
    """One replay of the folder: a skeleton until its match is read, then a match or unreadable. The parts of its
    sidebar item that do not depend on the clock are made once, when the data changes."""

    __slots__ = ("mtime", "match", "failed", "when", "fixed", "rows", "hidden")

    def __init__(self, mtime: float) -> None:
        self.mtime = mtime
        self.match: Optional[dict] = None
        self.failed = False
        self._refresh()

    def set_mtime(self, mtime: float) -> None:
        if mtime != self.mtime:
            self.mtime = mtime
            self._refresh()

    def set_match(self, match: Optional[dict], failed: bool) -> None:
        self.match, self.failed = match, failed
        self._refresh()

    def _refresh(self) -> None:
        """Remake the item's time and the texts and rows that only change with its data."""
        match = self.match
        self.hidden = match is not None and recap.left_before_the_bus(match)
        end = labels.match_end(match) if match is not None else None
        self.when: datetime = end if end is not None else labels.file_time(self.mtime)
        if match is not None:
            tile, place = _tile(match)
            self.fixed = {"tile": tile, "place": place, "name": labels.match_name(match),
                          "kills": labels.match_kills(match)}
            self.rows = ([view_row(r) for r in match.get("eliminatedBy") or ()],
                         [view_row(r) for r in match.get("eliminated") or ()])
        else:
            self.fixed = {"tile": "unreadable", "place": None, "name": "Unreadable match", "kills": None}
            self.rows = ([], [])


class State:
    """The state of the window's two sides. The engine calls the events and ``view``."""

    def __init__(self) -> None:
        self._items: dict[str, _Item] = {}
        self._order: Optional[list[str]] = None  # ids newest first; None after a change
        self._playing = False
        self._open: Optional[str] = None
        self._reading: Optional[str] = None

    def set_folder(self, replays: Iterable[tuple[str, float]], playing: bool) -> None:
        """The folder as it is now: every finished replay as (id, modified time), and whether a match is being
        played. New ids become skeletons; gone ids are dropped (an open one closes, one being read stops). A match
        that starts closes the open match."""
        seen = dict(replays)
        for gone in self._items.keys() - seen.keys():
            del self._items[gone]
        for match_id, mtime in seen.items():
            item = self._items.get(match_id)
            if item is None:
                self._items[match_id] = _Item(mtime)
            else:
                item.set_mtime(mtime)
        self._order = None
        if self._open not in self._items or (playing and not self._playing):
            self._open = None
        if self._reading not in self._items:
            self._reading = None
        self._playing = playing

    def reading(self, match_id: str) -> None:
        """A just-finished match is being read: the open match closes and the left side shows "reading"."""
        if match_id in self._items:
            self._reading = match_id
            self._open = None

    def match_read(self, match_id: str, match: dict) -> None:
        """The replay's match is read. The match being read opens by itself, unless the user left it before the bus
        (then it is not listed, and the left side goes back to "start" or "playing"); any other item only gets its
        data (also when it was read again: an open item stays open)."""
        item = self._items.get(match_id)
        if item is None:
            return
        item.set_match(match, failed=False)
        self._finish_read(match_id)

    def match_failed(self, match_id: str) -> None:
        """The replay cannot be read: its item is unreadable, and it opens when it was the one being read."""
        item = self._items.get(match_id)
        if item is None:
            return
        item.set_match(None, failed=True)
        self._finish_read(match_id)

    def _finish_read(self, match_id: str) -> None:
        self._order = None
        if match_id == self._reading:
            self._reading = None
            if not self._items[match_id].hidden:
                self._open = match_id
        elif match_id == self._open and self._items[match_id].hidden:
            self._open = None

    def toggle(self, match_id: str) -> None:
        """A click on a sidebar item: the open item closes; a read or unreadable item opens; the item of the match
        being played closes the open item (nothing more when none is open). A skeleton, a match that is not listed or
        an unknown id: nothing."""
        if match_id == PLAYING_ID:
            if self._playing:
                self._open = None
            return
        if match_id == self._open:
            self._open = None
            return
        item = self._items.get(match_id)
        if (item is not None and match_id != self._reading and (item.match is not None or item.failed)
                and not item.hidden):
            self._open = match_id

    def view(self, now: datetime) -> dict:
        """The view for the page (plain JSON data, made new at each call). ``now`` is the local time, for the time
        and day labels."""
        return {"left": self._left(), "sidebar": self._sidebar(now)}

    def _left(self) -> dict:
        if self._open is not None:
            item = self._items[self._open]
            if item.match is None:
                return {"kind": "unreadable"}
            eliminated_by, eliminated = item.rows
            return {"kind": "match", "eliminatedBy": [dict(r) for r in eliminated_by],
                    "eliminated": [dict(r) for r in eliminated]}
        if self._reading is not None:
            return {"kind": "reading"}
        return {"kind": "playing" if self._playing else "start"}

    def _sidebar(self, now: datetime) -> list[dict]:
        if self._order is None:
            self._order = sorted(self._items, key=lambda i: (self._items[i].when, i), reverse=True)
        out: list[dict] = []
        day = None
        if self._playing:
            day = now.date()
            out += [{"kind": "day", "label": labels.day_label(day, now)}, {"kind": "playing", "id": PLAYING_ID}]
        for match_id in self._order:
            item = self._items[match_id]
            if item.hidden and match_id != self._reading:
                continue
            if item.when.date() != day:
                day = item.when.date()
                out.append({"kind": "day", "label": labels.day_label(day, now)})
            if match_id == self._reading or (item.match is None and not item.failed):
                out.append({"kind": "skeleton", "id": match_id})
            else:
                out.append({"kind": "match", "id": match_id, "open": match_id == self._open, **item.fixed,
                            "time": labels.time_label(item.when, now)})
        return out
