"""The replay parser against small replays built by hand: plain bytes (no compression, no encryption) with invented
values and no players. A file the game still records is refused after its header; a cut or damaged file ends in
ReplayParseError, quickly and with little memory, so the reader process never hangs on it."""

from __future__ import annotations

import builtins
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from fortniterecap.replay_parser import ReplayParseError, parse_replay
from tests.replay_files import fstring, replay_header

ROOT = Path(__file__).resolve().parents[2]
DEMO_MAGIC = 0x2CF5A13D
HEADER, REPLAY_DATA, CHECKPOINT, EVENT = 0, 1, 2, 3  # chunk types
EMPTY_FRAME = bytes(16)  # level, time, and no exports, NetGUIDs, levels, external data or packets


def chunk(kind: int, data: bytes, size: int | None = None) -> bytes:
    """A chunk: its type, its size (the real one unless given) and its data."""
    return struct.pack("<Ii", kind, len(data) if size is None else size) + data


def demo_header() -> bytes:
    """The header chunk's data: demo format 10, no levels, one game feature (Battle Royale)."""
    return (struct.pack("<IIIIII", DEMO_MAGIC, 10, 0, 20, 0, 0)  # magic, version, checksum, net versions, changelist
            + struct.pack("<iI", 0, 0) + struct.pack("<i", 1) + fstring("/BRRoot"))  # levels, flags, game features


def event(group: str, metadata: str, payload: bytes) -> bytes:
    """An event chunk's data: id, group, metadata, start and end in ms, then the payload."""
    return fstring("id") + fstring(group) + fstring(metadata) + struct.pack("<IIi", 1000, 1000, len(payload)) + payload


def a_replay(frames: bytes, *, live: bool = False, rest: bytes = b"") -> bytes:
    """A replay with the header chunk, one replay data chunk holding ``frames``, then ``rest``."""
    replay_data = struct.pack("<IIIi", 0, 0, len(frames), len(frames)) + frames  # start, end, length, memory size
    return (replay_header(live=live, length_ms=600_000, packed=False) + chunk(HEADER, demo_header())
            + chunk(REPLAY_DATA, replay_data) + rest)


def packed_int(value: int) -> bytes:
    """Unreal's packed int: 7 bits per byte, the low bit says another byte follows."""
    out = b""
    while True:
        more = value >= 0x80
        out += bytes([((value & 0x7F) << 1) | more])
        value >>= 7
        if not more:
            return out


CHILD = """
import sys, time, psutil
from fortniterecap.replay_parser import ReplayParseError, parse_replay
began = time.perf_counter()
try:
    parse_replay(sys.argv[1])
    outcome = "parsed"
except ReplayParseError:
    outcome = "ReplayParseError"
except Exception as ex:
    outcome = type(ex).__name__
print(outcome, time.perf_counter() - began, psutil.Process().memory_info().peak_wset)
"""


def parse_in_a_process(path: Path) -> tuple[str, float, int]:
    """parse_replay in a process of its own, so a parser that loops or takes all memory fails the test instead of
    hanging the run. Gives the outcome, the seconds the parse took and the process's peak memory in bytes."""
    done = subprocess.run([sys.executable, "-c", CHILD, str(path)], cwd=ROOT, capture_output=True, text=True,
                          timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    outcome, seconds, peak = done.stdout.split()
    return outcome, float(seconds), int(peak)


def error_of(path: Path) -> str:
    """The ReplayParseError parse_replay gives for a file, as text."""
    with pytest.raises(ReplayParseError) as caught:
        parse_replay(path)
    return str(caught.value)


def test_a_live_replay_is_refused_after_its_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "live.replay"
    path.write_bytes(a_replay(EMPTY_FRAME, live=True, rest=bytes(8 * 1024 * 1024)))
    taken: list[int] = []
    real_open = builtins.open

    class Counted:
        """A file that counts the bytes read from it."""

        def __init__(self, f) -> None:
            self.f = f

        def __enter__(self) -> "Counted":
            return self

        def __exit__(self, *exc: object) -> None:
            self.f.close()

        def __getattr__(self, name: str):
            return getattr(self.f, name)

        def read(self, size: int = -1) -> bytes:
            data = self.f.read(size)
            taken.append(len(data))
            return data

        def readinto(self, buffer) -> int:
            count = self.f.readinto(buffer)
            taken.append(count)
            return count

    def counting_open(file, *args, **kwargs):
        f = real_open(file, *args, **kwargs)
        return Counted(f) if Path(file) == path else f

    monkeypatch.setattr(builtins, "open", counting_open)
    with pytest.raises(ReplayParseError):
        parse_replay(path)
    assert 0 < sum(taken) <= 4096


def test_a_replay_without_the_player_who_recorded_it_is_refused(tmp_path: Path) -> None:
    # A built replay holds no player: without the one who recorded it, neither list of the window can be made.
    path = tmp_path / "empty.replay"
    path.write_bytes(a_replay(EMPTY_FRAME))
    assert error_of(path) == "the player who recorded the replay was not found"


def test_a_damaged_checkpoint_does_not_matter(tmp_path: Path) -> None:
    # Checkpoints are not read: one whose first string claims 100 bytes in a chunk of 4 changes nothing.
    whole, damaged = tmp_path / "whole.replay", tmp_path / "checkpoint.replay"
    whole.write_bytes(a_replay(EMPTY_FRAME))
    damaged.write_bytes(a_replay(EMPTY_FRAME, rest=chunk(CHECKPOINT, struct.pack("<i", 100))))
    assert error_of(damaged) == error_of(whole)


STATS = event("AthenaMatchStats", "AthenaMatchStats", bytes(48))


@pytest.mark.parametrize("cut", [
    chunk(REPLAY_DATA, bytes(10), size=500),
    chunk(EVENT, STATS[:20], size=len(STATS)),
], ids=["replay-data", "event"])
def test_a_cut_last_chunk_is_refused(tmp_path: Path, cut: bytes) -> None:
    whole, damaged = tmp_path / "whole.replay", tmp_path / "cut.replay"
    whole.write_bytes(a_replay(EMPTY_FRAME))
    damaged.write_bytes(a_replay(EMPTY_FRAME, rest=cut))
    # A built replay has no players, so the whole one is refused too, but later: the cut must be what is found.
    assert error_of(damaged) != error_of(whole)


def test_a_negative_export_size_ends_quickly(tmp_path: Path) -> None:
    # A frame with one NetGUID export whose size is -20: read as it is, it sends the reader back to an earlier frame.
    frame = struct.pack("<If", 0, 1.0) + b"\x00\x02" + struct.pack("<i", -20)
    path = tmp_path / "loop.replay"
    path.write_bytes(a_replay(EMPTY_FRAME + frame + EMPTY_FRAME))
    outcome, seconds, _ = parse_in_a_process(path)
    assert outcome == "ReplayParseError" and seconds < 1.0


def test_a_huge_property_count_ends_quickly(tmp_path: Path) -> None:
    # A property group that claims 100 million properties in a file of under 200 bytes.
    group = (packed_int(1) + packed_int(5) + packed_int(1) + fstring("/Script/Test.Group")
             + packed_int(100_000_000) + b"\x00")
    frame = struct.pack("<If", 0, 1.0) + group + b"\x00" * 3 + struct.pack("<i", 0)
    path = tmp_path / "exports.replay"
    path.write_bytes(a_replay(frame))
    outcome, seconds, peak = parse_in_a_process(path)
    assert outcome == "ReplayParseError" and seconds < 1.0
    assert peak < 200 * 1024 * 1024  # room for 100 million properties would take about 800 MB
