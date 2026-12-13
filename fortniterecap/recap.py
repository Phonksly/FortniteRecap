"""
The match as the window shows it, built from one parse result (``replay_parser.parse_replay``): the parts of its
name, the place, the game's kill count, the players the user eliminated and the players who eliminated the user.
"The user" is the player who recorded the replay (the parse result's ``owner`` key).

Who gets an elimination follows the game, not the replay's elimination list. The list names the player who
finished someone off; the game credits the last player who knocked them, also when they bled out, unless the victim
was revived in between or knocked themselves (a fall, the storm). Players are matched by their Epic id, bots too
(bots usually carry one in replays); a player without an id is matched by name.

The replay can also miss an elimination: when the user knocks a player whose team is then wiped out away from the
user, it may hold the knock but no elimination of that player. Such a knock counts for the user only when the game's
own kill count says the list is short (``_unfinished_knocks``).

Pure functions: no files, no clock. The result is data, never finished text (``labels.py`` makes the words).
"""
from __future__ import annotations

from typing import Iterable, Optional

# A victim back on their feet (bDBNO false) more than this long before their elimination was revived after the
# knock. bDBNO also turns false at the elimination itself, at or just after its time.
REVIVE_MARGIN_S = 0.5

# Words in the playlist's asset name, lower case (Playlist_NoBuildBR_Habanero_Solo).
RANKED_WORD = "habanero"
ZERO_BUILD_WORD = "nobuild"
TEAM_SIZE_WORDS = (("solo", "Solo"), ("duo", "Duo"), ("trio", "Trio"), ("squad", "Squad"))
TOURNAMENT_WORDS = ("tournament", "showdown")
FIRST_PERSON_WORD = "brotherbouquet"  # Battle Royale's first-person playlists: Playlist_BrotherBouquet_NoBuild_Duo

# The modes of Epic's own matches (ranked and tournaments are among them). A match the user left before the battle
# bus is hidden only in these, never on a Creative island.
OWN_MODES = ("Battle Royale", "Reload", "OG")
# A player who never jumps is dropped from the bus at the end of its route, so a match that lasted longer than this
# was not left before the jump, whatever the flag says.
LEFT_BEFORE_THE_BUS_MAX_S = 300.0

PlayerKey = tuple[str, str]


def _key(ref: Optional[dict]) -> Optional[PlayerKey]:
    """How a player is matched across the parse result: ("id", id) for anyone with an id, bots too; else
    ("bot", name) for a bot or ("name", name); None with neither."""
    if not ref:
        return None
    if ref.get("id"):
        return ("id", ref["id"])
    if ref.get("name"):
        return ("bot" if ref.get("bot") else "name", ref["name"])
    return None


def _revive_times(players: Iterable[dict]) -> dict[PlayerKey, list[float]]:
    """The moments each player was back on their feet, from the parser's "dbno": [[time, bDBNO], ...]."""
    ups_by_player: dict[PlayerKey, list[float]] = {}
    for player in players:
        key = _key(player)
        if key is None:
            continue
        ups = [t for t, down in player.get("dbno") or () if down is False and isinstance(t, (int, float))]
        if ups:
            ups_by_player.setdefault(key, []).extend(ups)
    return ups_by_player


def _credited(elims: Iterable[dict], revives: dict[PlayerKey, list[float]]) -> list[tuple[Optional[PlayerKey], dict]]:
    """
    Every elimination (not a knock), oldest first, with the player the game credits: [(credited key, elimination)].
    The credit goes to the last player who knocked the victim since the victim's previous elimination, else to the
    finisher. A knock the victim got up from before the elimination does not count, and neither does a knock by
    the victim's own fall or the storm (the replay names the victim as its knocker): then the finisher gets it.
    """
    last_knock: dict[PlayerKey, tuple[Optional[PlayerKey], float]] = {}  # victim -> (knocker, time)
    credited = []
    for elim in sorted(elims, key=lambda e: e.get("t") or 0.0):
        victim = _key(elim.get("victim"))
        if victim is None:
            continue
        finisher = _key(elim.get("killer"))
        t = elim.get("t") or 0.0
        if elim.get("knocked"):
            last_knock[victim] = (finisher, t)
            continue
        knock = last_knock.pop(victim, None)
        if knock is not None and any(knock[1] < up < t - REVIVE_MARGIN_S for up in revives.get(victim, ())):
            knock = None
        knocker = knock[0] if knock is not None and knock[0] != victim else None
        credited.append((knocker or finisher, elim))
    return credited


