"""Who gets an elimination: the credit rule of recap.build_recap, on hand-made parse results with invented players."""

from fortniterecap.recap import build_recap

ME = "a" * 32
FOX = "b" * 32
OWL = "c" * 32
ELK = "d" * 32
MATE = "e" * 32


def ref(epic_id, name, bot=False):
    """A player as an elimination names them."""
    return {"id": epic_id, "name": name, "bot": bot}


def player(epic_id, name, team, **fields):
    """A player of the parse result's player list."""
    return {"id": epic_id, "name": name, "bot": False, "team": team, "left": False, "anon": False,
            "pid": None, "skin": None, "dbno": [], **fields}


def elim(t, victim, killer, knocked=False):
    """One entry of the replay's elimination list (a knock when knocked is True)."""
    return {"t": t, "knocked": knocked, "victim": victim, "killer": killer}


def result(elims, players, placement=None, stats_elims=None):
    """A parse result with only the fields build_recap reads; the user is ME, on team 3."""
    return {
        "header": {"startLocal": "2026-01-01T12:00:00", "lengthMs": 1_200_000},
        "mode": "Battle Royale",
        "playlist": "Playlist_NoBuildBR_Solo",
        "islandTitle": None,
        "owner": {"id": ME},
        "team": {"placement": placement},
        "stats": None if stats_elims is None else {"elims": stats_elims},
        "elims": elims,
        "players": players,
    }


def names(rows):
    return [r["name"] for r in rows]


PLAYERS = [player(ME, "TestUser", 3), player(FOX, "FoxPlayer", 7), player(OWL, "OwlPlayer", 8),
           player(ELK, "ElkPlayer", 9)]
R_ME, R_FOX, R_OWL, R_ELK = (ref(p["id"], p["name"]) for p in PLAYERS)


def test_finisher_gets_credit_without_a_knock():
    match = build_recap(result([elim(100.0, R_FOX, R_ME)], PLAYERS))
    assert names(match["eliminated"]) == ["FoxPlayer"]
    assert match["eliminatedBy"] == []


def test_knock_that_bleeds_out_goes_to_the_knocker():
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(130.0, R_FOX, R_FOX)]
    assert names(build_recap(result(elims, PLAYERS))["eliminated"]) == ["FoxPlayer"]


def test_knock_finished_by_another_player_goes_to_the_knocker():
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(110.0, R_FOX, R_OWL)]
    assert names(build_recap(result(elims, PLAYERS))["eliminated"]) == ["FoxPlayer"]
    elims = [elim(100.0, R_ME, R_OWL, knocked=True), elim(110.0, R_ME, R_ELK)]
    assert names(build_recap(result(elims, PLAYERS))["eliminatedBy"]) == ["OwlPlayer"]


def test_revive_cancels_the_knock():
    fox_revived = [player(FOX, "FoxPlayer", 7, dbno=[[100.0, True], [120.0, False]])] + PLAYERS[2:]
    players = [PLAYERS[0]] + fox_revived
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(200.0, R_FOX, R_OWL)]
    match = build_recap(result(elims, players))
    assert match["eliminated"] == []


def test_getting_up_at_the_elimination_itself_is_no_revive():
    # bDBNO turns false at the elimination: within the margin it is not a revive.
    players = [PLAYERS[0], player(FOX, "FoxPlayer", 7, dbno=[[100.0, True], [129.8, False]])] + PLAYERS[2:]
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(130.0, R_FOX, R_OWL)]
    assert names(build_recap(result(elims, players))["eliminated"]) == ["FoxPlayer"]


def test_self_knock_takes_no_credit():
    # FoxPlayer falls and knocks themselves; the user finishes them.
    elims = [elim(100.0, R_FOX, R_FOX, knocked=True), elim(105.0, R_FOX, R_ME)]
    assert names(build_recap(result(elims, PLAYERS))["eliminated"]) == ["FoxPlayer"]


def test_elimination_by_no_player_is_left_out():
    # The user knocks themselves (a fall), then the storm: no player is credited.
    elims = [elim(100.0, R_ME, R_ME, knocked=True), elim(110.0, R_ME, None)]
    assert build_recap(result(elims, PLAYERS))["eliminatedBy"] == []
    assert build_recap(result([elim(50.0, R_ME, None)], PLAYERS))["eliminatedBy"] == []


def test_teammate_is_no_elimination():
    players = PLAYERS + [player(MATE, "MatePlayer", 3)]
    elims = [elim(100.0, ref(MATE, "MatePlayer"), R_ME, knocked=True), elim(110.0, ref(MATE, "MatePlayer"), None)]
    assert build_recap(result(elims, players))["eliminated"] == []


def test_opponent_on_the_users_team_number_with_another_place_counts():
    # Some Creative islands give every player the user's team number; teammates would share the place.
    players = [player(ME, "TestUser", 3, place=1), player(FOX, "FoxPlayer", 3, place=2, left=True)]
    elims = [elim(100.0, R_FOX, R_ME), elim(200.0, R_FOX, R_ME)]
    assert names(build_recap(result(elims, players))["eliminated"]) == ["FoxPlayer", "FoxPlayer"]


def test_two_eliminations_of_one_player_in_reload():
    elims = [elim(100.0, R_FOX, R_ME), elim(400.0, R_FOX, R_ME, knocked=True), elim(410.0, R_FOX, R_FOX),
             elim(300.0, R_ME, R_FOX), elim(600.0, R_ME, R_FOX)]
    match = build_recap(result(elims, PLAYERS))
    assert [(r["name"], r["t"]) for r in match["eliminated"]] == [("FoxPlayer", 410.0), ("FoxPlayer", 100.0)]
    assert [(r["name"], r["t"]) for r in match["eliminatedBy"]] == [("FoxPlayer", 600.0), ("FoxPlayer", 300.0)]


