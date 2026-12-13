"""
The replay file itself (an Unreal Engine local file replay): the file header, the chunk list, the decryption and
decompression of chunk payloads, and the few Fortnite events this app reads.

Layout: a file header (magic, versions, match length, the live flag, the start time, the compression and
encryption flags and the AES key), then chunks of [u32 type][i32 size][data]: 0 the demo header, 1 replay data (the
netstream, read by netstream.py), 2 checkpoints, 3 events. Payloads are AES-256-ECB encrypted with the key from the
file header, and replay data is Oodle compressed on top.

The file header holds the replay's AES key under "key": never log, print or save a header dict as it is. While
Fortnite still records a replay ("isLive"), only the file header may be read.
"""

from __future__ import annotations

import struct
from datetime import datetime, timedelta

# The pyooz package: ooz, the Oodle decompressor (GPL-3.0). It is not hardened: corrupt data can crash the process,
# so replays are read only in the app's worker process, never in the window's own.
import ooz

from fortniterecap.replay_parser import aes_cng

FILE_MAGIC = 0x1CA2E27F
DEMO_MAGIC = 0x2CF5A13D
CHUNK_REPLAY_DATA = 1
CHUNK_EVENT = 3
# FDateTime ticks (100 ns since 0001-01-01) at 1970-01-01.
TICKS_AT_UNIX_EPOCH = 621355968000000000
AES_256_KEY_SIZE = 32
# A chunk decompresses to 3.4 MB at most in real replays. ooz allocates the size it is given, writes past its buffer
# for a negative one and reads past its input for a cut one: such sizes are refused before it gets them.
MAX_RAW_CHUNK_SIZE = 64 * 1024 * 1024

_U32 = struct.Struct("<I").unpack_from
_I32 = struct.Struct("<i").unpack_from
_I64 = struct.Struct("<q").unpack_from
_CHUNK_HEAD = struct.Struct("<Ii").unpack_from


class ReplayParseError(ValueError):
    """The replay is damaged, cut short, still being recorded, or not a replay."""


class Reader:
    """Little-endian cursor over a bytes-like buffer. p and end are absolute positions in the buffer b."""

    def __init__(self, buf, pos: int = 0, end: int | None = None):
        self.b = buf
        self.p = pos
        self.end = len(buf) if end is None else end

    def u8(self) -> int:
        p = self.p
        if p + 1 > self.end:
            raise ReplayParseError("read past end")
        self.p = p + 1
        return self.b[p]

    def u32(self) -> int:
        p = self.p
        if p + 4 > self.end:
            raise ReplayParseError("read past end")
        self.p = p + 4
        return _U32(self.b, p)[0]

    def i32(self) -> int:
        p = self.p
        if p + 4 > self.end:
            raise ReplayParseError("read past end")
        self.p = p + 4
        return _I32(self.b, p)[0]

    def i64(self) -> int:
        p = self.p
        if p + 8 > self.end:
            raise ReplayParseError("read past end")
        self.p = p + 8
        return _I64(self.b, p)[0]

    def bytes(self, n: int):
        p = self.p
        if n < 0 or p + n > self.end:
            raise ReplayParseError("read past end")
        self.p = p + n
        return self.b[p:p + n]

    def skip(self, n: int) -> None:
        if n < 0 or self.p + n > self.end:
            raise ReplayParseError("read past end")
        self.p += n

    def int_packed(self) -> int:
        """Unreal SerializeIntPacked: 7 bits per byte, the low bit says another byte follows."""
        v = 0
        shift = 0
        more = 1
        while more:
            x = self.u8()
            more = x & 1
            v += (x >> 1) << shift
            shift += 7
            if shift > 35:
                raise ReplayParseError("bad IntPacked")
        return v

    def fstring(self) -> str:
        """Unreal FString: an i32 length with its terminator, negative for UTF-16 (then counted in code units)."""
        n = self.i32()
        if n == 0:
            return ""
        p = self.p
        if n < 0:
            if n < -65536:
                raise ReplayParseError(f"bad FString length {n}")
            size = -n * 2
            if p + size > self.end:
                raise ReplayParseError("read past end")
            # A name can hold a lone surrogate; surrogatepass keeps it instead of failing.
            s = str(self.b[p:p + size - 2], "utf-16-le", "surrogatepass")
            self.p = p + size
            return s
        if n > 65536:
            raise ReplayParseError(f"bad FString length {n}")
        if p + n > self.end:
            raise ReplayParseError("read past end")
        s = str(self.b[p:p + n - 1], "latin-1")
        self.p = p + n
        return s

    def at_end(self) -> bool:
        return self.p >= self.end


def _skip_custom_versions(r: Reader) -> None:
    """A list of custom versions (a 16-byte GUID and an i32 each), none of which the reader needs."""
    n = r.i32()
    if n > 0:
        r.skip(20 * n)


def ticks_to_ms(ticks: int) -> int:
    """FDateTime ticks to whole milliseconds since 1970-01-01."""
    return (ticks - TICKS_AT_UNIX_EPOCH) // 10000