def _is_teammate(player: dict, user_row: dict) -> bool:
    """A player on the user's team (``user_row`` is the user's own entry of the player list). Teammates share the
    place; a Creative island can put opponents on the user's team number with places of their own."""
    team = user_row.get("team")
    return team is not None and player.get("team") == team and player.get("place") in (None, user_row.get("place"))


def _unfinished_knocks(elims: Iterable[dict], players: list[dict], by_key: dict[PlayerKey, dict],
                       revives: dict[PlayerKey, list[float]], user: PlayerKey, user_row: dict) -> list[dict]:
    """
    The user's knocks that the replay never finishes: the knocked player has no elimination after the knock, never
    got up again, is not on the user's team, and their team is out of the match (they left, or they or a teammate
    has a place). This is a team wiped out away from the user: the game counts the elimination, the replay holds
    only the knock.
    """
    last_knock: dict[PlayerKey, dict] = {}  # victim -> their last knock with no elimination after it
    for elim in sorted(elims, key=lambda e: e.get("t") or 0.0):
        victim = _key(elim.get("victim"))
        if victim is None:
            continue
        if elim.get("knocked"):
            last_knock[victim] = elim
        else:
            last_knock.pop(victim, None)
    knocks = []
    for victim, knock in last_knock.items():
        player = by_key.get(victim)
        t = knock.get("t") or 0.0
        if (player is None or victim == user or _key(knock.get("killer")) != user
                or _is_teammate(player, user_row) or any(up > t for up in revives.get(victim, ()))):
            continue
        team = player.get("team")
        if player.get("left") or player.get("place") is not None or (
                team is not None and any(p.get("team") == team and p.get("place") is not None for p in players)):
            knocks.append(knock)
    return knocks


def _team_places(players: list[dict], user_team: object, user_place: Optional[int]) -> dict[object, Optional[int]]:
    """{team: its place}: the best (lowest) place of its members; the user's team has the match's placement. A team
    still in the match when the replay ended has None."""
    places: dict[object, Optional[int]] = {}
    still_in = set()
    for player in players:
        team, place = player.get("team"), player.get("place")
        if team is not None and place is not None:
            places[team] = min(place, places.get(team, place))
        elif team is not None and not player.get("left"):
            still_in.add(team)
    for team in still_in:
        places[team] = None
    if user_team is not None and user_place is not None:
        places[user_team] = user_place
    return places


def _match_eliminations(elims: list[dict], players: list[dict], user_team: object,
                        user_place: Optional[int]) -> list[dict]:
    """The eliminations of the match itself. A winner who leaves after every other team is out gets an elimination
    credited to the last player who hit them; the game does not count it, so it is dropped."""
    winners = {team for team, place in _team_places(players, user_team, user_place).items() if place == 1}
    if not winners:
        return elims
    team_of = {_key(p): p.get("team") for p in players}
    of_winner = [team_of.get(_key(e.get("victim"))) in winners for e in elims]
    end = max((e.get("t") or 0.0 for e, won in zip(elims, of_winner) if not won and not e.get("knocked")),
              default=None)
    if end is None:
        return elims
    return [e for e, won in zip(elims, of_winner) if not (won and (e.get("t") or 0.0) > end)]


def name_parts(playlist: Optional[str]) -> dict:
    """The parts of the match's name that come from the playlist's asset name. Several team size words: None. The
    cache uses it too: a cache entry saved before a part existed gets that part from its saved playlist."""
    name = (playlist or "").lower()
    sizes = {size for word, size in TEAM_SIZE_WORDS if word in name}
    return {
        "tournament": any(word in name for word in TOURNAMENT_WORDS),
        "ranked": RANKED_WORD in name,
        "zeroBuild": ZERO_BUILD_WORD in name,
        "teamSize": sizes.pop() if len(sizes) == 1 else None,
        "firstPerson": FIRST_PERSON_WORD in name,
    }


