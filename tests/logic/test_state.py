"""Every transition of the window's state machine, and the view it gives. Invented players only."""
import json
import time
from datetime import datetime

from fortniterecap.state import PLAYING_ID, State, view_row

NOW = datetime(2026, 12, 12, 15, 30, 0)


def ts(*parts) -> float:
    """A local time as a file's modified time."""
    return datetime(*parts).timestamp()


# Three finished replays: two today, one yesterday.
OLD = ("UnsavedReplay-2026.12.11-20.00.00.replay", ts(2026, 12, 11, 20, 25))
MID = ("UnsavedReplay-2026.12.12-14.00.00.replay", ts(2026, 12, 12, 14, 25))
NEW = ("UnsavedReplay-2026.12.12-15.00.00.replay", ts(2026, 12, 12, 15, 25))
FRESH = ("UnsavedReplay-2026.12.12-15.20.00.replay", ts(2026, 12, 12, 15, 29, 50))


def row(name="Mossy Lantern", epic_id="0f" * 16, skin="CID_A_123_Athena_Commando_F", **more):
    return {"t": 100.0, "name": name, "anonymousLabel": None, "skin": skin, "bot": False, "epicId": epic_id, **more}


def match(start="2026-12-12T15:00:00.000", length=1200.0, **fields) -> dict:
    base = {"startLocal": start, "lengthS": length, "mode": "Battle Royale", "playlist": "Playlist_DefaultSolo",
            "islandTitle": None, "ranked": False, "zeroBuild": False, "teamSize": "Solo", "tournament": False,
            "firstPerson": False, "placement": 7, "jumped": True,
            "gameKills": 2, "eliminated": [row("Quiet Walrus"), row("Brisk Otter")], "eliminatedBy": [row()]}
    base.update(fields)
    return base


def left(state: State) -> str:
    return state.view(NOW)["left"]["kind"]


def items(state: State, kind: str = "match") -> list[dict]:
    return [i for i in state.view(NOW)["sidebar"] if i["kind"] == kind]


def item(state: State, match_id: str) -> dict:
    return next(i for i in state.view(NOW)["sidebar"] if i.get("id") == match_id)


def open_id(state: State):
    return next((i["id"] for i in items(state) if i["open"]), None)


def folder(*replays, playing=False) -> State:
    state = State()
    state.set_folder(list(replays), playing)
    return state


def read_all(state: State, *replays) -> State:
    for match_id, _ in replays:
        state.match_read(match_id, match())
    return state


# --- the left side ---

def test_start_when_nothing_is_played_or_open():
    assert left(State()) == "start"
    assert left(folder(OLD, NEW)) == "start"


def test_playing():
    assert left(folder(OLD, playing=True)) == "playing"


def test_playing_ends_back_to_start():
    state = folder(OLD, playing=True)
    state.set_folder([OLD], False)
    assert left(state) == "start"


def test_a_match_that_starts_closes_the_open_match():
    state = read_all(folder(OLD), OLD)
    state.toggle(OLD[0])
    assert left(state) == "match"
    state.set_folder([OLD], True)
    assert left(state) == "playing"
    assert open_id(state) is None


def test_a_match_opened_during_play_stays_open_while_playing_goes_on():
    state = read_all(folder(OLD, playing=True), OLD)
    state.toggle(OLD[0])
    state.set_folder([OLD], True)  # the next poll: still playing
    assert left(state) == "match"
    state.toggle(OLD[0])  # a second click goes back to "Match in progress"
    assert left(state) == "playing"


def test_reading_closes_the_open_match():
    state = read_all(folder(OLD, MID), OLD, MID)
    state.toggle(MID[0])
    state.set_folder([OLD, MID, FRESH], False)
    state.reading(FRESH[0])
    assert left(state) == "reading"
    assert open_id(state) is None


def test_the_read_match_opens_by_itself():
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    state.match_read(FRESH[0], match(start="2026-12-12T15:10:00.000", length=1190.0))
    assert left(state) == "match"
    assert open_id(state) == FRESH[0]


def test_a_match_that_starts_during_a_read_keeps_the_read():
    # Reading comes before playing on the left side, and the read match still opens by itself during the new match.
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    state.set_folder([OLD, FRESH], True)
    assert left(state) == "reading"
    state.match_read(FRESH[0], match())
    assert left(state) == "match"
    assert open_id(state) == FRESH[0]
    state.toggle(FRESH[0])  # a second click goes back to "Match in progress"
    assert left(state) == "playing"