def test_old_knock_does_not_carry_over_to_the_next_elimination():
    # Reload: the user's knock belongs to FoxPlayer's first elimination only.
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(105.0, R_FOX, R_OWL), elim(300.0, R_FOX, R_ELK)]
    assert [r["t"] for r in build_recap(result(elims, PLAYERS))["eliminated"]] == [105.0]


def test_winner_who_leaves_after_the_end_is_not_counted():
    # ElkPlayer's team wins; after the last other elimination ElkPlayer leaves, and the replay credits the user,
    # who hit them last. The game does not count it.
    players = PLAYERS[:3] + [player(ELK, "ElkPlayer", 9, place=1)]
    elims = [elim(100.0, R_FOX, R_ME), elim(500.0, R_ME, R_ELK), elim(560.0, R_ELK, R_ME)]
    match = build_recap(result(elims, players, placement=2))
    assert names(match["eliminated"]) == ["FoxPlayer"]
    assert names(match["eliminatedBy"]) == ["ElkPlayer"]


def test_user_who_wins_and_leaves_is_not_eliminated():
    elims = [elim(100.0, R_FOX, R_ME), elim(500.0, R_OWL, R_ME), elim(530.0, R_ME, R_ELK)]
    match = build_recap(result(elims, PLAYERS, placement=1))
    assert names(match["eliminated"]) == ["OwlPlayer", "FoxPlayer"]
    assert match["eliminatedBy"] == []


def test_winner_eliminated_before_the_end_still_counts():
    # A winner's teammate eliminated during the match is a real elimination.
    players = PLAYERS[:3] + [player(ELK, "ElkPlayer", 9, place=1), player(MATE, "MatePlayer", 9, place=1)]
    elims = [elim(100.0, ref(MATE, "MatePlayer"), R_ME), elim(500.0, R_FOX, R_ELK)]
    match = build_recap(result(elims, players, placement=2))
    assert names(match["eliminated"]) == ["MatePlayer"]


# --- unfinished knocks: the user knocks a player whose team is then wiped out away from the user, so the replay
# holds the knock and no elimination of them. ---

def unfinished(fox_fields=None, more_players=(), stats_elims=2, more_elims=()):
    """The user eliminates OwlPlayer at 200 s and knocks FoxPlayer at 100 s; FoxPlayer is never finished in the
    replay and, unless changed, leaves while down."""
    fox = player(FOX, "FoxPlayer", 7, **{"left": True, "dbno": [[100.2, True]], **(fox_fields or {})})
    players = [PLAYERS[0], fox, PLAYERS[2], *more_players]
    elims = [elim(100.0, R_FOX, R_ME, knocked=True), elim(200.0, R_OWL, R_ME), *more_elims]
    return build_recap(result(elims, players, stats_elims=stats_elims))


def test_unfinished_knock_counts_when_the_list_is_short():
    match = unfinished()
    # Newest first; the row's time is the knock's.
    assert [(r["name"], r["t"]) for r in match["eliminated"]] == [("OwlPlayer", 200.0), ("FoxPlayer", 100.0)]
    assert match["eliminated"][1]["epicId"] == FOX
    # A team is also out when a teammate of the knocked player has a place, even if the player did not leave.
    fox_mate = player("f" * 32, "FoxMate", 7, place=9)
    assert names(unfinished({"left": False}, [fox_mate])["eliminated"]) == ["OwlPlayer", "FoxPlayer"]
    assert names(unfinished({"left": False, "place": 9})["eliminated"]) == ["OwlPlayer", "FoxPlayer"]


def test_unfinished_knock_is_not_added_when_the_list_has_the_games_count():
    assert names(unfinished(stats_elims=1)["eliminated"]) == ["OwlPlayer"]
    assert names(unfinished(stats_elims=None)["eliminated"]) == ["OwlPlayer"]  # no count: nothing to go by


def test_unfinished_knock_is_not_added_when_the_player_got_up():
    assert names(unfinished({"dbno": [[100.2, True], [110.0, False]]})["eliminated"]) == ["OwlPlayer"]


def test_unfinished_knock_of_a_teammate_is_not_added():
    mate = player(MATE, "MatePlayer", 3, left=True, dbno=[[150.2, True]])
    match = unfinished({"left": False}, [mate], more_elims=[elim(150.0, ref(MATE, "MatePlayer"), R_ME, knocked=True)])
    assert names(match["eliminated"]) == ["OwlPlayer"]


def test_unfinished_knocks_are_not_added_when_more_than_the_list_is_short():
    elk = elim(150.0, R_ELK, R_ME, knocked=True)
    players_elk_left = [player(ELK, "ElkPlayer", 9, left=True, dbno=[[150.2, True]])]
    # Two unfinished knocks (FoxPlayer, ElkPlayer), but the game counts only one more: neither is added.
    match = unfinished(more_players=players_elk_left, more_elims=[elk])
    assert names(match["eliminated"]) == ["OwlPlayer"]
    match = unfinished(more_players=players_elk_left, more_elims=[elk], stats_elims=3)
    assert names(match["eliminated"]) == ["OwlPlayer", "ElkPlayer", "FoxPlayer"]


def test_unfinished_knock_is_not_added_while_the_players_team_is_still_in():
    # FoxPlayer is still down when the replay ends (the user went out): no place, not left.
    assert names(unfinished({"left": False})["eliminated"]) == ["OwlPlayer"]


def test_no_user_means_no_rows():
    data = result([elim(100.0, R_FOX, R_ME)], PLAYERS)
    data["owner"] = None
    match = build_recap(data)
    assert match["eliminated"] == [] and match["eliminatedBy"] == []