def _local_iso(ticks: int) -> str | None:
    """The header's start time as an ISO string without a zone ("2026-10-26T19:07:12.345"): the file holds the
    PC's local wall clock with no zone. None for a time no calendar date can hold (a damaged header)."""
    try:
        d = datetime(1970, 1, 1) + timedelta(milliseconds=ticks_to_ms(ticks))
    except OverflowError:
        return None
    return (f"{d.year:04d}-{d.month:02d}-{d.day:02d}T{d.hour:02d}:{d.minute:02d}:{d.second:02d}."
            f"{d.microsecond // 1000:03d}")


def parse_file_header(buf) -> dict:
    """
    The plain file header at the start of every replay; the first 4 KB of the file are always enough. Layout:
    u32 magic, u32 file version, (version >= 7) custom versions, u32 length in ms, u32 network version,
    u32 changelist, FString friendly name, u32 live flag (non-zero while Fortnite still records), (version >= 3)
    i64 start ticks, (version >= 2) u32 compressed flag, (version >= 6) u32 encrypted flag and the key as an
    i32 length with its bytes.
    """
    r = Reader(buf)
    if r.u32() != FILE_MAGIC:
        raise ReplayParseError("not a replay")
    version = r.u32()
    if version >= 7:
        _skip_custom_versions(r)
    h = {"fileVersion": version, "lengthMs": r.u32()}
    r.u32()  # network version
    r.u32()  # changelist
    r.fstring()  # friendly name
    h["isLive"] = r.u32() != 0
    h["startLocal"] = _local_iso(r.i64()) if version >= 3 else None
    h["compressed"] = version >= 2 and r.u32() != 0
    h["encrypted"] = False
    h["key"] = None
    if version >= 6:
        h["encrypted"] = r.u32() != 0
        h["key"] = bytes(r.bytes(r.i32()))
    h["headerSize"] = r.p
    return h


def list_chunks(buf, start_pos: int, file_version: int) -> list[dict]:
    """Every chunk's header; payloads are referenced by position. A chunk that runs past the end of the file means
    the file was cut short: ReplayParseError."""
    chunks = []
    file_size = len(buf)
    pos = start_pos
    while pos + 8 <= file_size:
        ctype, size = _CHUNK_HEAD(buf, pos)
        data_pos = pos + 8
        if size < 0 or data_pos + size > file_size:
            raise ReplayParseError("replay is truncated (incomplete last chunk)")
        c = {"type": ctype, "dataPos": data_pos, "size": size}
        if ctype == CHUNK_EVENT:  # checkpoints (type 2) share this header, but nothing reads them
            r = Reader(buf, data_pos, data_pos + size)
            r.fstring()  # id
            c["group"] = r.fstring()
            c["metadata"] = r.fstring()
            c["startMs"] = r.u32()
            r.u32()  # end
            c["payloadSize"] = r.i32()
            c["payloadPos"] = r.p
        elif ctype == CHUNK_REPLAY_DATA:
            r = Reader(buf, data_pos, data_pos + size)
            if file_version >= 4:
                r.skip(8)  # start and end time
            c["length"] = r.u32()
            if file_version >= 6:
                r.i32()  # memory size
            c["payloadPos"] = r.p
        chunks.append(c)
        pos = data_pos + size
    return chunks


def _strip_pkcs7(b):
    """Payloads are PKCS#7 padded before encryption (1 to 16 pad bytes, all equal); invalid padding is kept."""
    n = len(b)
    if n == 0:
        return b
    p = b[n - 1]
    if p < 1 or p > 16 or p > n:
        return b
    if b[n - p:] != bytes((p,)) * p:
        return b
    return b[:n - p]


def decrypt(buf, key):
    """AES-256-ECB over the whole 16-byte blocks of buf, then the padding removed. No key: buf as it is."""
    if not key:
        return buf
    usable = len(buf) - len(buf) % aes_cng.BLOCK_SIZE
    return _strip_pkcs7(aes_cng.decrypt_ecb(buf[:usable], key))


def chunk_payload(buf, h: dict, c: dict):
    """One replay data chunk's payload, decrypted and decompressed: [i32 raw size][i32 compressed size][Oodle]."""
    pos = c["payloadPos"]
    plain = buf[pos:pos + c["length"]]
    if h["encrypted"]:
        plain = decrypt(plain, h["key"])
    if not h["compressed"]:
        return plain
    if len(plain) < 8:
        raise ReplayParseError("read past end")
    raw_size = _I32(plain, 0)[0]
    comp_size = _I32(plain, 4)[0]
    if not 0 <= raw_size <= MAX_RAW_CHUNK_SIZE:
        raise ReplayParseError(f"bad chunk size {raw_size}")
    if not 0 <= comp_size <= len(plain) - 8:
        raise ReplayParseError("read past end")  # a cut chunk: ooz would read past its input
    if raw_size == 0:
        return b""  # ooz refuses a zero size
    try:
        return ooz.decompress(bytes(plain[8:8 + comp_size]), raw_size)
    except RuntimeError:
        raise ReplayParseError("malformed Oodle data") from None