def test_a_click_during_a_read_opens_the_clicked_match():
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    state.toggle(OLD[0])
    assert left(state) == "match"
    assert open_id(state) == OLD[0]
    state.toggle(OLD[0])  # closed again: the read is still running
    assert left(state) == "reading"
    state.toggle(OLD[0])
    state.match_read(FRESH[0], match())  # the read match still opens by itself when it arrives
    assert open_id(state) == FRESH[0]


def test_a_second_click_closes():
    state = read_all(folder(OLD, NEW), OLD, NEW)
    state.toggle(NEW[0])
    assert open_id(state) == NEW[0]
    state.toggle(OLD[0])  # a click on another item moves the open item
    assert open_id(state) == OLD[0]
    state.toggle(OLD[0])
    assert open_id(state) is None
    assert left(state) == "start"


def test_a_click_on_a_skeleton_or_an_unknown_id_does_nothing():
    state = read_all(folder(OLD, NEW), OLD)
    state.toggle(OLD[0])
    state.toggle(NEW[0])  # still a skeleton
    assert open_id(state) == OLD[0]
    state.toggle("nothing.replay")
    assert open_id(state) == OLD[0]


def test_a_click_on_the_match_being_read_does_nothing():
    state = folder(OLD, FRESH)
    state.match_read(FRESH[0], match())  # it has data from before, and is read again as just finished
    state.reading(FRESH[0])
    state.toggle(FRESH[0])
    assert left(state) == "reading"


def test_unreadable_while_read_opens_the_block():
    state = folder(OLD, FRESH)
    state.reading(FRESH[0])
    state.match_failed(FRESH[0])
    assert left(state) == "unreadable"
    unreadable = item(state, FRESH[0])
    assert unreadable == {"kind": "match", "id": FRESH[0], "open": True, "tile": "unreadable", "place": None,
                          "name": "Unreadable match", "time": "10 sec ago", "kills": None}


def test_unreadable_in_the_background_only_marks_the_item():
    state = folder(OLD, NEW)
    state.match_failed(OLD[0])
    assert left(state) == "start"
    assert item(state, OLD[0])["tile"] == "unreadable"
    state.toggle(OLD[0])  # it can be opened by a click
    assert left(state) == "unreadable"


def test_a_replay_that_disappears_while_open():
    state = read_all(folder(OLD, NEW), OLD, NEW)
    state.toggle(NEW[0])
    state.set_folder([OLD], False)
    assert left(state) == "start"
    assert [i["id"] for i in items(state)] == [OLD[0]]


def test_a_replay_that_disappears_while_read():
    state = folder(OLD, FRESH)
    state.reading(FRESH[0])
    state.set_folder([OLD], True)
    assert left(state) == "playing"
    state.match_read(FRESH[0], match())  # a result that comes too late is ignored
    assert left(state) == "playing"
    assert [i.get("id") for i in state.view(NOW)["sidebar"] if i["kind"] not in ("day", "playing")] == [OLD[0]]


def test_events_for_ids_not_in_the_folder_are_ignored():
    state = folder(OLD)
    state.reading("other.replay")
    state.match_failed("other.replay")
    assert left(state) == "start"
    assert len(state.view(NOW)["sidebar"]) == 2


def test_a_match_read_again_keeps_its_place_and_stays_open():
    state = read_all(folder(OLD, MID, NEW), OLD, MID, NEW)
    state.toggle(MID[0])
    before = [i.get("id") for i in state.view(NOW)["sidebar"]]
    state.match_read(MID[0], match(placement=1, gameKills=9))
    assert [i.get("id") for i in state.view(NOW)["sidebar"]] == before
    assert open_id(state) == MID[0]
    assert item(state, MID[0])["tile"] == "win"
    assert item(state, MID[0])["kills"] == 9


def test_a_match_read_again_in_the_background_does_not_open():
    state = read_all(folder(OLD, NEW), OLD, NEW)
    state.match_read(NEW[0], match())
    assert open_id(state) is None
    assert left(state) == "start"


# --- the sidebar ---

def test_new_replays_are_skeletons():
    state = folder(OLD, NEW)
    assert [i["kind"] for i in state.view(NOW)["sidebar"]] == ["day", "skeleton", "day", "skeleton"]
    assert item(state, NEW[0]) == {"kind": "skeleton", "id": NEW[0]}


def test_the_match_being_read_is_a_skeleton_on_top():
    state = read_all(folder(OLD, NEW), OLD, NEW)
    state.set_folder([OLD, NEW, FRESH], False)
    state.reading(FRESH[0])
    sidebar = state.view(NOW)["sidebar"]
    assert sidebar[0] == {"kind": "day", "label": "Today"}
    assert sidebar[1] == {"kind": "skeleton", "id": FRESH[0]}


