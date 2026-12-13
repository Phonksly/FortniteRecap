"""The match cache: each finished replay is read once and its match is saved as JSON.

A finished replay never changes, so the match read from it can be kept. The cache folder holds:

- ``matches/<replay hash>.json``: one entry per replay, written atomically (a temp file in the same folder, then
  ``os.replace``), so an interrupted write never leaves a broken entry;
- ``index.json``: file name, size and modified time -> replay hash, so a replay is not hashed again at each start.

An entry holds the versions, the replay file's name, size and modified time (so an entry tells which file it came
from), and the match as data (never as finished text, so a change of wording needs no new read)::

    {"cacheVersion": 2, "parserVersion": 2, "appVersion": "0.1.0",
     "replay": {"name": "...replay", "size": 15000000, "mtime": 1797000000.0},
     "match": {...}}

Upgrades: to add a field, add it with its default to ``MATCH_FIELDS`` or ``ROW_FIELDS`` and raise ``CACHE_VERSION``.
An entry with other versions is still loaded (missing fields get their defaults, unknown fields are dropped) and
marked as not current, so the app can show it at once and read its replay again in the background. A missing part
of the match's name is the exception: it is found in the entry's saved playlist (``recap.name_parts``), so an older
entry shows the right name at once. There is no migration code. A damaged entry, or one with a field of a wrong
type, counts as missing.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from . import recap

CACHE_VERSION = 2
"""The shape of an entry. Raise it when a field is added to ``MATCH_FIELDS`` or ``ROW_FIELDS``."""

HASH_SPAN = 1024 * 1024
"""How many bytes from each end of a replay go into its hash."""

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_TEAM_SIZES = ("Solo", "Duo", "Trio", "Squad")


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_opt_str(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_opt_bool(value: Any) -> bool:
    return value is None or isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_opt_int(value: Any) -> bool:
    return value is None or _is_int(value)


def _is_number(value: Any) -> bool:
    """A finite number that a float can hold: a hand-edited NaN or a 400-digit length would make the time labels
    fail, so it is a wrong type."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an int too large for a float
        return False


def _is_team_size(value: Any) -> bool:
    return value is None or value in _TEAM_SIZES


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


# Each table: key -> (default, type check). A number is saved as a float, a list as a list of complete rows.
ROW_FIELDS: dict[str, tuple[Any, Callable[[Any], bool]]] = {
    "t": (0.0, _is_number),
    "name": (None, _is_opt_str),
    "anonymousLabel": (None, _is_opt_str),
    "skin": (None, _is_opt_str),
    "bot": (False, _is_bool),
    "epicId": (None, _is_opt_str),
}
"""The keys of a player row, with their defaults and type checks. ``t`` is the elimination's time in seconds into the
match, which orders the rows."""

MATCH_FIELDS: dict[str, tuple[Any, Callable[[Any], bool]]] = {
    "startLocal": (None, _is_opt_str),
    "lengthS": (0.0, _is_number),
    "mode": ("", _is_str),
    "playlist": (None, _is_opt_str),
    "islandTitle": (None, _is_opt_str),
    "ranked": (False, _is_bool),
    "zeroBuild": (False, _is_bool),
    "teamSize": (None, _is_team_size),
    "tournament": (False, _is_bool),
    "firstPerson": (False, _is_bool),
    "placement": (None, _is_opt_int),
    "jumped": (None, _is_opt_bool),
    "gameKills": (None, _is_opt_int),
    "eliminated": ([], _is_list),
    "eliminatedBy": ([], _is_list),
}
"""The keys of a match, with their defaults and type checks. ``playlist`` is the game's own playlist name, kept next to
the name parts found in it (``recap.name_parts``), so a new name part needs no new read of the replay: an entry saved
without it gets it from its playlist, not from the default here. ``jumped`` None means "not known"."""

_REPLAY_FIELDS: dict[str, Callable[[Any], bool]] = {"name": _is_str, "size": _is_int, "mtime": _is_number}


