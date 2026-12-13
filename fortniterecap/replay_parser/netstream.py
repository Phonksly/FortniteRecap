"""
A minimal reader of a Fortnite replay's netstream (the Unreal demo frames in the replay data chunks): demo frames ->
packets -> bunches -> actor channels -> replicated properties, decoded only for the few actors this app needs.
Everything else is skipped by its bit count. Modeled on Unreal.Core's ReplayReader (Shiqan/FortniteReplayDecompressor,
MIT) and on Unreal Engine's DemoNetDriver and DataChannel code. Standard library only.

What it gives:
- every PlayerState actor (one per player and bot): its NetGUID, Epic id (UniqueId), bot flags, team, place, kill
  score, in-game id (PlayerID), anonymous mode, outfit (a NetGUID that resolves to the outfit's asset name), every
  change of its knocked flag (bDBNO) with its time, and whether the player left the match;
- player names: Fortnite sends them as per-frame "external data" keyed by the PlayerState NetGUID;
- the GameState's RecorderPlayerState (the NetGUID of the PlayerState that recorded the replay) and Mnemonic;
- a Creative island's title;
- the asset paths of all NetGUIDs and the names of all property groups (the playlist is found among them).

Speed: the bunch header of every packet is read inline, without a bounds check per read. A read past the end of a
packet only makes the packet unusable, so reading on and checking the position once at the end of the header gives
the same result.
"""

from __future__ import annotations

import struct

from fortniterecap.replay_parser.replay_file import CHUNK_REPLAY_DATA, Reader, ReplayParseError, chunk_payload

_F32 = struct.Struct("<f").unpack_from
_I32 = struct.Struct("<i").unpack_from
_U64 = struct.Struct("<Q").unpack_from


# ---------------------------------------------------------------- bit reader

class BitReader:
    """LSB-first bit cursor. A read past `end` fails: err is set, pos goes to end and the read returns 0."""

    __slots__ = ("b", "pos", "end", "err")

    def __init__(self, buf, start_bit: int = 0, end_bit: int | None = None):
        self.b = buf
        self.pos = start_bit
        self.end = len(buf) * 8 if end_bit is None else end_bit
        self.err = False

    def fail(self) -> None:
        self.err = True
        self.pos = self.end

    def bit(self) -> int:
        p = self.pos
        if p >= self.end:
            self.err = True
            self.pos = self.end
            return 0
        self.pos = p + 1
        return (self.b[p >> 3] >> (p & 7)) & 1

    def bits(self, n: int) -> int:
        """n bits as an unsigned int."""
        if n <= 0:
            return 0
        p = self.pos
        if p + n > self.end:
            self.err = True
            self.pos = self.end
            return 0
        self.pos = p + n
        return (int.from_bytes(self.b[p >> 3:(p + n + 7) >> 3], "little") >> (p & 7)) & ((1 << n) - 1)

    def skip(self, n: int) -> None:
        if self.pos + n > self.end:
            self.fail()
            return
        self.pos += n

    def i32(self) -> int:
        v = self.bits(32)
        return v - 0x100000000 if v & 0x80000000 else v

    def serialized_int(self, max_value: int) -> int:
        """Unreal SerializeInt(Max): bits until value + mask >= max (exactly log2(max) bits for a power of two)."""
        if max_value > 0 and not max_value & (max_value - 1):
            return self.bits(max_value.bit_length() - 1)
        v = 0
        mask = 1
        while v + mask < max_value:
            if self.bit():
                v += mask
            if self.err:
                return 0
            mask *= 2
        return v

    def int_packed(self) -> int:
        v = 0
        sh = 0
        for _ in range(5):
            x = self.bits(8)
            if self.err:
                return 0
            v += (x >> 1) << sh
            if not x & 1:
                break
            sh += 7
        return v

    def bytes(self, n: int):
        p = self.pos
        if n < 0 or p + n * 8 > self.end:
            self.fail()
            return b""
        self.pos = p + n * 8
        i = p >> 3
        if not p & 7:
            return self.b[i:i + n]
        v = int.from_bytes(self.b[i:i + n + 1], "little") >> (p & 7)
        return (v & ((1 << (8 * n)) - 1)).to_bytes(n, "little")

    def fstring(self) -> str:
        n = self.i32()
        if self.err or n == 0:
            return ""
        if n < 0:
            if n < -4096:
                self.fail()
                return ""
            bs = self.bytes(-n * 2)
            return bytes(bs[:max(0, len(bs) - 2)]).decode("utf-16-le", "surrogatepass")
        if n > 8192:
            self.fail()
            return ""
        bs = self.bytes(n)
        return bytes(bs[:max(0, len(bs) - 1)]).decode("latin-1")

    def fname(self) -> str:
        if self.bit():
            return f"#{self.int_packed()}"  # an engine name by its index: none of them is read here
        s = self.fstring()
        self.i32()
        return s