def parse_demo_header(buf) -> dict:
    """
    The header chunk (FNetworkDemoHeader): the versions the netstream reader depends on ("version" of the demo
    format, "engineNetworkVersion"), its "flags" and the game's own strings ("gameSpecificData", which name the
    game features the match loaded and so tell the mode). The fields between them are skipped.
    """
    r = Reader(buf)
    if r.u32() != DEMO_MAGIC:
        raise ReplayParseError("bad demo header magic")
    version = r.u32()
    if version >= 15:
        _skip_custom_versions(r)
    r.u32()  # network checksum
    h = {"version": version, "engineNetworkVersion": r.u32(), "flags": 0}
    r.u32()  # game network protocol version
    if version >= 12:
        r.skip(16)  # GUID
    if version >= 11:
        r.skip(10)  # engine major, minor and patch (u16 each), engine changelist (u32)
        r.fstring()  # branch
    else:
        r.u32()  # engine changelist
    if version >= 18:
        r.skip(12)  # package versions
    for _ in range(r.i32()):  # levels: a name, and from version 13 on a time
        r.fstring()
        if version >= 13:
            r.u32()
    if version >= 9:
        h["flags"] = r.u32()
    n = r.i32()
    h["gameSpecificData"] = [r.fstring() for _ in range(min(n, 64))]
    return h


# --- the Fortnite events this app reads

def _read_player_ref(r: Reader) -> dict:
    """A player as an event names them: 0x03 a bot without a name, 0x10 a named bot (its name), 0x11 a player (their
    Epic id, as hex). Anything else is an unknown kind without an id."""
    t = r.u8()
    if t == 0x03:
        return {"type": "bot", "id": None}
    if t == 0x10:
        return {"type": "namedBot", "id": r.fstring()}
    if t == 0x11:
        return {"type": "player", "id": r.bytes(r.u8()).hex()}
    return {"type": "unknown", "id": None}


def _parse_elim(buf) -> dict:
    """A playerElim event: who was eliminated or knocked, by whom, and whether it was a knock."""
    r = Reader(buf)
    version = r.i32()
    r.u8()
    # Two transforms (eliminated, eliminator): rotation (4) + position (3) + scale (3), doubles from version 3 on.
    r.skip(2 * 10 * (8 if version >= 3 else 4))
    eliminated = _read_player_ref(r)
    eliminator = _read_player_ref(r)
    r.u8()  # cause
    return {"eliminated": eliminated, "eliminator": eliminator, "knocked": r.u32() != 0}


def _match_stats_elims(buf) -> int:
    """The recording player's elimination count from the AthenaMatchStats event: 12 four-byte fields (an unknown
    one, accuracy, assists, eliminations, then damage, revives, materials and distance)."""
    if len(buf) < 48:
        raise ReplayParseError("read past end")
    return _U32(buf, 12)[0]


def _team_stats_placement(buf) -> int:
    """The recording player's team placement from the AthenaMatchTeamStats event: [u32][u32 placement][u32]."""
    if len(buf) < 12:
        raise ReplayParseError("read past end")
    return _U32(buf, 4)[0]


def parse_container(buf) -> dict:
    """
    The whole file except the netstream: the file header, the chunk list, the demo header, and from the events
    the eliminations ([(start ms, elim)], in file order), the recording player's elimination count ("statsElims")
    and their team's placement ("placement"), each None when the replay has no such event. An event that cannot
    be decoded is left out.
    """
    h = parse_file_header(buf)
    if h["encrypted"] and h["key"] and len(h["key"]) != AES_256_KEY_SIZE:
        raise ReplayParseError("bad key length")
    chunks = list_chunks(buf, h["headerSize"], h["fileVersion"])
    hc = next((c for c in chunks if c["type"] == 0), None)
    demo_header = parse_demo_header(buf[hc["dataPos"]:hc["dataPos"] + hc["size"]]) if hc is not None else None
    elims = []
    stats_elims = placement = None
    for c in chunks:
        if c["type"] != CHUNK_EVENT:
            continue
        group, metadata = c["group"], c["metadata"]
        if group != "playerElim" and metadata not in ("AthenaMatchStats", "AthenaMatchTeamStats"):
            continue
        pos = c["payloadPos"]
        plain = buf[pos:pos + c["payloadSize"]]
        if h["encrypted"]:
            plain = decrypt(plain, h["key"])
        try:
            if group == "playerElim":
                elims.append((c["startMs"], _parse_elim(plain)))
            elif metadata == "AthenaMatchStats":
                value = _match_stats_elims(plain)
                stats_elims = value if stats_elims is None else stats_elims
            else:
                value = _team_stats_placement(plain)
                placement = value if placement is None else placement
        except ValueError:  # ReplayParseError, or text that cannot be decoded
            pass  # a damaged event is left out
    return {"header": h, "demoHeader": demo_header, "chunks": chunks, "elims": elims,
            "statsElims": stats_elims, "placement": placement}