def _complete(saved: Any, fields: Mapping[str, tuple[Any, Callable[[Any], bool]]]) -> dict | None:
    """Gives ``saved`` with exactly the keys of ``fields`` (defaults for missing ones), or None on a wrong type."""
    if not isinstance(saved, dict):
        return None
    out = {}
    for key, (default, is_valid) in fields.items():
        if key not in saved:
            out[key] = copy.copy(default)
            continue
        value = saved[key]
        if not is_valid(value):
            return None
        out[key] = float(value) if isinstance(default, float) else value
    return out


def complete_match(saved: Any) -> dict | None:
    """Turns a saved match into a complete match dict, or None when it cannot be trusted.

    Missing keys (of a match or of a row) get their defaults and unknown keys are dropped, so an entry of another
    ``CACHE_VERSION`` can still be shown; a missing name part comes from the saved playlist. A value of a wrong type
    means the whole match is rejected.
    """
    match = _complete(saved, MATCH_FIELDS)
    if match is None:
        return None
    parts = recap.name_parts(match["playlist"])
    match.update({key: value for key, value in parts.items() if key not in saved})
    for key in ("eliminated", "eliminatedBy"):
        rows = [_complete(row, ROW_FIELDS) for row in match[key]]
        if any(row is None for row in rows):
            return None
        match[key] = rows
    return match


def _complete_replay(saved: Any) -> dict | None:
    """Gives the replay file's ``name``, ``size`` and ``mtime`` (a float), or None when one is missing or wrong."""
    if not isinstance(saved, dict) or not all(key in saved and ok(saved[key]) for key, ok in _REPLAY_FIELDS.items()):
        return None
    return {"name": saved["name"], "size": saved["size"], "mtime": float(saved["mtime"])}