def _bits_value(b, start: int, n: int) -> int:
    """n bits of b from bit `start`, as an int (LSB first)."""
    if n <= 0:
        return 0
    return (int.from_bytes(b[start >> 3:(start + n + 7) >> 3], "little") >> (start & 7)) & ((1 << n) - 1)


# ---------------------------------------------------------------- name helpers

def decode_name(s: str) -> str:
    """Fortnite hides human player names with a shift per character. The shift works
    on UTF-16 code units and keeps the low 16 bits of each."""
    raw = s.encode("utf-16-le", "surrogatepass")
    n = len(raw) // 2
    base = n % 4 * 3 % 8 + 1
    units = struct.unpack(f"<{n}H", raw)
    out = struct.pack(f"<{n}H", *[(u + (base + i) * 3 % 8) & 0xFFFF for i, u in enumerate(units)])
    return out.decode("utf-16-le", "surrogatepass")


def clean_path(path: str) -> str:
    """The short name of an object path: the text after the last '.', unless a '/' comes first."""
    for i in range(len(path) - 1, -1, -1):
        c = path[i]
        if c == ".":
            return path[i + 1:]
        if c == "/":
            return path
    return path[9:] if path.startswith("Default__") else path


def read_net_id(r: BitReader) -> str | None:
    """FUniqueNetIdRepl::NetSerialize: the id (hex for an encoded Epic id, else as sent; it can be ""), or None for
    an empty id."""
    flags = r.bits(8)
    if r.err:
        return None
    encoded = (flags & 1) != 0
    if encoded and (flags & 2):
        return None
    type_hash = (flags & 0xF8) >> 3
    if type_hash == 0:
        return None
    if type_hash == 31 and r.fstring() == "None":
        return None
    if encoded:
        n = r.bits(8)
        return bytes(r.bytes(n)).hex()
    return r.fstring()


# Properties decoded, by NetFieldExport name. Everything else is skipped by its bit count.
PS_FIELDS = {
    "UniqueId": "netid", "UniqueID": "netid", "BotUniqueId": "netid",
    "bIsABot": "bool", "bOnlySpectator": "bool", "bUsingAnonymousMode": "bool", "bDBNO": "bool",
    "bIsDisconnected": "bool", "TeamIndex": "enum", "Place": "int", "KillScore": "uint", "PlayerID": "int",
    # The outfit: a NetGUID whose path is its asset name (CID_..., Character_...). Its last value is kept, since an
    # outfit can start as a default one for a few seconds.
    "CachedLoadoutCharacterUngated": "object",
    # True once the player jumped from the battle bus. On the warm-up island the game can set it and clear it again
    # when the bus starts, so its last value is kept.
    "bHasEverSkydivedFromBus": "bool",
}
# Properties only a player's PlayerState sends: one that reads cleanly makes the actor a player state even when
# none of PS_FIELDS comes (a channel can open before its group is known as a PlayerState). Their values are not
# kept. "any" is a property whose read cannot fail. Other actors of a PlayerState's class (such as some of the
# match's characters) send none of them and so are not listed as players.
PS_PRESENCE_FIELDS = {
    "PlayerNamePrivate": "string", "EOSProductUserId": "string", "Platform": "string",
    "PartyOwnerUniqueId": "netid", "PlatformUniqueNetId": "netid", "FinisherOrDowner": "object",
    "TeamKillScore": "uint", "RebootCounter": "uint", "PlayerId": "int", "SeasonLevelUIDisplay": "int",
    "DeathServerTime": "any", "ServerTimeForRespawn": "any", "ResurrectionExpirationTime": "any",
    "bRespawningFromRespawnData": "any", "DeathCause": "any", "SquadId": "any",
}
# Mnemonic is first the playlist's name in lower case (or the island code in Creative) and later a fixed
# "universe_..." value, so its first non-empty value is kept.
GS_FIELDS = {"RecorderPlayerState": "object", "Mnemonic": "string"}