def test_sorting_and_day_groups():
    # Item times: a match's end; a skeleton's and an unreadable item's file time.
    yesterday_match = ("a.replay", ts(2026, 12, 12, 9, 0))  # file copied today, but the match ended yesterday
    old_unreadable = ("b.replay", ts(2026, 12, 9, 22, 0))
    last_year = ("c.replay", ts(2025, 12, 31, 23, 0))
    state = folder(yesterday_match, old_unreadable, last_year, MID, NEW)
    state.match_read("a.replay", match(start="2026-12-11T23:30:00.000", length=1200.0))
    state.match_read(NEW[0], match(start="2026-12-12T15:00:00.000", length=1200.0))
    state.match_read("c.replay", match(start="2025-12-31T22:40:00.000", length=600.0))
    state.match_failed("b.replay")
    sidebar = state.view(NOW)["sidebar"]
    assert [(i["kind"], i.get("label") or i.get("id"), i.get("time")) for i in sidebar] == [
        ("day", "Today", None),
        ("match", NEW[0], "10 min ago"),  # ended 15:20
        ("skeleton", MID[0], None),  # file time 14:25
        ("day", "Yesterday", None),
        ("match", "a.replay", "11:50 PM"),
        ("day", "Dec 9", None),
        ("match", "b.replay", "10:00 PM"),
        ("day", "Dec 31, 2025", None),
        ("match", "c.replay", "10:50 PM"),
    ]


def test_a_match_without_a_start_uses_the_file_time():
    state = folder(MID)
    state.match_read(MID[0], match(start=None))
    assert item(state, MID[0])["time"] == "1 hour ago"


def test_no_matches_yet_is_an_empty_sidebar():
    assert State().view(NOW) == {"left": {"kind": "start"}, "sidebar": []}


def test_a_changed_file_time_moves_a_skeleton():
    state = folder(OLD, NEW)
    state.set_folder([(OLD[0], ts(2026, 12, 12, 15, 29)), NEW], False)
    assert [i.get("id") for i in state.view(NOW)["sidebar"]] == [None, OLD[0], NEW[0]]


def shape(state: State) -> list[tuple]:
    """The sidebar as (kind, label or id) pairs."""
    return [(i["kind"], i.get("label") or i.get("id")) for i in state.view(NOW)["sidebar"]]


# --- the match being played ---

def read_dated(state: State, *replays) -> State:
    """Reads OLD as a match of yesterday and the other replays as matches of today."""
    for match_id, _ in replays:
        state.match_read(match_id, match(start="2026-12-11T20:00:00.000") if match_id == OLD[0] else match())
    return state


def test_the_match_being_played_is_the_first_item_under_today():
    state = read_dated(folder(OLD, NEW, playing=True), OLD, NEW)
    assert shape(state) == [("day", "Today"), ("playing", PLAYING_ID), ("match", NEW[0]), ("day", "Yesterday"),
                            ("match", OLD[0])]
    assert state.view(NOW)["sidebar"][1] == {"kind": "playing", "id": PLAYING_ID}


def test_the_match_being_played_brings_its_own_today_label():
    state = read_dated(folder(OLD, playing=True), OLD)
    assert shape(state) == [("day", "Today"), ("playing", PLAYING_ID), ("day", "Yesterday"), ("match", OLD[0])]
    assert shape(folder(playing=True)) == [("day", "Today"), ("playing", PLAYING_ID)]


def test_the_item_of_the_match_being_played_goes_when_it_ends():
    state = read_all(folder(OLD, NEW, playing=True), OLD, NEW)
    state.set_folder([OLD, NEW, FRESH], False)
    state.reading(FRESH[0])
    assert shape(state)[:3] == [("day", "Today"), ("skeleton", FRESH[0]), ("match", NEW[0])]
    assert not items(state, "playing")


def test_the_match_being_played_stays_listed_while_an_older_match_is_open():
    state = read_all(folder(OLD, playing=True), OLD)
    state.toggle(OLD[0])
    assert left(state) == "match"
    assert len(items(state, "playing")) == 1


def test_a_click_on_the_match_being_played_closes_the_open_match():
    state = read_all(folder(OLD, MID, playing=True), OLD, MID)
    state.toggle(OLD[0])
    assert left(state) == "match"
    state.toggle(PLAYING_ID)
    assert left(state) == "playing" and open_id(state) is None
    state.toggle(MID[0])  # an older match still opens while playing
    assert left(state) == "match" and open_id(state) == MID[0]
    assert len(items(state, "playing")) == 1