def left_before_the_bus(match: dict) -> bool:
    """True for a match the user left before they jumped from the battle bus (on the warm-up island or on the bus):
    the window does not list it. Only when everything agrees: one of Epic's own modes, the user never jumped, no
    place and no end-of-match stats (the game writes them for a player who played), nobody in either list, and a
    short match. ``jumped`` None (not known) keeps the match."""
    return (match.get("mode") in OWN_MODES and match.get("jumped") is False and match.get("placement") is None
            and match.get("gameKills") is None and not match.get("eliminated") and not match.get("eliminatedBy")
            and (match.get("lengthS") or 0.0) < LEFT_BEFORE_THE_BUS_MAX_S)


def _row(ref: Optional[dict], players: dict[PlayerKey, dict], t: float) -> dict:
    """One player row. The PlayerState's data wins over the elimination's reference. name None: the replay has no
    name for them. epicId is None for a bot (no Fortnite Tracker page)."""
    player = players.get(_key(ref), {})
    ref = ref or {}
    bot = bool(ref.get("bot") or player.get("bot"))
    pid = player.get("pid")
    return {
        "t": t,
        "name": player.get("name") or ref.get("name"),
        "anonymousLabel": f"Anonymous[{pid}]" if player.get("anon") and pid is not None else None,
        "skin": player.get("skin"),
        "bot": bot,
        "epicId": None if bot else ref.get("id"),
    }


def build_recap(result: dict) -> dict:
    """
    The match of one parse result, with exactly the keys the cache stores. "eliminated": every player the game
    credits the user with (bots too; a player eliminated twice in Reload is two rows), plus the user's unfinished
    knocks when the game's count is higher than the list by at least their number (the row's time is the knock's).
    "eliminatedBy": every player credited with eliminating the user; an elimination by no player (the storm, a fall,
    leaving) is left out. Both lists are newest first: the top row is the one the user looks for first.
    """
    players = list(result.get("players") or [])
    by_key: dict[PlayerKey, dict] = {}
    for player in players:
        key = _key(player)
        if key is not None:
            by_key.setdefault(key, player)
    user_id = (result.get("owner") or {}).get("id")
    user = ("id", user_id) if user_id else None
    user_row = by_key.get(user, {}) if user is not None else {}
    placement = (result.get("team") or {}).get("placement")
    all_elims = list(result.get("elims") or [])
    elims = _match_eliminations(all_elims, players, user_row.get("team"), placement)
    revives = _revive_times(players)
    stats = result.get("stats")
    game_kills = stats.get("elims") if stats is not None else None

    eliminated, eliminated_by = [], []
    if user is not None:
        for credit, elim in _credited(elims, revives):
            victim = _key(elim.get("victim"))
            t = elim.get("t") or 0.0
            if credit == user and victim != user:
                # A teammate who left or went out by themselves: the game counts no elimination.
                if _is_teammate(by_key.get(victim, {}), user_row):
                    continue
                eliminated.append(_row(elim.get("victim"), by_key, t))
            elif victim == user and credit is not None and credit != user:
                ref = next(r for e in elims for r in (e.get("killer"), e.get("victim")) if _key(r) == credit)
                eliminated_by.append(_row(ref, by_key, t))
        short = game_kills - len(eliminated) if game_kills is not None else 0
        if short > 0:
            knocks = _unfinished_knocks(all_elims, players, by_key, revives, user, user_row)
            if len(knocks) <= short:
                eliminated += [_row(k.get("victim"), by_key, k.get("t") or 0.0) for k in knocks]
                eliminated.sort(key=lambda row: row["t"])

    header = result.get("header") or {}
    return {
        "startLocal": header.get("startLocal"),
        "lengthS": (header.get("lengthMs") or 0) / 1000,
        "mode": result.get("mode"),
        "playlist": result.get("playlist"),
        "islandTitle": result.get("islandTitle"),
        **name_parts(result.get("playlist")),
        "placement": placement if placement is not None else user_row.get("place"),
        "jumped": (result.get("owner") or {}).get("jumped"),
        "gameKills": game_kills,
        "eliminated": eliminated[::-1],
        "eliminatedBy": eliminated_by[::-1],
    }