def hash_replay(path: Path) -> str:
    """Gives the replay's hash: SHA-256, in lower-case hex, over its size and its first and last 1 MiB.

    The hashed bytes are exactly: the file size as 8 bytes (unsigned, little-endian), then the bytes
    ``[0, min(size, 1 MiB))``, then the bytes ``[max(1 MiB, size - 1 MiB), size)``. So a file of up to 2 MiB is hashed
    whole, and the two ends of a larger file never overlap.

    The middle of a large replay is not hashed, to keep this fast (a replay is up to about 40 MB). That is enough to
    tell matches apart: the size, the header at the start (with the match's start time) and the last chunks at the
    end all differ between two matches.

    Only a finished replay may be hashed (a live one still grows); checking that is the caller's duty.
    Raises OSError when the file cannot be read.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        digest.update(size.to_bytes(8, "little"))
        digest.update(f.read(min(size, HASH_SPAN)))
        f.seek(max(HASH_SPAN, size - HASH_SPAN))
        digest.update(f.read())
    return digest.hexdigest()


def _read_json(path: Path) -> Any:
    """Gives the JSON in ``path``, or None when the file is missing or damaged (deep nesting included)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def _write_json(path: Path, data: Any) -> None:
    """Writes ``data`` as JSON to ``path`` atomically: a temp file in the same folder, then ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


class CachedMatch(NamedTuple):
    """A loaded entry. ``current`` is False when it was saved by another cache, parser or app version."""

    match: dict
    current: bool


class MatchCache:
    """The match cache in one folder (``<app data>/cache``). Safe to use from several threads."""

    def __init__(self, folder: Path, parser_version: int, app_version: str) -> None:
        """Opens the cache in ``folder`` (created on the first write) for this parser and app version."""
        self._matches = folder / "matches"
        self._index_path = folder / "index.json"
        self._versions = {"cacheVersion": CACHE_VERSION, "parserVersion": parser_version, "appVersion": app_version}
        self._lock = threading.Lock()
        self._index = self._read_index()

    def _read_index(self) -> dict[str, dict]:
        """Gives the saved index; a damaged index counts as empty, a damaged row as missing."""
        saved = _read_json(self._index_path)
        if not isinstance(saved, dict):
            return {}
        return {name: row for name, row in saved.items()
                if isinstance(row, dict) and _is_int(row.get("size")) and _is_int(row.get("mtimeNs"))
                and isinstance(row.get("hash"), str) and _HASH_RE.match(row["hash"])}

    def _entry_path(self, replay_hash: str) -> Path:
        if not _HASH_RE.match(replay_hash):
            raise ValueError(f"not a replay hash: {replay_hash!r}")
        return self._matches / f"{replay_hash}.json"

    def replay_hash(self, path: Path) -> str:
        """Gives the hash of the finished replay at ``path`` (see ``hash_replay``).

        A file with the same name, size and modified time as before gets its hash from the index without being read.
        Raises OSError when the file cannot be read.
        """
        stat = os.stat(path)
        with self._lock:
            row = self._index.get(path.name)
            if row is not None and row["size"] == stat.st_size and row["mtimeNs"] == stat.st_mtime_ns:
                return row["hash"]
        replay_hash = hash_replay(path)
        with self._lock:
            self._index[path.name] = {"size": stat.st_size, "mtimeNs": stat.st_mtime_ns, "hash": replay_hash}
            try:
                _write_json(self._index_path, self._index)
            except OSError:
                pass  # the index only saves time: without it the replay is hashed again at the next start
        return replay_hash

    def load(self, replay_hash: str) -> CachedMatch | None:
        """Gives the entry of the replay with this hash, or None when there is none or it is damaged."""
        try:
            path = self._entry_path(replay_hash)
        except ValueError:
            return None
        with self._lock:  # on Windows a file that is open cannot be replaced, so no save may run during the read
            saved = _read_json(path)
        if not isinstance(saved, dict) or not _is_int(saved.get("cacheVersion")):
            return None
        match = complete_match(saved.get("match"))
        if _complete_replay(saved.get("replay")) is None or match is None:
            return None  # a damaged replay block is a damaged entry
        current = all(saved.get(key) == value for key, value in self._versions.items())
        return CachedMatch(match, current)

    def save(self, replay_hash: str, replay: Mapping[str, Any], match: Mapping[str, Any]) -> None:
        """Saves the match read from a replay, replacing an older entry.

        ``replay`` holds the file's ``name``, ``size`` and ``mtime``; ``match`` has the keys of ``MATCH_FIELDS``
        (unknown keys are dropped). Raises ValueError when the hash, the replay or the match is not valid: that is a
        bug in the caller. Only a match that was read is saved; an unreadable replay gets no entry.
        """
        path = self._entry_path(replay_hash)
        replay_info, complete = _complete_replay(dict(replay)), complete_match(dict(match))
        if replay_info is None or complete is None:
            raise ValueError("the replay info or the match has a missing or wrong field")
        with self._lock:
            _write_json(path, {**self._versions, "replay": replay_info, "match": complete})

    def prune(self, replays: Mapping[str, str]) -> None:
        """Deletes everything about replays that are no longer in the folder, so the cache holds only the replays that are still there.

        ``replays`` maps the file name of every finished replay now in the folder to its hash. Entries of other
        hashes and index rows of other file names are deleted, and so are temp files left by an interrupted write.
        Never raises: what cannot be deleted now is deleted at a later prune.
        """
        keep = set(replays.values())
        with self._lock:
            try:
                stale = list(self._index_path.parent.glob(self._index_path.name + ".*.tmp"))
                if self._matches.is_dir():
                    stale += [path for path in self._matches.iterdir()
                              if path.suffix == ".tmp" or path.suffix == ".json" and path.stem not in keep]
            except OSError:
                stale = []  # the folder cannot be listed now
            for path in stale:
                try:
                    path.unlink()
                except OSError:
                    pass  # gone already, or held open by another program: tried again at the next start
            index = {name: row for name, row in self._index.items() if replays.get(name) == row["hash"]}
            if index != self._index:
                self._index = index
                try:
                    _write_json(self._index_path, index)
                except OSError:
                    pass  # the index only saves time; its next write leaves these rows out too
