"""
Reads every finished replay under a folder with the app's own reader and reports how it went.

    python tests/replays/sweep.py <folder> [--jobs N] [--save <folder>] [--compare <folder>]

Each replay is read by ``worker.read_replay`` (a process of its own at below-normal priority), several at a time.
A file whose header says it is still being recorded is skipped after the header: the sweep never reads a live
replay. The report gives:

- how many replays were read, how many could not be read (with the message) and how many were live;
- the reading time per replay (shortest, median, longest, total; it includes starting the reader process);
- every replay where the length of the "You eliminated" list differs from the game's own kill count (gameKills);
- every match the window does not list because the user left it before the battle bus (``recap.left_before_the_bus``),
  with its length, so each one can be checked by hand.

``--save`` writes each replay's result as JSON (the same relative path, ``.json`` instead of ``.replay``).
``--compare`` checks each result against one saved by an earlier run and lists every difference.

Exit code 0 when the sweep ran; 1 when the tool itself failed or ``--compare`` found a difference. Replays that
cannot be read do not change the exit code: they are counted and listed.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fortniterecap.recap import left_before_the_bus  # noqa: E402
from fortniterecap.replay_parser import ReplayParseError, peek_header  # noqa: E402
from fortniterecap.worker import read_replay  # noqa: E402

DEFAULT_JOBS = 4
MAX_DIFF_LINES = 20


class Outcome(NamedTuple):
    """What the sweep learned about one replay. ``status``: "ok", "error" or "live"."""
    rel: str
    status: str
    seconds: Optional[float]
    match: Optional[dict]
    error: Optional[str]


def find_replays(folder: Path) -> list[Path]:
    """Every ``*.replay`` file under the folder, in a stable order."""
    return sorted((p for p in folder.rglob("*") if p.suffix.lower() == ".replay" and p.is_file()),
                  key=lambda p: str(p).lower())


def is_live(path: Path) -> bool:
    """The replay's header says it is still being recorded. A header that cannot be parsed is not live (the reader
    then tries the file and reports why it cannot be read)."""
    try:
        return bool(peek_header(path)["isLive"])
    except ReplayParseError:
        return False


def read_one(path: Path, rel: str) -> Outcome:
    """Reads one replay with the app's reader, or skips it after the header when it is live."""
    try:
        if is_live(path):
            return Outcome(rel, "live", None, None, None)
    except OSError as ex:
        return Outcome(rel, "error", None, None, f"header: {type(ex).__name__}: {ex.strerror or ex}")
    start = time.perf_counter()
    status, value = read_replay(path)
    seconds = time.perf_counter() - start
    if status == "ok":
        return Outcome(rel, "ok", seconds, value, None)
    return Outcome(rel, "error", seconds, None, str(value))


def sweep(folder: Path, jobs: int = DEFAULT_JOBS) -> list[Outcome]:
    """Reads every replay under the folder, ``jobs`` at a time. Results in the order of ``find_replays``."""
    paths = find_replays(folder)
    with ThreadPoolExecutor(max(1, jobs)) as pool:
        return list(pool.map(lambda p: read_one(p, p.relative_to(folder).as_posix()), paths))


def saved_name(rel: str) -> Path:
    """Where a replay's result is saved, relative to the --save folder."""
    return Path(rel).with_suffix(".json")


def saved_record(outcome: Outcome) -> dict:
    """The JSON saved for one replay."""
    if outcome.status == "ok":
        return {"file": outcome.rel, "status": "ok", "match": outcome.match}
    return {"file": outcome.rel, "status": "error", "error": outcome.error}


def save(outcomes: list[Outcome], folder: Path) -> None:
    """Writes the result of every replay that was not live."""
    for outcome in outcomes:
        if outcome.status == "live":
            continue
        target = folder / saved_name(outcome.rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(saved_record(outcome), indent=1), encoding="utf-8")


def differences(new: object, old: object, path: str = "") -> list[str]:
    """Every place where two JSON values differ, as "key path: new != old". Lists compare item by item."""
    where = path or "(whole)"
    if isinstance(new, dict) and isinstance(old, dict):
        found = []
        for key in sorted(set(new) | set(old), key=str):
            sub = f"{path}.{key}" if path else str(key)
            if key not in old:
                found.append(f"{sub}: new key")
            elif key not in new:
                found.append(f"{sub}: key is gone")
            else:
                found += differences(new[key], old[key], sub)
        return found
    if isinstance(new, list) and isinstance(old, list):
        found = [f"{where}: {len(new)} items != {len(old)} before"] if len(new) != len(old) else []
        for i, (a, b) in enumerate(zip(new, old)):
            found += differences(a, b, f"{path}[{i}]")
        return found
    if type(new) is not type(old) or new != old:
        return [f"{where}: {new!r} != {old!r} before"]
    return []


