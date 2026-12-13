"""The match that recap.build_recap makes, the rule for a match left before the battle bus, and the replay reader
of worker.py."""

import time

import pytest

from fortniterecap.recap import build_recap, left_before_the_bus
from fortniterecap.worker import read_replay

ME = "a" * 32
FOX = "b" * 32
OWL = "c" * 32

MATCH_KEYS = {"startLocal", "lengthS", "mode", "playlist", "islandTitle", "tournament", "ranked", "zeroBuild",
              "teamSize", "firstPerson", "placement", "jumped", "gameKills", "eliminated", "eliminatedBy"}
ROW_KEYS = {"t", "name", "anonymousLabel", "skin", "bot", "epicId"}


def result(**fields):
    """A small parse result: the user (ME) eliminates FoxPlayer, then OwlPlayer, and is eliminated by FoxPlayer in
    between (a Reload match)."""
    data = {
        "header": {"startLocal": "2026-01-01T12:00:00", "lengthMs": 1_234_500},
        "mode": "Reload",
        "playlist": "Playlist_Habanero_NoBuild_Example_Duos",
        "islandTitle": None,
        "owner": {"id": ME, "jumped": True},
        "team": {"placement": 4},
        "stats": {"elims": 3},
        "elims": [
            {"t": 100.0, "knocked": False, "victim": {"id": FOX, "name": "FoxPlayer", "bot": False},
             "killer": {"id": ME, "name": "TestUser", "bot": False}},
            {"t": 200.0, "knocked": False, "victim": {"id": ME, "name": "TestUser", "bot": False},
             "killer": {"id": FOX, "name": "FoxPlayer", "bot": False}},
            {"t": 300.0, "knocked": False, "victim": {"id": OWL, "name": None, "bot": False},
             "killer": {"id": ME, "name": "TestUser", "bot": False}},
            {"t": 350.0, "knocked": False, "victim": {"id": None, "name": "Bot Seven", "bot": True},
             "killer": {"id": ME, "name": "TestUser", "bot": False}},
            {"t": 400.0, "knocked": False, "victim": {"id": ME, "name": "TestUser", "bot": False},
             "killer": None},
        ],
        "players": [
            {"id": ME, "name": "TestUser", "bot": False, "team": 2, "left": False, "anon": False, "pid": 5,
             "skin": "CID_A_001_Athena_Commando_M_Example", "dbno": []},
            {"id": FOX, "name": "FoxPlayer", "bot": False, "team": 6, "left": False, "anon": True, "pid": 271,
             "skin": "CID_A_002_Athena_Commando_F_Example", "dbno": []},
            {"id": OWL, "name": None, "bot": False, "team": 8, "left": True, "anon": False, "pid": 33,
             "skin": None, "dbno": []},
            {"id": None, "name": "Bot Seven", "bot": True, "team": 9, "left": False, "skin": "CID_Bot_Example"},
        ],
    }
    data.update(fields)
    return data


def test_exact_keys():
    match = build_recap(result())
    assert set(match) == MATCH_KEYS
    for row in match["eliminated"] + match["eliminatedBy"]:
        assert set(row) == ROW_KEYS


def test_plain_values():
    match = build_recap(result())
    assert match["startLocal"] == "2026-01-01T12:00:00"
    assert match["lengthS"] == pytest.approx(1234.5)
    assert match["mode"] == "Reload"
    assert match["playlist"] == "Playlist_Habanero_NoBuild_Example_Duos"
    assert match["islandTitle"] is None
    assert match["placement"] == 4
    assert match["gameKills"] == 3
    assert match["jumped"] is True


def test_jumped_is_none_when_the_parse_result_does_not_say():
    assert build_recap(result(owner={"id": ME}))["jumped"] is None
    assert build_recap(result(owner={"id": ME, "jumped": False}))["jumped"] is False


@pytest.mark.parametrize("playlist, tournament, ranked, zero_build, team_size, first_person", [
    ("Playlist_NoBuildBR_Habanero_Solo", False, True, True, "Solo", False),
    ("Playlist_NoBuildBR_Duo", False, False, True, "Duo", False),
    ("Playlist_Habanero_NoBuild_Example_Duos", False, True, True, "Duo", False),
    ("Playlist_DefaultTrio", False, False, False, "Trio", False),
    ("Playlist_ExampleNoBuildSquad", False, False, True, "Squad", False),
    ("Playlist_Habanero_NoBuild_Example_Squads", False, True, True, "Squad", False),
    ("Playlist_ShowdownTournament_Example_Squads", True, False, False, "Squad", False),
    ("Playlist_Example_Tournament_NoBuild_Duos", True, False, True, "Duo", False),
    ("Playlist_BrotherBouquet_NoBuild_Duo", False, False, True, "Duo", True),
    ("Playlist_BrotherBouquet_Solo", False, False, False, "Solo", True),
    ("Playlist_brotherbouquet_nobuild_squad", False, False, True, "Squad", True),
    ("Playlist_Example_Play", False, False, False, None, False),
    ("Playlist_SoloDuoMix", False, False, False, None, False),  # several team sizes: none
    (None, False, False, False, None, False),
])
def test_name_parts(playlist, tournament, ranked, zero_build, team_size, first_person):
    match = build_recap(result(playlist=playlist))
    parts = (match["tournament"], match["ranked"], match["zeroBuild"], match["teamSize"], match["firstPerson"])
    assert parts == (tournament, ranked, zero_build, team_size, first_person)