# A Creative island's own facts: a sub-object of one of the island's volume actors (an actor nothing else is read
# of), stably named ISLAND_INSTANCE_NAME, whose property group is ISLAND_GROUP_PATH. Link_Title is the island's title
# as the game shows it ("The Pit - Free For All"). It comes in the replay's first second, and only a Creative replay
# has the group, so it is looked for in the first ISLAND_SEARCH_S only: after that the actors nothing is read of are
# skipped again.
ISLAND_GROUP_PATH = "/Script/FortniteGame.ConcertRollbackComponent"
ISLAND_INSTANCE_NAME = "ConcertRollback"
ISLAND_FIELDS = {"Link_Title": "string"}
ISLAND_SEARCH_S = 30.0

WANTED = {"playerState": PS_FIELDS | PS_PRESENCE_FIELDS, "gameState": GS_FIELDS, "island": ISLAND_FIELDS}

# Limits on sizes the file gives, far above real replays (a property group has at most a few hundred properties, a
# merged partial bunch at most about 0.9 million bits): a damaged size must not take gigabytes or minutes.
MAX_GROUP_EXPORTS = 65536
MAX_PARTIAL_BITS = 8 * 1024 * 1024


def read_field(r: BitReader, kind: str):
    if kind == "netid":
        return read_net_id(r)
    if kind == "bool":
        return r.bit() == 1
    if kind == "enum":
        return r.bits(min(32, r.end - r.pos))
    if kind == "int":
        return r.i32()
    if kind == "uint":
        return r.bits(32)
    if kind == "object":
        return r.int_packed()
    if kind == "string":
        return r.fstring()
    return None  # "any": the value is not needed


# ---------------------------------------------------------------- the netstream walk

class _Group:
    """A property group (net field export group): a class's or struct's replicated properties, by handle."""

    __slots__ = ("clean", "exports", "kind")

    def __init__(self, path: str, num_exports: int):
        self.clean = clean_path(path)
        self.exports = [None] * num_exports  # property names by handle
        self.kind = None  # "playerState", "gameState" or None (not read)


class _Channel:
    __slots__ = ("index", "actor_guid", "group", "partial")

    def __init__(self, index: int):
        self.index = index
        self.actor_guid = None  # None until the channel's open bunch
        self.group = None
        self.partial = None  # [bits as int, bit count, open, reliable, keep]


def _int_packed_bytes(raw, p: int, end: int):
    """Byte-aligned SerializeIntPacked: returns (value, new position)."""
    v = 0
    shift = 0
    while True:
        if p >= end:
            raise ReplayParseError("read past end")
        x = raw[p]
        p += 1
        v += (x >> 1) << shift
        shift += 7
        if shift > 35:
            raise ReplayParseError("bad IntPacked")
        if not x & 1:
            return v, p


