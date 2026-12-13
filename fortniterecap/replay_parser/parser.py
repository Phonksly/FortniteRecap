"""
The parser's two entry points: parse_replay reads one finished replay into a plain dict of what the app shows,
peek_header reads only the plain file header (for example to learn whether Fortnite still records the file).

A replay that Fortnite still records ("isLive" in its header) is refused right after the plain file header, before
anything is decrypted: its payload must not be read before the match ends.
"""

from __future__ import annotations

import itertools
import math
import os
import re

from fortniterecap.replay_parser.netstream import read_netstream
from fortniterecap.replay_parser.replay_file import ReplayParseError, parse_container, parse_file_header

# Raised when a parser change changes results, so the cache reads every replay again.
PARSER_VERSION = 2

_EPIC_ID = re.compile(r"[0-9a-f]{32}")
# The game features a match loaded, as the demo header's game specific data names them. re.A keeps the
# case-insensitive match to ASCII letters.
_FIGMENT = re.compile(r"FigmentRoot", re.I | re.A)
_CREATIVE_META = re.compile(r"VKPlayMinimumRoot|UEFNMetaData", re.I | re.A)
_BR_ROOT = re.compile(r"/BRRoot", re.I | re.A)
_CREATIVE_ROOT = re.compile(r"CreativeRoot", re.I | re.A)
# Reload's own game feature, which its replays name since Fortnite 44.00 (2026-12-05) where they named BRRoot before.
_RELOAD_ROOT = re.compile(r"BlastBerryRoot", re.I | re.A)
# The playlist asset among the NetGUID paths and property group names.
_PLAYLIST_PATH = re.compile(r"/Playlists/(?:[^/]+/)*(Playlist_[A-Za-z0-9_]+)$")


def _detect_mode(game_specific_data) -> str:
    """The mode from the game features the match loaded: "OG", "Creative", "Reload", "Battle Royale" or "Unknown".
    Older Reload replays load both the Battle Royale and the Creative feature."""
    gsd = "|".join(game_specific_data or [])
    if _FIGMENT.search(gsd):
        return "OG"
    if _CREATIVE_META.search(gsd):
        return "Creative"
    br = bool(_BR_ROOT.search(gsd))
    creative = bool(_CREATIVE_ROOT.search(gsd))
    if _RELOAD_ROOT.search(gsd):
        return "Reload"
    if br and creative:
        return "Reload"
    if br:
        return "Battle Royale"
    if creative:
        return "Creative"
    return "Unknown"


def _find_playlist(paths, mnemonic: str | None) -> str | None:
    """The playlist name (Playlist_NoBuildBR_Squad) among a replay's asset paths. Several different names: the one
    the GameState's Mnemonic names (it is the playlist's name in lower case), else None."""
    names = {m.group(1) for m in map(_PLAYLIST_PATH.search, paths) if m}
    if len(names) == 1:
        return names.pop()
    if mnemonic:
        named = [n for n in names if n.lower() == str(mnemonic).lower()]
        if len(named) == 1:
            return named[0]
    return None


def peek_header(path) -> dict:
    """The plain file header only (the first 4 KB): {"lengthMs", "isLive"}. Safe on a file Fortnite still records;
    never returns the key."""
    with open(path, "rb") as f:
        h = parse_file_header(f.read(4096))
    return {"lengthMs": h["lengthMs"], "isLive": h["isLive"]}


def _finite(t: float) -> float | None:
    return t if math.isfinite(t) else None


