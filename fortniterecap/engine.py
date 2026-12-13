"""
Everything the app does that is not the window: it watches the Demos folder, reads replays, keeps the match cache,
downloads skin pictures, asks whether a newer version of the app exists, and gives the window a new view each time
what it shows changed.

Three threads, one lock around the state, and a fourth for the update check:

- the tick loop polls the folder every 2 seconds and makes the view once a second (the time labels move);
- the reader loop reads one replay at a time in a reader process (``worker.read_replay``): a just-finished match
  first, then the rest newest first. A just-finished match ends a background read that is running (that replay
  goes back to the queue), so it never waits for one;
- the skin loop downloads the skin pictures of the open match, each id at most once while the app runs;
- the update loop asks for the newest release at the start and then once every 24 hours (wall clock, so a PC that
  slept past the time asks at its next tick), only when the engine was given a checker. It holds up nothing else.

The first scan of the folder shows every replay with a cache entry at once and reads the others in the background
(one try each, no "reading" state, no sound). After it, a new finished replay without a cache entry, written after
the app started, is a match that has just finished: the left side shows "reading", it is read with up to 3 tries, and
it opens by itself (a match the user left before the battle bus does not open, is not listed and plays no sound).
An older one (a file another program held open during the first scan) is read in the background. A new replay with
a cache entry (a renamed file) is only listed. An entry of another version is shown and read again in the
background; if that read fails, the old entry stays. A replay that cannot be read is not cached.

Entries of replays that are gone are deleted only while every replay in the folder is known by its hash, so a file
that cannot be opened for a moment never loses its entry.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from fortniterecap import __version__, recap, worker
from fortniterecap.updates import Update
from fortniterecap.cache import MatchCache
from fortniterecap.replay_parser import PARSER_VERSION
from fortniterecap.skins import SkinStore
from fortniterecap.state import State
from fortniterecap.watcher import Replay, Watcher

POLL_S = 2.0  # how often the Demos folder is listed
TICK_S = 1.0  # how often the view is made again, so "18 min ago" moves
RETRY_S = 2.0  # the pause between two tries of a just-finished match
TRIES = 3  # tries for a just-finished match; a replay of the first scan gets one
FIRST_SHOW_S = 0.25  # a long first scan (hashing many new replays) shows what it has after this long
JOIN_S = 2.0  # how long stop() waits for each thread
UPDATE_S = 24 * 3600.0  # how often the newest release is asked for

Reader = Callable[..., tuple[str, object]]


class _Job(NamedTuple):
    """A replay to read. ``just_finished``: the match the user just played (reading state, 3 tries, the sound).
    ``refresh``: a cache entry of another version is shown already; a failed read keeps it."""

    replay: Replay
    replay_hash: Optional[str]
    just_finished: bool
    refresh: bool


class Engine:
    """Watches the folder and keeps the view. ``on_view(view)`` and ``on_match_ready()`` are called from the
    engine's threads; ``view()`` and ``toggle_match()`` may be called from any thread."""

    def __init__(self, demos_dir: Path, data_dir: Path, on_view: Callable[[dict], None],
                 on_match_ready: Callable[[], None], *, read: Reader = worker.read_replay,
                 clock: Callable[[], float] = time.time, poll_s: float = POLL_S, tick_s: float = TICK_S,
                 retry_s: float = RETRY_S, download_skin: Optional[Callable[[str], Optional[Path]]] = None,
                 check_update: Optional[Callable[[], Optional[Update]]] = None,
                 on_update: Callable[[Update], None] = lambda update: None, update_s: float = UPDATE_S) -> None:
        """Sets up the engine for one Demos folder and the app's data folder (``%LOCALAPPDATA%\\FortniteRecap``).
        Nothing runs before ``start()``. ``read``, ``clock`` (wall clock seconds, as ``time.time``), the intervals
        and ``download_skin`` (skin id -> picture file or None) are replaced by the tests. ``check_update`` (the
        app gives ``updates.check``) is called at the start and every ``update_s`` seconds; when it finds a newer
        release, ``on_update(update)`` is called from the update thread. Without a checker nothing is asked."""
        self._on_view = on_view
        self._on_match_ready = on_match_ready
        self._read = read
        self._clock = clock
        self._poll_s = poll_s
        self._tick_s = tick_s
        self._retry_s = retry_s
        self._watcher = Watcher(demos_dir)
        self._cache = MatchCache(data_dir / "cache", PARSER_VERSION, __version__)
        self._skins = SkinStore(data_dir / "cache" / "skins")
        self._download_skin = download_skin or self._skins.download
        self._check_update = check_update
        self._on_update = on_update
        self._update_s = update_s

        self._lock = threading.Lock()  # guards everything below up to the threads
        self._jobs_added = threading.Condition(self._lock)
        self._state = State()
        self._known: dict[str, tuple[Replay, Optional[str]]] = {}  # file name -> (replay, hash or None)
        self._scanned = False  # the first scan of the folder is done
        self._started_at = 0.0  # wall clock at start(): only a replay written after it can be a just-finished match
        self._prune_due = False  # replays are gone (or the first scan ran) and the cache has not forgotten them yet
        self._jobs: deque[_Job] = deque()  # just-finished jobs first, then the rest newest first
        self._running: Optional[tuple[_Job, threading.Event]] = None  # the job being read and its cancel event
        self._skin_urls: dict[str, str] = {}  # skin id -> file URL of its picture
        self._skins_asked: set[str] = set()  # ids looked up once on disk and, if missing, downloaded once
        self._skin_jobs: queue.SimpleQueue[Optional[str]] = queue.SimpleQueue()
        self._update_due: Optional[float] = None  # wall clock of the next update check; None: at the first tick
        self._update_wanted = threading.Event()  # set by the tick loop when a check is due, and by stop()

        self._emit_lock = threading.Lock()  # one view given at a time, so the last one given is the newest
        self._last_view: Optional[dict] = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        """Starts the threads and returns at once."""
        self._started_at = self._clock()
        loops = [(self._tick_loop, "engine-tick"), (self._read_loop, "engine-reader"),
                 (self._skin_loop, "engine-skins")]
        if self._check_update is not None:
            loops.append((self._update_loop, "engine-updates"))
        for target, name in loops:
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        """Ends the threads and a running reader process, then returns (a skin download or an update check that is
        still waiting for the network is left to end by itself; its thread does not keep the app alive)."""
        self._stop.set()
        self._update_wanted.set()
        with self._jobs_added:
            if self._running is not None:
                self._running[1].set()
            self._jobs_added.notify_all()
        self._skin_jobs.put(None)
        for thread in self._threads:
            thread.join(JOIN_S)

    def view(self) -> dict:
        """The current view (for a page that has just loaded)."""
        with self._lock:
            return self._make_view()

    def toggle_match(self, match_id: str) -> None:
        """A click on a sidebar item: opens it, or closes it when it is open; the item of the match being played
        closes the open match."""
        with self._lock:
            self._state.toggle(match_id)
        self._publish()

    # The view ---------------------------------------------------------------------------------------------------

    def _make_view(self) -> dict:
        """The state's view with the skin pictures that are on disk. Call it with the lock held."""
        view = self._state.view(datetime.fromtimestamp(self._clock()))
        left = view["left"]
        if left["kind"] == "match":
            for row in left["eliminatedBy"] + left["eliminated"]:
                row["skinUrl"] = self._skin_url(row["skin"])
        return view

    def _skin_url(self, skin: Optional[str]) -> Optional[str]:
        """The file URL of a skin's picture, or None. The first time an id is seen, the disk is checked, and a
        missing picture is handed to the skin loop. Call it with the lock held."""
        if skin is None:
            return None
        url = self._skin_urls.get(skin)
        if url is None and skin not in self._skins_asked:
            self._skins_asked.add(skin)
            path = self._skins.cached(skin)
            if path is not None:
                url = self._skin_urls[skin] = path.as_uri()
            else:
                self._skin_jobs.put(skin)
        return url

    def _publish(self) -> None:
        """Gives the view to the window when it differs from the last one given."""
        with self._emit_lock:
            with self._lock:
                view = self._make_view()
                if view == self._last_view:
                    return
                self._last_view = view
            self._on_view(view)

    # The tick loop: the folder and the clock ----------------------------------------------------------------------

    def _tick_loop(self) -> None:
        next_poll = time.monotonic()
        while not self._stop.is_set():
            if time.monotonic() >= next_poll:
                next_poll = time.monotonic() + self._poll_s
                self._poll()
            self._publish()
            self._ask_for_update_when_due()
            self._stop.wait(max(0.0, min(self._tick_s, next_poll - time.monotonic())))

    def _ask_for_update_when_due(self) -> None:
        """Wakes the update loop at the first tick and then every ``update_s`` seconds of the wall clock. A clock set
        back by more than the interval starts the interval again from now."""
        if self._check_update is None:
            return
        now = self._clock()
        due = self._update_due
        if due is None or now >= due or due - now > self._update_s:
            self._update_due = now + self._update_s
            self._update_wanted.set()

    def _poll(self) -> None:
        """One poll of the folder: the state learns the replays and whether a match is played; new replays are
        looked up in the cache and queued for reading; the cache forgets replays that are gone."""
        poll = self._watcher.poll(self._clock())
        if not poll.folder_found:
            # Fortnite has not made the folder yet, or it was removed: nothing to list. The cache is kept, so the
            # replays of a folder that comes back are listed from it again, not read again; its next listing counts
            # as a first scan, so an old replay without an entry is not taken for a match that just finished.
            with self._lock:
                self._known.clear()
                self._jobs.clear()
                self._scanned = False
                self._state.set_folder([], False)
            return
        with self._lock:
            first_scan = not self._scanned
            new = [r for r in poll.replays if self._known.get(r.name, (None,))[0] != r]
            listed = {r.name for r in poll.replays}
            gone = [name for name in self._known if name not in listed]
            for name in gone:
                del self._known[name]
            self._state.set_folder([(r.name, r.mtime) for r in poll.replays], poll.playing)

        just_finished: list[_Job] = []
        shown_at = time.monotonic() + FIRST_SHOW_S
        for replay in new:  # newest first
            if self._stop.is_set():
                return
            replay_hash = self._hash(replay)
            entry = self._cache.load(replay_hash) if replay_hash is not None else None
            with self._lock:
                self._known[replay.name] = (replay, replay_hash)
                if entry is not None:
                    self._state.match_read(replay.name, entry.match)
                    if not entry.current:
                        self._jobs.append(_Job(replay, replay_hash, just_finished=False, refresh=True))
                elif first_scan or just_finished or replay.mtime < self._started_at:
                    self._jobs.append(_Job(replay, replay_hash, just_finished=False, refresh=False))
                else:
                    just_finished.append(_Job(replay, replay_hash, just_finished=True, refresh=False))
            if first_scan and time.monotonic() >= shown_at:
                self._publish()
                shown_at = time.monotonic() + FIRST_SHOW_S

        with self._jobs_added:
            for job in just_finished:  # at most one: the newest new replay without an entry
                self._state.reading(job.replay.name)
                self._jobs.appendleft(job)
                if self._running is not None and not self._running[0].just_finished:
                    self._running[1].set()  # end the background read; it goes back to the queue (see _run)
            self._scanned = True
            self._jobs_added.notify_all()
            keep = {name: replay_hash for name, (_, replay_hash) in self._known.items() if replay_hash is not None}
            self._prune_due = self._prune_due or first_scan or bool(gone)
            prune = self._prune_due and not poll.locked and len(keep) == len(self._known)
            if prune:
                self._prune_due = False
        if prune:
            self._cache.prune(keep)

    def _hash(self, replay: Replay) -> Optional[str]:
        """The replay's hash, or None when the file cannot be read now (it is read and hashed again later)."""
        try:
            return self._cache.replay_hash(replay.path)
        except OSError:
            return None

    # The reader loop --------------------------------------------------------------------------------------------

    def _read_loop(self) -> None:
        while True:
            with self._jobs_added:
                while not self._jobs and not self._stop.is_set():
                    self._jobs_added.wait()
                if self._stop.is_set():
                    return
                job, cancel = self._jobs.popleft(), threading.Event()
                self._running = (job, cancel)
            try:
                self._run(job, cancel)
            finally:
                with self._lock:
                    self._running = None

    def _listed(self, job: _Job) -> bool:
        """True while the job's replay is still in the folder as it was. Call it with the lock held."""
        return self._known.get(job.replay.name, (None,))[0] == job.replay

    def _run(self, job: _Job, cancel: threading.Event) -> None:
        """Reads one replay (up to 3 tries for a just-finished match), saves the match and tells the state.
        ``cancel`` is set by stop(), or when a just-finished match arrives during a background read: that read
        ends and its job goes back to the queue, right after the just-finished one."""
        status, match = "error", None
        for attempt in range(TRIES if job.just_finished else 1):
            if attempt and self._stop.wait(self._retry_s):
                return
            with self._lock:
                if not self._listed(job):
                    return
            try:
                status, match = self._read(job.replay.path, background=not job.just_finished, cancel=cancel)
            except Exception:  # a reader that raises counts as a failed read; the engine lives on
                status = "error"
            if self._stop.is_set():
                return
            if status == "ok":
                break
            if cancel.is_set():
                with self._lock:
                    waiting = sum(1 for queued in self._jobs if queued.just_finished)
                    self._jobs.insert(waiting, job)
                return

        with self._lock:
            listed = self._listed(job)
        if not listed:
            return  # deleted (or changed) during the read: no entry, or it would stay until the next start
        replay_hash = job.replay_hash or self._hash(job.replay)  # a hash that failed at the poll may work now
        if status == "ok" and replay_hash is not None:
            self._save(replay_hash, job.replay, match)
        with self._lock:
            if not self._listed(job):
                return
            self._known[job.replay.name] = (job.replay, replay_hash)  # so the next prune keeps its entry
            if status == "ok":
                self._state.match_read(job.replay.name, match)
            elif not job.refresh:
                self._state.match_failed(job.replay.name)
        self._publish()
        if status == "ok" and job.just_finished and not recap.left_before_the_bus(match):
            self._on_match_ready()

    def _save(self, replay_hash: str, replay: Replay, match: dict) -> None:
        """Saves a read match in the cache. A failed save only costs a new read at the next start."""
        try:
            self._cache.save(replay_hash, {"name": replay.name, "size": replay.size, "mtime": replay.mtime}, match)
        except (OSError, ValueError):
            pass  # the disk refused, or the match has a field the cache does not accept: shown, not kept

    # The update loop --------------------------------------------------------------------------------------------

    def _update_loop(self) -> None:
        while True:
            self._update_wanted.wait()
            if self._stop.is_set():
                return
            self._update_wanted.clear()
            try:
                update = self._check_update()
            except Exception:  # a checker that raises counts as "no update known"; the next interval asks again
                update = None
            if update is not None and not self._stop.is_set():
                self._on_update(update)

    # The skin loop ----------------------------------------------------------------------------------------------

    def _skin_loop(self) -> None:
        while True:
            skin = self._skin_jobs.get()
            if skin is None or self._stop.is_set():
                return
            path = self._download_skin(skin)
            if path is not None:
                with self._lock:
                    self._skin_urls[skin] = path.as_uri()
                self._publish()
