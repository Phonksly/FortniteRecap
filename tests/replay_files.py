"""Small replay files for the tests.

A replay starts with a plain file header: magic, file version, custom versions, match length, network version,
changelist, friendly name, the live flag, the start time and the compression and encryption flags. These helpers
write such a header with invented values, or flip the live flag in a copy of a real replay, so tests can show the
watcher a finished match, a match in progress and a match that has just finished.
"""

from __future__ import annotations

import struct
from pathlib import Path

FILE_MAGIC = 0x1CA2E27F
FILE_VERSION = 7
TICKS_AT_UNIX_EPOCH = 621_355_968_000_000_000
INVENTED_START_TICKS = TICKS_AT_UNIX_EPOCH + 1_797_000_000 * 10_000_000  # an invented start time in 2026


def fstring(text: str) -> bytes:
    """An Unreal FString in ASCII: length with the closing zero, then the bytes."""
    data = text.encode("ascii") + b"\0"
    return struct.pack("<i", len(data)) + data


def replay_header(*, live: bool, length_ms: int, packed: bool = True) -> bytes:
    """The bytes of a plain replay file header with invented values. ``packed``: the body is said to be compressed and
    encrypted, as in every real replay; without it the body is plain bytes, which the parser tests build by hand."""
    if packed:
        flags = struct.pack("<II", 1, 1) + struct.pack("<i", 32) + bytes(32)  # compressed, encrypted, an all-zero key
    else:
        flags = struct.pack("<IIi", 0, 0, 0)            # not compressed, not encrypted, no key
    return b"".join([
        struct.pack("<II", FILE_MAGIC, FILE_VERSION),
        struct.pack("<i", 0),                          # no custom versions
        struct.pack("<III", length_ms, 2, 12_345_678),  # length, network version, changelist
        fstring("Test Replay"),
        struct.pack("<I", 1 if live else 0),
        struct.pack("<q", INVENTED_START_TICKS),
        flags,
    ])


def write_replay(path: Path, *, live: bool = False, length_ms: int = 600_000, size: int = 8192) -> Path:
    """Write a file with a valid replay header that `peek_header` accepts, padded with zeros to `size` bytes."""
    header = replay_header(live=live, length_ms=length_ms)
    path.write_bytes(header + bytes(max(0, size - len(header))))
    return path


def live_flag_offset(head: bytes) -> int:
    """Where the live flag sits in a replay file header (the first bytes of the file)."""
    magic, version = struct.unpack_from("<II", head, 0)
    if magic != FILE_MAGIC:
        raise ValueError("not a replay file")
    pos = 8
    if version >= 7:
        (count,) = struct.unpack_from("<i", head, pos)
        pos += 4 + count * 20                          # a 16-byte guid and a 4-byte version each
    pos += 12                                          # length, network version, changelist
    (n,) = struct.unpack_from("<i", head, pos)
    pos += 4 + (n if n >= 0 else -n * 2)               # the friendly name, ASCII or UTF-16
    return pos


def set_live(path: Path, live: bool) -> None:
    """Set or clear the live flag in place. Use it only on a copy: it writes into the file."""
    with open(path, "r+b") as f:
        offset = live_flag_offset(f.read(4096))
        f.seek(offset)
        f.write(struct.pack("<I", 1 if live else 0))
