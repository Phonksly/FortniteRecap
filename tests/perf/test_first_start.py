"""
The first start with many replays, and the second start from the cache.

Give a folder of finished replays (copies, about 100) with `--replays DIR`; the app gets it with --demos-dir and only
reads it. Measured: the time until every replay is read (each has a cache entry or an unreadable item; a match the
user left before the battle bus has an entry but no item), the CPU the app's tree used
meanwhile, that every reader process that did real work ran at the idle priority, that the window answers during the
reads (a click on a ready match opens it at once), and the second start's time to the full list.
"""
from __future__ import annotations

import time

import psutil

from tests.perf import perfkit

BASE_LIMIT_S = 60.0
PER_REPLAY_LIMIT_S = 10.0  # idle priority: a busy PC slows the reads down; a hang or a serial stall still fails
CLICK_LIMIT_S = 2.0
SECOND_START_LIMIT_S = 15.0
READER_WORK_S = 0.3  # a reader with less CPU time than this did no real work (a boot process that only waits)


def reader_processes(tree: list[psutil.Process]) -> list[psutil.Process]:  # same rule as perfkit's "reader" label
    """The reader processes in the tree (multiprocessing's spawned children)."""
    found = []
    for process in tree:
        try:
            if any("multiprocessing" in part for part in process.cmdline()):
                found.append(process)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def every_replay_read(app_test, view: dict, count: int) -> bool:
    """No item is a skeleton any more, and each of the ``count`` replays has a cache entry or an unreadable item."""
    kinds = perfkit.item_kinds(view)
    entries = len(list((app_test.data / "cache" / "matches").glob("*.json")))
    unreadable = sum(1 for kind in kinds.values() if kind == "unreadable")
    return bool(kinds) and "skeleton" not in kinds.values() and entries + unreadable >= count


def test_first_start_with_many_replays(app_test, replays_dir) -> None:
    count = len(list(replays_dir.glob("*.replay")))
    limit = BASE_LIMIT_S + PER_REPLAY_LIMIT_S * count
    port = perfkit.open_debug_port(app_test)
    args = ("--demos-dir", str(replays_dir))
    started = time.monotonic()
    app = app_test.start(*args)
    meter = perfkit.TreeMeter(lambda: perfkit.app_tree(app_test))
    readers: dict[tuple[int, float], tuple[int, float]] = {}  # (pid, created) -> (priority, CPU s)
    first_view = perfkit.wait_first_view(app_test, started)
    click_s = None
    page = perfkit.Page(port)
    try:
        while True:
            tree = meter.sample()
            for process in reader_processes(tree):
                try:
                    times = process.cpu_times()
                    readers[(process.pid, process.create_time())] = (process.nice(), times.user + times.system)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            view = app_test.view() or {"sidebar": [], "left": {}}
            kinds = perfkit.item_kinds(view)
            if click_s is None:
                ready = [i for i, kind in kinds.items() if kind == "match"]
                if len(ready) >= 3 and "skeleton" in kinds.values():
                    target = ready[len(ready) // 2]
                    clicked = time.monotonic()
                    page.click_item(target)
                    app_test.wait_view(lambda v: any(i.get("id") == target and i.get("open") for i in v["sidebar"])
                                       and v["left"]["kind"] == "match", timeout=30, what="with the clicked match")
                    click_s = time.monotonic() - clicked
            if every_replay_read(app_test, view, count):
                break
            assert time.monotonic() - started < limit, f"not every replay read in {limit:.0f} s: {kinds}"
            time.sleep(0.25)
    finally:
        page.close()
    full_s = time.monotonic() - started
    usage = meter.usage()
    kinds = perfkit.item_kinds(app_test.view())
    unreadable = sum(1 for kind in kinds.values() if kind == "unreadable")
    listed = len(kinds)
    working = {key: value for key, value in readers.items() if value[1] >= READER_WORK_S}
    not_idle = [value for value in working.values() if value[0] != psutil.IDLE_PRIORITY_CLASS]
    where = "exe" if app_test.exe else "source"
    perfkit.printed(f"[perf] first start, {count} replays ({where}): first view {first_view:.2f} s, every item read "
                    f"{full_s:.1f} s ({full_s / count:.2f} s per replay), {unreadable} unreadable, {count - listed} not "
                    f"listed (left before the battle bus); "
                    f"click to open during the reads {click_s if click_s is None else round(click_s, 3)} s")
    perfkit.printed(usage.line("first start, the whole tree"))
    perfkit.printed(f"[perf] readers: {len(readers)} processes, {len(working)} did work, "
                    f"{len(not_idle)} of those not at idle priority")
    assert click_s is not None, "no match was ready while others were still being read: nothing to click"
    assert click_s < CLICK_LIMIT_S
    assert working, "no reader did real work: give bigger replays"
    assert not not_idle, f"reader processes not at the idle priority: {not_idle}"
    app_test.quit_and_check_gone(app)

    # The second start: everything comes from the cache.
    app_test.view_file.unlink(missing_ok=True)
    started = time.monotonic()
    app = app_test.start(*args)
    app_test.wait_view(lambda v: perfkit.all_done(v, listed), timeout=SECOND_START_LIMIT_S * 4,
                       what="with every replay from the cache")
    second_s = time.monotonic() - started
    perfkit.printed(f"[perf] second start ({where}): full list from the cache in {second_s:.2f} s")
    assert second_s < SECOND_START_LIMIT_S
    app_test.quit_and_check_gone(app)