def test_a_click_on_the_match_being_played_while_it_shows_changes_nothing():
    state = read_all(folder(OLD, playing=True), OLD)
    before = state.view(NOW)
    state.toggle(None)
    state.toggle(PLAYING_ID)
    assert state.view(NOW) == before
    assert left(state) == "playing" and open_id(state) is None


def test_a_click_on_the_match_being_played_after_it_ended_does_nothing():
    state = read_all(folder(OLD, playing=True), OLD)
    state.set_folder([OLD], False)
    state.toggle(OLD[0])
    state.toggle(PLAYING_ID)  # a click that was on its way when the match ended
    assert left(state) == "match" and open_id(state) == OLD[0]
    assert not items(state, "playing")


def test_a_click_on_the_match_being_played_during_a_read_shows_the_read():
    # Reading comes before playing on the left side: the click closes the open match like a second click on it, the
    # left side shows "reading", and the read match still opens by itself.
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    state.set_folder([OLD, FRESH], True)
    state.toggle(OLD[0])
    state.toggle(PLAYING_ID)
    assert left(state) == "reading" and open_id(state) is None
    before = state.view(NOW)
    state.toggle(PLAYING_ID)  # nothing open: nothing changes
    assert state.view(NOW) == before
    state.match_read(FRESH[0], match())
    assert open_id(state) == FRESH[0]
    state.toggle(PLAYING_ID)
    assert left(state) == "playing"


# --- a match left before the battle bus ---

def left_early(**fields) -> dict:
    """A match the user left on the warm-up island (recap.left_before_the_bus)."""
    return match(**{"length": 6.0, "placement": None, "gameKills": None, "jumped": False, "eliminated": [],
                    "eliminatedBy": [], **fields})


def test_a_match_left_before_the_bus_is_not_listed():
    state = read_dated(folder(OLD, MID, NEW), OLD, NEW)
    state.match_read(MID[0], left_early())
    assert shape(state) == [("day", "Today"), ("match", NEW[0]), ("day", "Yesterday"), ("match", OLD[0])]


def test_no_day_label_is_left_alone():
    state = read_all(folder(OLD, NEW), NEW)
    state.match_read(OLD[0], left_early(start="2026-12-11T20:00:00.000"))
    assert shape(state) == [("day", "Today"), ("match", NEW[0])]
    state.match_read(NEW[0], left_early())
    assert state.view(NOW)["sidebar"] == []


def test_a_just_finished_match_left_before_the_bus_does_not_open():
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    assert shape(state)[1] == ("skeleton", FRESH[0])  # a skeleton while it is read
    state.match_read(FRESH[0], left_early())
    assert left(state) == "start" and open_id(state) is None
    assert FRESH[0] not in [i.get("id") for i in state.view(NOW)["sidebar"]]


def test_a_just_finished_match_left_before_the_bus_goes_back_to_playing():
    state = read_all(folder(OLD), OLD)
    state.set_folder([OLD, FRESH], False)
    state.reading(FRESH[0])
    state.set_folder([OLD, FRESH], True)  # the next match started during the read
    state.match_read(FRESH[0], left_early())
    assert left(state) == "playing"


def test_a_match_left_before_the_bus_cannot_be_opened():
    state = read_all(folder(OLD), OLD)
    state.match_read(OLD[0], left_early())
    state.toggle(OLD[0])
    assert left(state) == "start"


def test_an_open_match_found_left_before_the_bus_when_read_again_closes():
    # An entry of an older cache version is shown until its replay is read again in the background.
    state = read_all(folder(OLD), OLD)
    state.match_read(OLD[0], left_early(jumped=None))
    state.toggle(OLD[0])
    assert left(state) == "match"
    state.match_read(OLD[0], left_early())
    assert left(state) == "start" and state.view(NOW)["sidebar"] == []


def test_a_match_with_a_place_kill_or_row_is_listed():
    state = folder(OLD, MID, NEW, FRESH)
    state.match_read(OLD[0], left_early(placement=90))
    state.match_read(MID[0], left_early(gameKills=0))
    state.match_read(NEW[0], left_early(eliminatedBy=[row()]))
    state.match_read(FRESH[0], left_early(mode="Creative"))
    assert len(items(state)) == 4


# --- items and rows ---

def test_the_kills_fallback():
    state = read_all(folder(OLD, NEW), OLD)
    state.match_read(NEW[0], match(gameKills=None))
    assert item(state, OLD[0])["kills"] == 2
    assert item(state, NEW[0])["kills"] == 2  # two players in the list
    state.match_read(NEW[0], match(gameKills=None, eliminated=[]))
    assert item(state, NEW[0])["kills"] == 0