def parse_replay(path) -> dict:
    """
    Read one finished replay. Raises ReplayParseError for a file that is still recorded, changes while it is read,
    is cut short, is not a replay, or in which the player who recorded it cannot be found (without them neither
    list of the window can be made). The result:

    - "header": {"lengthMs", "startLocal"} (the start as the PC's local wall clock, an ISO string without a zone);
    - "mode" (_detect_mode), "playlist" (the playlist's asset name or None), "islandTitle" (a Creative island's
      title as the game shows it, or None);
    - "owner": {"id", "jumped"}: the Epic id of the player who recorded the replay, and whether they jumped from
      the battle bus (the last value of their jump flag; False when the replay never sets it);
    - "team": {"placement"} and "stats": {"elims"}: the recording player's own end-of-match events, or None;
    - "elims": every elimination and knock in time order: {"t" (seconds from the start), "knocked", "victim",
      "killer"}, each player as {"id" (Epic id or None), "name", "bot"};
    - "players": every player and bot: {"id", "name", "bot", "team", "place", "pid", "anon", "skin", "left",
      "dbno"}. "team", "place", "pid" (the in-game player id, the N of "Anonymous[N]") and "anon" (anonymous mode)
      only when the replay has them; "skin" the outfit's asset name; "left" they left the match; "dbno" every
      change of their knocked flag, [[t, knocked], ...]. A player the replay names only in an elimination has
      just "id", "name" and "bot".
    """
    path = str(path)
    st0 = os.stat(path)
    with open(path, "rb") as f:
        # The live flag first: a replay the game still records is not read past its header.
        if parse_file_header(f.read(4096))["isLive"]:
            raise ReplayParseError("replay is still being recorded")
        f.seek(0)
        buf = f.read()
    st = os.stat(path)
    if st.st_size != len(buf) or st.st_mtime_ns != st0.st_mtime_ns:
        raise ReplayParseError("replay changed while reading (still being written?)")

    c = parse_container(buf)
    h = c["header"]
    dh = c["demoHeader"]
    if not dh:
        raise ReplayParseError("replay has no header chunk")
    stats_elims = c["statsElims"]
    placement = c["placement"]

    ns = read_netstream(buf, c)
    ps_by_id: dict = {}  # Epic id -> player state
    ps_by_guid: dict = {}  # PlayerState NetGUID -> player state

    for ps in ns["playerStates"].values():
        if ps.get("bOnlySpectator"):
            continue
        net_id = ps["UniqueID"] if "UniqueID" in ps else ps.get("UniqueId")
        epic_id = net_id if net_id and _EPIC_ID.fullmatch(net_id) else None
        ps["_id"] = epic_id
        ps["_bot"] = ps.get("bIsABot") is True or ps.get("BotUniqueId") is not None
        name = ns["externalNames"].get(ps["guid"])
        ps["_name"] = (name.strip(" ") or None) if name else None
        ps_by_guid[ps["guid"]] = ps
        if epic_id and epic_id not in ps_by_id:
            ps_by_id[epic_id] = ps

    def ref(p: dict) -> dict:
        if p["type"] == "player":
            ps = ps_by_id.get(p["id"])
            return {"id": p["id"], "name": ps["_name"] if ps else None, "bot": ps["_bot"] if ps else False}
        if p["type"] == "namedBot":
            return {"id": None, "name": p["id"] or None, "bot": True}
        return {"id": None, "name": None, "bot": p["type"] == "bot"}

    elims = [{"t": start_ms / 1000, "killer": ref(e["eliminator"]), "victim": ref(e["eliminated"]),
              "knocked": e["knocked"]} for start_ms, e in sorted(c["elims"], key=lambda x: x[0])]

    # ---- players: every player state with an id, a name or the bot flag, once; then players only the eliminations
    # name
    guid_paths = ns["guidPath"]
    players = []
    seen = set()
    for ps in ps_by_guid.values():
        if not ps["_id"] and not ps["_name"] and not ps["_bot"]:
            continue
        key = ps["_id"] or f"guid:{ps['guid']}"
        if key in seen:
            continue
        seen.add(key)
        player = {"id": ps["_id"], "name": ps["_name"], "bot": ps["_bot"]}
        for out_key, field in (("anon", "bUsingAnonymousMode"), ("team", "TeamIndex"), ("pid", "PlayerID"),
                               ("place", "Place")):
            if field in ps:
                player[out_key] = ps[field]
        player["skin"] = guid_paths.get(ps.get("CachedLoadoutCharacterUngated")) or None
        player["left"] = ps.get("left", False)
        player["dbno"] = [[_finite(t), v] for t, v in ps["dbno"]]
        players.append(player)
    for e in elims:
        for p in (e["killer"], e["victim"]):
            if p["id"] and p["id"] not in seen:
                seen.add(p["id"])
                players.append({"id": p["id"], "name": p["name"], "bot": p["bot"]})

    # ---- the recorder (the player who recorded the replay): the GameState's RecorderPlayerState, else the only player
    # whose kill score and place equal the recording player's own match stats (needs at least one elimination)
    recorder_id = None
    if ns["recorder"]:
        ps = ps_by_guid.get(ns["recorder"])
        recorder_id = ps.get("_id") if ps else None
    if not recorder_id and stats_elims:
        cands = [ps for ps in ps_by_guid.values()
                 if not ps["_bot"] and ps["_id"] and (ps.get("KillScore") or 0) == stats_elims
                 and (placement is None or ("Place" in ps and ps["Place"] == placement))]
        if len(cands) == 1:
            recorder_id = cands[0]["_id"]
    if not recorder_id:
        raise ReplayParseError("the player who recorded the replay was not found")
    jumped = any(ps.get("bHasEverSkydivedFromBus") is True for ps in ps_by_guid.values() if ps["_id"] == recorder_id)

    return {
        "header": {"lengthMs": h["lengthMs"], "startLocal": h["startLocal"]},
        "mode": _detect_mode(dh.get("gameSpecificData")),
        "playlist": _find_playlist(itertools.chain(ns["guidPath"].values(), ns["groupPaths"]), ns["mnemonic"]),
        "islandTitle": ns["islandTitle"] or None,
        "owner": {"id": recorder_id, "jumped": jumped},
        "team": {"placement": placement} if placement is not None else None,
        "stats": {"elims": stats_elims} if stats_elims is not None else None,
        "elims": elims,
        "players": players,
    }