def read_netstream(buf, container: dict) -> dict:
    """Walk every replay data chunk of a parsed container (replay_file.parse_container). A chunk that cannot be
    decrypted, decompressed or read to its end is skipped from where it failed; the rest is still read."""
    h = container["header"]
    dh = container.get("demoHeader") or {}
    eng_ver = dh.get("engineNetworkVersion") or 0
    net_ver = dh.get("version") or 0
    flags = dh.get("flags") or 0
    has_level_streaming_fixes = (flags & 2) != 0
    has_game_specific_frame_data = (flags & 8) != 0
    has_partial_custom_exports_final_bit = eng_ver >= 36

    groups_by_path: dict = {}  # path name -> group
    groups_by_index: dict = {}  # path name index -> group
    guid_path: dict = {}  # NetGUID -> cleaned path name
    # The group of a NetGUID is the group with the longest clean name its path contains (the first one on a tie).
    # Memoized by path as (best group, its clean length, number of scan groups looked at): groups are only ever
    # added, so a later lookup only scans the groups added since.
    scan_groups: list = []  # (clean, group) for every group whose clean name does not end with ClassNetCache
    best_by_path: dict = {}
    channels: dict = {}
    external_names: dict = {}  # PlayerState NetGUID -> name
    player_states: dict = {}  # NetGUID -> {guid, dbno, left?, fields...}
    game_state = {"recorder": None, "mnemonic": None}
    island_title = None
    frame_time = 0.0

    def group(path_name: str, path_name_index: int, num_exports: int) -> _Group:
        if num_exports > MAX_GROUP_EXPORTS:
            raise ReplayParseError("bad property count")
        g = groups_by_path.get(path_name)
        if g is None:
            g = _Group(path_name, num_exports)
            groups_by_path[path_name] = g
            if not g.clean.endswith("ClassNetCache"):
                scan_groups.append((g.clean, g))
        elif num_exports > len(g.exports):
            g.exports.extend([None] * (num_exports - len(g.exports)))
        groups_by_index[path_name_index] = g
        return g

    def set_export(g, handle: int, name: str) -> None:
        """A property of a group. The properties tell what the group is: a PlayerState has a player id, the
        GameState names the recorder."""
        if g is None or handle >= len(g.exports):
            return
        g.exports[handle] = name
        if name in ("UniqueId", "UniqueID", "BotUniqueId"):
            g.kind = g.kind or "playerState"
        if name == "RecorderPlayerState":
            g.kind = "gameState"

    def group_for_guid(guid: int):
        path = guid_path.get(guid)
        if not path:
            return None
        memo = best_by_path.get(path)
        n = len(scan_groups)
        if memo is None:
            best, best_len, start = None, -1, 0
        else:
            best, best_len, start = memo
            if start == n:
                return best
        for i in range(start, n):
            clean, g = scan_groups[i]
            if len(clean) > best_len and clean in path:
                best, best_len = g, len(clean)
        best_by_path[path] = (best, best_len, n)
        return best

    # ---- byte-aligned frame parts: a read error raises and ends the chunk
    def read_net_field_export(r: Reader, g) -> None:
        if r.u8() == 0:
            return
        handle = r.int_packed()
        r.u32()  # checksum
        if eng_ver < 9:
            name = r.fstring()
            r.fstring()
        elif eng_ver < 10:
            name = r.fstring()
        elif r.u8() != 0:
            name = f"#{r.int_packed()}"  # an engine name by its index: none of them is read here
        else:
            name = r.fstring()
            r.i32()
        set_export(g, handle, name)

    def read_net_field_exports(r: Reader) -> None:
        n = r.int_packed()
        for _ in range(n):
            path_name_index = r.int_packed()
            is_exported = r.int_packed() == 1
            if is_exported:
                path_name = r.fstring()
                num_exports = r.int_packed()
                g = group(path_name, path_name_index, num_exports)
            else:
                g = groups_by_index.get(path_name_index)
            read_net_field_export(r, g)

    def load_object_bytes(r: Reader, exporting: bool, depth: int = 0) -> int:
        if depth > 16:
            return 0
        guid = r.int_packed()
        if guid == 0:
            return 0
        if guid == 1 or exporting:
            fl = r.u8()
            if fl & 1:
                load_object_bytes(r, True, depth + 1)
                path = r.fstring()
                if fl & 4:
                    r.u32()
                if exporting:
                    guid_path[guid] = clean_path(path)
        return guid

    def read_net_export_guids(r: Reader) -> None:
        n = r.int_packed()
        for _ in range(n):
            size = r.i32()
            if size < 0:
                raise ReplayParseError("bad export size")
            end = r.p + size
            try:
                load_object_bytes(Reader(r.b, r.p, end), True)
            except Exception:
                pass  # a malformed export is skipped
            r.p = end

    def read_external_data(r: Reader) -> None:
        while True:
            num_bits = r.int_packed()
            if num_bits == 0:
                return
            guid = r.int_packed()
            n_bytes = (num_bits + 7) >> 3
            data = r.bytes(n_bytes)
            # A player name record: [handle u8][unknown u8][is a player u8][FString]
            if n_bytes >= 7:
                try:
                    er = Reader(data)
                    er.u8()
                    er.u8()
                    is_player = er.u8() != 0
                    raw_name = er.fstring()
                    if er.at_end() and len(raw_name) > 0:
                        external_names[guid] = decode_name(raw_name) if is_player else raw_name
                except Exception:
                    pass  # not a name record

    # ---- bit level: NetGUID bunches, actor bunches
    def load_object_bits(r: BitReader, exporting: bool, depth: int = 0) -> int:
        if depth > 16:
            return 0
        guid = r.int_packed()
        if r.err or guid == 0:
            return 0
        if guid == 1 or exporting:
            fl = r.bits(8)
            if fl & 1:
                load_object_bits(r, True, depth + 1)
                path = r.fstring()
                if fl & 4:
                    r.bits(32)
                if exporting and not r.err:
                    guid_path[guid] = clean_path(path)
        return guid

    def receive_net_guid_bunch(r: BitReader) -> None:
        if r.bit():
            # Older layout: property groups inside a bunch.
            n = r.bits(32)
            i = 0
            while i < n and not r.err:
                path_name_index = r.int_packed()
                if r.bit():
                    path_name = r.fstring()
                    num_exports = r.bits(32)
                    g = group(path_name, path_name_index, num_exports)
                else:
                    g = groups_by_index.get(path_name_index)
                if r.bits(8) != 0:
                    handle = r.int_packed()
                    r.bits(32)  # checksum
                    set_export(g, handle, r.fname())
                i += 1
            return
        n = r.i32()
        if n < 0 or n > 2048:
            r.fail()
            return
        i = 0
        while i < n and not r.err:
            load_object_bits(r, True)
            i += 1

    def quantized_vector(r: BitReader) -> None:
        """ConditionallySerializeQuantizedVector: skipped, only its bit count matters."""
        if not r.bit():
            return
        quantize = eng_ver < 13 or r.bit()
        if quantize:
            if eng_ver >= 23 and eng_ver != 26:
                info = r.bits(7)  # serialized_int(1 << 7)
                comp = info & 63
                extra = info >> 6
                if comp > 0:
                    r.skip(comp * 3)
                elif extra == 0:
                    r.skip(96)
                else:
                    r.skip(192)
            else:
                nbits = r.serialized_int(24)
                max_value = 2 ** (nbits + 2)
                r.serialized_int(max_value)
                r.serialized_int(max_value)
                r.serialized_int(max_value)
        else:
            r.skip(192 if eng_ver >= 23 else 96)

    def ps_for(guid: int) -> dict:
        ps = player_states.get(guid)
        if ps is None:
            ps = {"guid": guid, "dbno": []}
            player_states[guid] = ps
        return ps

    def receive_properties(r: BitReader, g: _Group, ch: _Channel, kind: str) -> None:
        """One content block's replicated properties, for an actor or sub-object read as `kind`."""
        nonlocal island_title
        r.bit()  # property checksum flag
        want = WANTED[kind]
        exports = g.exports
        while True:
            if r.err or r.pos >= r.end:
                return
            handle = r.int_packed()
            if r.err or handle == 0:
                return
            handle -= 1
            if handle >= len(exports):
                return
            num_bits = r.int_packed()
            if r.err:
                return
            if num_bits == 0:
                continue
            if r.pos + num_bits > r.end:
                r.fail()
                return
            name = exports[handle]
            ftype = want.get(name) if name is not None else None
            if not ftype:
                r.pos += num_bits
                continue
            sub = BitReader(r.b, r.pos, r.pos + num_bits)
            r.pos += num_bits
            v = read_field(sub, ftype)
            if sub.err:
                continue
            if kind == "playerState":
                ps = ps_for(ch.actor_guid)
                if name in PS_FIELDS:
                    ps[name] = v
                    if name == "bDBNO":
                        ps["dbno"].append([frame_time, v])
                    elif name == "bIsDisconnected" and v:
                        ps["left"] = True
            elif kind == "gameState":
                if name == "RecorderPlayerState":
                    if v:
                        game_state["recorder"] = v
                elif not game_state["mnemonic"]:
                    game_state["mnemonic"] = v
            elif v and island_title is None:
                island_title = v

    def read_content_block_header(r: BitReader):
        """Returns (has a rep layout, is the actor's own block, deleted, sub-object NetGUID or None)."""
        has_rep_layout = r.bit()
        if r.bit():
            return has_rep_layout, True, False, None
        sub_guid = load_object_bits(r, False)
        if r.bit():  # stably named
            return has_rep_layout, False, False, sub_guid
        deleted = False
        serialize_class = True
        if eng_ver >= 30:
            if r.bit():
                deleted = True
                serialize_class = False
                r.bits(8)
        if serialize_class:
            deleted = load_object_bits(r, False) == 0  # the class NetGUID
        if deleted:
            return 0, False, True, sub_guid
        if eng_ver >= 18:
            actor_is_outer = r.pos >= r.end or r.bit()
            if not actor_is_outer:
                load_object_bits(r, False)
        return has_rep_layout, False, False, sub_guid

    def island_wanted() -> bool:
        """The island's title is still to come: a Creative replay (it has the island's group) that gave none yet,
        in its first ISLAND_SEARCH_S. Only then are the actors nothing else is read of looked at."""
        return island_title is None and frame_time <= ISLAND_SEARCH_S and ISLAND_GROUP_PATH in groups_by_path

    def process_bunch(r: BitReader, ch: _Channel, is_open, has_must_be_mapped) -> None:
        if has_must_be_mapped:
            n = r.bits(16)
            i = 0
            while i < n and not r.err:
                r.int_packed()
                i += 1
        if ch.actor_guid is None:
            if not is_open:
                return
            actor_guid = load_object_bits(r, False)
            ch.actor_guid = actor_guid
            ch.group = None
            if r.pos >= r.end and actor_guid % 2 == 0:
                ch.group = group_for_guid(actor_guid)
                return
            archetype = 0
            if actor_guid > 0 and actor_guid % 2 == 0:
                archetype = load_object_bits(r, False)
                if eng_ver >= 5:
                    load_object_bits(r, False)  # level
                quantized_vector(r)  # location
                if r.bit():  # rotation (short)
                    if r.bit():
                        r.bits(16)
                    if r.bit():
                        r.bits(16)
                    if r.bit():
                        r.bits(16)
                quantized_vector(r)  # scale
                quantized_vector(r)  # velocity
            ch.group = group_for_guid(archetype or actor_guid) or group_for_guid(actor_guid)
            if ch.group is not None and ch.group.kind == "playerState":
                ps_for(actor_guid)
            if (ch.group is None or not ch.group.kind) and not island_wanted():
                return  # not an actor this reader reads
            # Player controllers send a netPlayerIndex byte here; controllers are never read.
        g = ch.group
        read = g is not None and bool(g.kind)
        if not read and not island_wanted():
            return
        while r.pos < r.end and not r.err:
            has_rep_layout, is_actor, deleted, sub_guid = read_content_block_header(r)
            if r.err:
                return
            if deleted:
                continue
            payload = r.int_packed()
            if r.err or r.pos + payload > r.end:
                return
            end_pos = r.pos + payload
            if has_rep_layout and payload > 0:
                if is_actor:
                    if read:
                        receive_properties(BitReader(r.b, r.pos, end_pos), g, ch, g.kind)
                elif sub_guid and guid_path.get(sub_guid) == ISLAND_INSTANCE_NAME and island_wanted():
                    receive_properties(BitReader(r.b, r.pos, end_pos), groups_by_path[ISLAND_GROUP_PATH], ch,
                                       "island")
            r.pos = end_pos

    def close_channel(ch: _Channel, destroyed: bool) -> None:
        """A channel closed. A PlayerState whose channel closes as destroyed has left the match."""
        if destroyed and ch.actor_guid in player_states:
            player_states[ch.actor_guid]["left"] = True
        channels.pop(ch.index, None)

    def received_packet(b: bytes, end: int) -> None:
        """One packet: its bunches, in order. b is the packet, end its size in bits. A damaged bunch header ends
        the packet; a damaged bunch is skipped."""
        pos = 0
        while pos < end:
            # ---- the bunch header, read inline (see the module docstring for why there is no check per read)
            try:
                if eng_ver < 8:
                    pos += 1
                if (b[pos >> 3] >> (pos & 7)) & 1:  # control
                    pos += 1
                    is_open = (b[pos >> 3] >> (pos & 7)) & 1
                    pos += 1
                    close = (b[pos >> 3] >> (pos & 7)) & 1
                    pos += 1
                else:
                    pos += 1
                    is_open = close = 0
                destroyed = False  # the close reason is ChannelCloseReason::Destroyed (0)
                if eng_ver < 7:
                    if close:
                        pos += 1
                elif close:  # serialized_int(15): ChannelCloseReason::MAX
                    reason = (int.from_bytes(b[pos >> 3:(pos >> 3) + 2], "little") >> (pos & 7)) & 7
                    if reason < 7:
                        destroyed = reason == 0 and not (b[(pos + 3) >> 3] >> ((pos + 3) & 7)) & 1
                        pos += 4
                    else:
                        pos += 3
                pos += 1  # bIsReplicationPaused
                reliable = (b[pos >> 3] >> (pos & 7)) & 1
                pos += 1
                if eng_ver < 3:
                    hr = BitReader(b, pos, end)
                    ch_index = hr.serialized_int(10240)
                    if hr.err:
                        return
                    pos = hr.pos
                else:
                    ch_index = 0
                    sh = 0
                    for _ in range(5):
                        x = (int.from_bytes(b[pos >> 3:(pos >> 3) + 2], "little") >> (pos & 7)) & 0xFF
                        pos += 8
                        ch_index += (x >> 1) << sh
                        if not x & 1:
                            break
                        sh += 7
                has_exports = (b[pos >> 3] >> (pos & 7)) & 1
                pos += 1
                has_must_be_mapped = (b[pos >> 3] >> (pos & 7)) & 1
                pos += 1
                partial = (b[pos >> 3] >> (pos & 7)) & 1
                pos += 1
                if partial:
                    partial_initial = (b[pos >> 3] >> (pos & 7)) & 1
                    pos += 1
                    if has_partial_custom_exports_final_bit:
                        pos += 1
                    partial_final = (b[pos >> 3] >> (pos & 7)) & 1
                    pos += 1
                else:
                    partial_initial = partial_final = 0
                if eng_ver < 6:
                    pos += 3  # serialized_int(8)
                elif reliable or is_open:  # the channel name, an FName whose value is not needed
                    if (b[pos >> 3] >> (pos & 7)) & 1:
                        pos += 1
                        for _ in range(5):
                            x = (int.from_bytes(b[pos >> 3:(pos >> 3) + 2], "little") >> (pos & 7)) & 0xFF
                            pos += 8
                            if not x & 1:
                                break
                    else:
                        pos += 1
                        n = (int.from_bytes(b[pos >> 3:(pos >> 3) + 5], "little") >> (pos & 7)) & 0xFFFFFFFF
                        pos += 32
                        if n & 0x80000000:
                            n -= 0x100000000
                        if pos <= end and n != 0:
                            if n < -4096 or n > 8192:
                                return  # a bad string length: the packet is unusable
                            pos += (-n * 2 if n < 0 else n) * 8
                        pos += 32  # the FName number
                data_bits = (int.from_bytes(b[pos >> 3:(pos >> 3) + 3], "little") >> (pos & 7)) & 0x3FFF
                pos += 14  # serialized_int(MAX_PACKET_BITS)
            except IndexError:
                return
            if pos > end or pos + data_bits > end:
                return
            start = pos
            pos += data_bits
            br = None
            try:
                if has_exports:
                    br = BitReader(b, start, pos)
                    receive_net_guid_bunch(br)
                ch = channels.get(ch_index)
                if ch is None:
                    ch = _Channel(ch_index)
                    channels[ch_index] = ch
                if partial:
                    if partial_initial:
                        # The bits are kept only if the merged bunch can do anything: an unopened channel, or an
                        # opened one with a group (its kind can still be set). Opened without a group: only while
                        # the island's component is still to come, which sits on such an actor.
                        keep = ch.actor_guid is None or ch.group is not None or island_wanted()
                        value = _bits_value(b, start, data_bits) if (keep and not has_exports) else 0
                        ch.partial = [value, data_bits if (keep and not has_exports) else 0, is_open, reliable, keep]
                    elif ch.partial is not None and ch.partial[3] == reliable:
                        p = ch.partial
                        if not has_exports and data_bits > 0 and p[4]:
                            p[0] |= _bits_value(b, start, data_bits) << p[1]
                            p[1] += data_bits
                            if p[1] > MAX_PARTIAL_BITS:  # a bunch that never ends: drop it, its close still counts
                                p[0] = p[1] = 0
                                p[4] = False
                        if partial_final:
                            ch.partial = None
                            if p[4] and not (br is not None and br.err):
                                merged = BitReader(p[0].to_bytes((p[1] + 7) >> 3, "little"), 0, p[1])
                                process_bunch(merged, ch, p[2], has_must_be_mapped)
                            if close:
                                close_channel(ch, destroyed)
                else:
                    a = ch.actor_guid
                    if has_must_be_mapped or (a is None and is_open) or (
                            a is not None and ch.group is not None and ch.group.kind) or (
                            a is not None and island_wanted()):
                        if br is None:
                            br = BitReader(b, start, pos)
                        process_bunch(br, ch, is_open, has_must_be_mapped)
                    if close:
                        close_channel(ch, destroyed)
            except Exception:
                pass  # a damaged bunch is skipped

    def read_frames(raw) -> None:
        """Every demo frame of one decompressed replay data chunk."""
        nonlocal frame_time
        end = len(raw)
        p = 0
        while p < end:
            if net_ver >= 6:
                if p + 4 > end:
                    raise ReplayParseError("read past end")
                p += 4  # current level index
            if p + 4 > end:
                raise ReplayParseError("read past end")
            frame_time = _F32(raw, p)[0]
            p += 4
            if net_ver >= 10:
                if p < end and raw[p] == 0:
                    p += 1
                else:
                    r = Reader(raw, p)
                    read_net_field_exports(r)
                    p = r.p
                if p < end and raw[p] == 0:
                    p += 1
                else:
                    r = Reader(raw, p)
                    read_net_export_guids(r)
                    p = r.p
            if p < end and raw[p] == 0:
                p += 1  # no streaming levels
            else:
                r = Reader(raw, p)
                n = r.int_packed()
                for _ in range(n):
                    if has_level_streaming_fixes:
                        r.fstring()
                    else:
                        r.fstring()
                        r.fstring()
                        r.skip(4 * 10)
                p = r.p
            if has_level_streaming_fixes:
                if p + 8 > end:
                    raise ReplayParseError("read past end")
                p += 8
            if p < end and raw[p] == 0:
                p += 1  # no external data
            else:
                r = Reader(raw, p)
                read_external_data(r)
                p = r.p
            if has_game_specific_frame_data:
                if p + 8 > end:
                    raise ReplayParseError("read past end")
                skip = _U64(raw, p)[0]
                p += 8
                if skip > 0:
                    if p + skip > end:
                        raise ReplayParseError("read past end")
                    p += skip
            while True:
                if has_level_streaming_fixes:
                    if p < end and not raw[p] & 1:
                        p += 1  # seen level index, one byte
                    else:
                        _v, p = _int_packed_bytes(raw, p, end)
                if p + 4 > end:
                    raise ReplayParseError("read past end")
                size = _I32(raw, p)[0]
                p += 4
                if size == 0:
                    break
                if size < 0 or size > 2048:
                    raise ReplayParseError(f"bad packet size {size}")
                if p + size > end:
                    raise ReplayParseError("read past end")
                data = raw[p:p + size]
                p += size
                last = data[-1]
                if last == 0:
                    continue  # no end marker: an unusable packet
                received_packet(data, (size - 1) * 8 + last.bit_length() - 1)

    for c in container["chunks"]:
        if c["type"] != CHUNK_REPLAY_DATA:
            continue
        try:
            read_frames(bytes(chunk_payload(buf, h, c)))
        except Exception:
            pass  # a damaged chunk: what was read before the damage is kept

    return {"playerStates": player_states, "externalNames": external_names, "recorder": game_state["recorder"],
            "mnemonic": game_state["mnemonic"] or None, "islandTitle": island_title, "groupPaths": list(groups_by_path),
            "guidPath": guid_path}