def test_the_tile_kinds():
    state = folder(("w", 1.0), ("p", 2.0), ("n", 3.0), ("c", 4.0), ("u", 5.0))
    state.match_read("w", match(placement=1))
    state.match_read("p", match(placement=12))
    state.match_read("n", match(placement=None))
    state.match_read("c", match(mode="Creative", placement=1, islandTitle="Box Fights 📦"))
    state.match_failed("u")
    tiles = {i["id"]: (i["tile"], i["place"], i["name"]) for i in items(state)}
    assert tiles == {"w": ("win", 1, "BR Solo"), "p": ("place", 12, "BR Solo"), "n": ("none", None, "BR Solo"),
                     "c": ("creative", None, "Box Fights"), "u": ("unreadable", None, "Unreadable match")}


def test_the_open_match_rows():
    by = row("Velvet Comet", "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d", "CID_999_Athena_Commando_M_Test")
    bot = row("Rusty Pylon", None, "CID_A_77_Athena_Commando_M", bot=True)
    anon = row(None, "abcdefabcdefabcdefabcdefabcdef12", None, anonymousLabel="Anonymous[271]")
    state = folder(NEW)
    state.match_read(NEW[0], match(eliminatedBy=[by], eliminated=[bot, anon]))
    state.toggle(NEW[0])
    assert state.view(NOW)["left"] == {
        "kind": "match",
        "eliminatedBy": [{"name": "Velvet Comet", "anonymousLabel": None, "bot": False,
                          "epicId": "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d", "skin": "cid_999_athena_commando_m_test",
                          "skinUrl": None}],
        "eliminated": [{"name": "Rusty Pylon", "anonymousLabel": None, "bot": True, "epicId": None,
                        "skin": "cid_a_77_athena_commando_m", "skinUrl": None},
                       {"name": None, "anonymousLabel": "Anonymous[271]", "bot": False,
                        "epicId": "abcdefabcdefabcdefabcdefabcdef12", "skin": None, "skinUrl": None}],
    }


def test_an_open_match_with_no_rows():
    state = folder(NEW)
    state.match_read(NEW[0], match(eliminated=[], eliminatedBy=[], gameKills=0))
    state.toggle(NEW[0])
    assert state.view(NOW)["left"] == {"kind": "match", "eliminatedBy": [], "eliminated": []}


def test_the_skin_id_rule():
    assert view_row(row(skin="CID_028_Athena_Commando_F"))["skin"] == "cid_028_athena_commando_f"
    assert view_row(row(skin="Character_Test01"))["skin"] == "character_test01"
    assert view_row(row(skin="x" * 128))["skin"] == "x" * 128
    for bad in (None, "", "x" * 129, "../etc/passwd", "CID with space", "CID-dash", "CID_é", "CID_1\n", 42):
        assert view_row(row(skin=bad))["skin"] is None, bad


def test_the_view_is_plain_json_and_new_each_time():
    state = read_all(folder(OLD, NEW), OLD, NEW)
    state.toggle(NEW[0])
    first = state.view(NOW)
    assert json.loads(json.dumps(first)) == first
    first["left"]["eliminated"][0]["skinUrl"] = "file:///x.png"  # the engine fills in picture URLs
    first["sidebar"][1]["name"] = "changed"
    assert state.view(NOW)["left"]["eliminated"][0]["skinUrl"] is None
    assert state.view(NOW)["sidebar"][1]["name"] == "BR Solo"


def test_time_labels_move_with_the_clock():
    state = read_all(folder(NEW), NEW)  # ended 15:20
    assert item(state, NEW[0])["time"] == "10 min ago"
    later = state.view(datetime(2026, 12, 13, 9, 0))["sidebar"]
    assert later[0] == {"kind": "day", "label": "Yesterday"}
    assert later[1]["time"] == "3:20 PM"


def test_the_view_is_cheap_for_a_hundred_items():
    replays = [(f"r{n:03}.replay", ts(2026, 12, 12, 15, 0) - n * 3600 * 5) for n in range(100)]
    state = folder(*replays)
    for n, (match_id, mtime) in enumerate(replays):
        start = datetime.fromtimestamp(mtime - 1500).isoformat(timespec="milliseconds")
        state.match_read(match_id, match(start=start, eliminated=[row()] * 10, eliminatedBy=[row()] * 3))
    state.toggle(replays[0][0])
    began = time.perf_counter()
    for _ in range(100):
        state.view(NOW)
    per_view = (time.perf_counter() - began) / 100
    assert per_view < 0.005, per_view  # once a second, so far below a few milliseconds