def test_creative_island_title_is_kept_as_it_is():
    match = build_recap(result(mode="Creative", playlist="Playlist_Example_Play", islandTitle="Box Fights 🎯"))
    assert (match["mode"], match["islandTitle"]) == ("Creative", "Box Fights 🎯")


def test_game_kills_none_without_stats():
    assert build_recap(result(stats=None))["gameKills"] is None


def test_placement_falls_back_to_the_players_place():
    data = result(team=None)
    data["players"][0]["place"] = 12
    assert build_recap(data)["placement"] == 12
    assert build_recap(result(team=None))["placement"] is None


def test_rows():
    match = build_recap(result())
    bot, owl, fox = match["eliminated"]
    assert fox == {"t": 100.0, "name": "FoxPlayer", "anonymousLabel": "Anonymous[271]",
                   "skin": "CID_A_002_Athena_Commando_F_Example", "bot": False, "epicId": FOX}
    assert owl == {"t": 300.0, "name": None, "anonymousLabel": None, "skin": None, "bot": False, "epicId": OWL}
    assert bot == {"t": 350.0, "name": "Bot Seven", "anonymousLabel": None, "skin": "CID_Bot_Example",
                   "bot": True, "epicId": None}


def test_bot_with_an_id_has_no_epic_id():
    data = result()
    data["elims"][3]["victim"]["id"] = "f" * 32
    data["players"][3]["id"] = "f" * 32
    assert build_recap(data)["eliminated"][0]["epicId"] is None


def test_elimination_by_no_player_is_left_out():
    match = build_recap(result())
    assert [(r["name"], r["t"]) for r in match["eliminatedBy"]] == [("FoxPlayer", 200.0)]


def test_lists_newest_first():
    match = build_recap(result())
    for rows in (match["eliminated"], match["eliminatedBy"]):
        times = [r["t"] for r in rows]
        assert times == sorted(times, reverse=True)


# ---- a match left before the battle bus


def left_match(**fields) -> dict:
    """A match the user left on the warm-up island: Battle Royale, never jumped, no place, no stats, no rows."""
    match = build_recap(result(mode="Battle Royale", playlist="Playlist_NoBuildBR_Solo", team=None, stats=None,
                               owner={"id": ME, "jumped": False}, elims=[],
                               header={"startLocal": "2026-01-01T12:00:00", "lengthMs": 6_400}))
    match.update(fields)
    return match


def test_a_match_left_before_the_bus():
    assert left_before_the_bus(left_match())
    assert left_before_the_bus(left_match(mode="Reload", lengthS=80.0))
    assert left_before_the_bus(left_match(mode="OG", ranked=True, tournament=True))


@pytest.mark.parametrize("fields", [
    {"mode": "Creative"},                     # never on a Creative island
    {"mode": "Unknown"},                      # only Epic's own modes
    {"jumped": True},                         # the user jumped
    {"jumped": None},                         # not known (an older cache entry): shown
    {"placement": 88},                        # a place
    {"gameKills": 0},                         # the game wrote its end-of-match stats
    {"eliminated": [{"t": 1.0}]},             # a kill
    {"eliminatedBy": [{"t": 1.0}]},           # somebody eliminated the user
    {"lengthS": 300.0},                       # too long for a match left before the jump
])
def test_a_match_that_is_not_left_before_the_bus(fields):
    assert not left_before_the_bus(left_match(**fields))


def test_a_played_match_is_not_left_before_the_bus():
    assert not left_before_the_bus(build_recap(result()))


def test_empty_parse_result():
    match = build_recap({})
    assert set(match) == MATCH_KEYS
    assert match["eliminated"] == [] and match["eliminatedBy"] == [] and match["lengthS"] == 0


# ---- the reader process


def test_damaged_file_is_an_error_and_the_caller_lives(tmp_path):
    damaged = tmp_path / "damaged.replay"
    damaged.write_bytes(b"\x00not a replay" * 1000)
    status, message = read_replay(damaged)
    assert status == "error" and isinstance(message, str) and message
    # The caller goes on: a second read in the background works the same way.
    status, _ = read_replay(tmp_path / "missing.replay", background=True)
    assert status == "error"


def test_reader_past_its_time_is_ended(tmp_path):
    damaged = tmp_path / "damaged.replay"
    damaged.write_bytes(b"\x00" * 100)
    started = time.monotonic()
    status, message = read_replay(damaged, timeout_s=0.0)
    assert (status, message) == ("error", "reading took longer than 0 s")
    assert time.monotonic() - started < 10


def test_real_replay(replays_dir):
    from fortniterecap.replay_parser import peek_header

    finished = [p for p in sorted(replays_dir.glob("*.replay")) if not peek_header(p).get("isLive")]
    if not finished:
        pytest.skip("no finished replay in the folder")
    status, match = read_replay(finished[0], timeout_s=120)
    assert status == "ok", match
    assert set(match) == MATCH_KEYS
    for row in match["eliminated"] + match["eliminatedBy"]:
        assert set(row) == ROW_KEYS