def compare(outcomes: list[Outcome], folder: Path) -> tuple[dict[str, list[str]], list[str]]:
    """Each result against the one saved in ``folder``: ({replay: differences}, replays with no saved result)."""
    changed: dict[str, list[str]] = {}
    unsaved = []
    for outcome in outcomes:
        if outcome.status == "live":
            continue
        source = folder / saved_name(outcome.rel)
        if not source.is_file():
            unsaved.append(outcome.rel)
            continue
        old = json.loads(source.read_text(encoding="utf-8"))
        new = json.loads(json.dumps(saved_record(outcome), ensure_ascii=False))
        found = differences(new, old)
        if found:
            changed[outcome.rel] = found
    return changed, unsaved


def report(outcomes: list[Outcome], wall_s: float) -> None:
    """Prints the counts, the failures, the reading times, the kill count differences and the matches left before the
    battle bus."""
    ok = [o for o in outcomes if o.status == "ok"]
    failed = [o for o in outcomes if o.status == "error"]
    live = [o for o in outcomes if o.status == "live"]
    print(f"replays: {len(outcomes)}; read {len(ok)}, could not read {len(failed)}, live (skipped) {len(live)}")
    for o in failed:
        print(f"  could not read {o.rel}: {o.error}")
    for o in live:
        print(f"  live, skipped {o.rel}")
    times = [o.seconds for o in outcomes if o.seconds is not None]
    if times:
        print(f"reading time per replay: shortest {min(times):.2f} s, median {statistics.median(times):.2f} s, "
              f"longest {max(times):.2f} s, total {sum(times):.1f} s; wall time {wall_s:.1f} s")
    with_count = [o for o in ok if o.match.get("gameKills") is not None]
    differ = [o for o in with_count if len(o.match.get("eliminated") or ()) != o.match["gameKills"]]
    print(f"game kill count: {len(with_count)} replays have one, {len(ok) - len(with_count)} have none; "
          f"\"You eliminated\" list length differs in {len(differ)}")
    for o in differ:
        print(f"  {o.rel}: list {len(o.match.get('eliminated') or ())}, gameKills {o.match['gameKills']}")
    left = [o for o in ok if left_before_the_bus(o.match)]
    print(f"left before the battle bus (not listed by the window): {len(left)}")
    for o in left:
        print(f"  {o.rel}: {o.match['mode']}, {o.match['lengthS']:.1f} s")


def main(argv: Optional[list[str]] = None) -> int:
    """The command line. Returns the exit code."""
    parser = argparse.ArgumentParser(description="Read every finished replay under a folder with the app's reader.")
    parser.add_argument("folder", type=Path, help="folder with .replay files (searched with its subfolders)")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="reader processes at a time")
    parser.add_argument("--save", type=Path, metavar="FOLDER", help="write each replay's result here as JSON")
    parser.add_argument("--compare", type=Path, metavar="FOLDER", help="compare with the results saved here")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")
    if not args.folder.is_dir():
        print(f"not a folder: {args.folder}")
        return 1
    if args.compare is not None and not args.compare.is_dir():
        print(f"not a folder: {args.compare}")
        return 1
    try:
        start = time.perf_counter()
        outcomes = sweep(args.folder, args.jobs)
        report(outcomes, time.perf_counter() - start)
        changed: dict[str, list[str]] = {}
        if args.compare is not None:  # before --save, which may name the same folder
            changed, unsaved = compare(outcomes, args.compare)
            print(f"compared with the earlier run: {len(changed)} replays differ, "
                  f"{len(unsaved)} have no saved result")
            for rel in unsaved:
                print(f"  no saved result: {rel}")
            for rel, found in changed.items():
                print(f"  DIFFERENT {rel} ({len(found)})")
                for line in found[:MAX_DIFF_LINES]:
                    print(f"      {line}")
        if args.save is not None:
            save(outcomes, args.save)
            print(f"saved {sum(o.status != 'live' for o in outcomes)} results")
        return 1 if changed else 0
    except Exception as ex:  # a failure of the tool itself, not of a replay
        print(f"sweep failed: {type(ex).__name__}: {ex}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
